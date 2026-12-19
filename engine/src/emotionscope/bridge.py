"""Protocol v1. Byte-mode named pipe, a fresh random address for each process, user-only ACL."""

from __future__ import annotations

import json
import os
import secrets
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pywintypes
import win32api
import win32con
import win32file
import win32pipe
import win32security
from pydantic import ValidationError

from .settings import ROOT, DATA
from .contracts import ServiceError
from .storage.chunks import pack

MAX = 32 * 1024 * 1024
PROTOCOL = 1
PIPE_PREFIX = "\\\\.\\pipe\\EmotionScope."
INFO = DATA / "engine.json"
CREDENTIALS = DATA / "control.json"


def restricted():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    token.Close()
    sd = win32security.SECURITY_DESCRIPTOR()
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, win32con.GENERIC_ALL, sid)
    sd.SetSecurityDescriptorDacl(1, dacl, 0)
    sa = pywintypes.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = sd
    return sa


def save_private(path, obj):
    tmp = path.with_name(secrets.token_hex(12) + ".tmp")
    handle = win32file.CreateFile(
        str(tmp),
        win32con.GENERIC_WRITE,
        0,
        restricted(),
        win32con.CREATE_NEW,
        win32con.FILE_ATTRIBUTE_NORMAL,
        None,
    )
    try:
        win32file.WriteFile(handle, pack(obj))
    finally:
        handle.Close()
    tmp.replace(path)


def exact(h, n):
    if n > MAX:
        raise ServiceError("LARGE_REQUEST", "数据量超出上限，请缩短时间范围。", 400)
    buf = bytearray()
    while len(buf) < n:
        _, part = win32file.ReadFile(h, min(262144, n - len(buf)))
        if not part:
            raise EOFError()
        buf.extend(part)
    return bytes(buf)


def read(h):
    return exact(h, struct.unpack("<I", exact(h, 4))[0])


def write(h, payload):
    if len(payload) > MAX:
        raise ServiceError("LARGE_RESPONSE", "结果过大，请缩小时间范围或分批读取。", 400)
    for piece in (struct.pack("<I", len(payload)), payload):
        view = memoryview(piece)
        while view:
            _, n = win32file.WriteFile(h, bytes(view[:262144]))
            if n == 0:
                raise EOFError()
            view = view[n:]


def get_info(admin=False):
    obj = json.loads((CREDENTIALS if admin else INFO).read_bytes())
    if obj.get("v") != PROTOCOL or not obj["pipe"].startswith(PIPE_PREFIX):
        raise ServiceError("PROTOCOL", "引擎协议版本不一致。", 409)
    return obj


def request(method, params=None, *, admin=False, info=None):
    info = info or get_info(admin)
    pipe = info["pipe"]
    win32pipe.WaitNamedPipe(pipe, 3000)
    handle = win32file.CreateFile(
        pipe,
        win32con.GENERIC_READ | win32con.GENERIC_WRITE,
        0,
        None,
        win32con.OPEN_EXISTING,
        0x00100000,
        None,
    )  # SECURITY_SQOS_PRESENT | SECURITY_ANONYMOUS
    try:
        if win32pipe.GetNamedPipeServerProcessId(handle) != info["pid"]:
            raise ServiceError("IDENTITY", "命名管道身份不匹配。", 403)
        write(handle, pack(dict(v=1, token=info["token"], method=method, params=params or {})))
        result = read(handle)
        if result[:1] == b"@":
            return result[1:]
        reply = json.loads(result)
        if not reply["ok"]:
            e = reply["error"]
            raise ServiceError(e["code"], e["message"], reply["status"], e["retryable"], e["details"])
        return reply["result"]
    finally:
        handle.Close()


def ensure():
    for attempt in range(140):
        try:
            info = get_info()
            identity = request("hello", info=info)
            if (
                identity["app"] == "EmotionScope"
                and identity["v"] == 1
                and identity["pid"] == info["pid"]
            ):
                return info
        except (FileNotFoundError, ValueError, pywintypes.error, OSError, EOFError):
            pass
        if attempt == 0:
            launcher = ROOT / "engine/launch.py"
            if not launcher.is_file():
                launcher = ROOT / "engine/run.py"
            subprocess.Popen(
                [sys.executable, "-I", "-B", str(launcher), "serve"],
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
        time.sleep(0.08)
    raise ServiceError("START_FAILED", "无法启动分析引擎，检查运行库和目录写入权限。", 503)


class Server:
    def __init__(self, dispatcher):
        self.dispatcher = dispatcher
        self.admin = secrets.token_hex(32)
        self.cli = secrets.token_hex(32)
        self.running = True
        self.pipe = PIPE_PREFIX + secrets.token_hex(20)
        self.limit = threading.BoundedSemaphore(20)
        self.last_call = time.monotonic()
        self.ready = threading.Event()
        self.first = True
        self.base = dict(v=PROTOCOL, pid=os.getpid(), pipe=self.pipe)

    def open(self):
        h = win32pipe.CreateNamedPipe(
            self.pipe,
            win32pipe.PIPE_ACCESS_DUPLEX | (0x00080000 if self.first else 0),
            win32pipe.PIPE_TYPE_BYTE
            | win32pipe.PIPE_READMODE_BYTE
            | win32pipe.PIPE_WAIT
            | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
            32,
            131072,
            65536,
            3000,
            restricted(),
        )
        self.first = False
        return h

    def serve(self):
        pipe = self.open()
        while self.running:
            if not self.ready.is_set():
                save_private(CREDENTIALS, dict(self.base, token=self.admin))
                save_private(INFO, dict(self.base, token=self.cli))
                self.ready.set()
            try:
                win32pipe.ConnectNamedPipe(pipe, None)
            except pywintypes.error as exc:
                if exc.winerror != 535:  # ERROR_PIPE_CONNECTED
                    pipe.Close()
                    pipe = self.open()
                    continue
            if not self.running:
                break
            # Reserve the next instance before replying. Otherwise the last handle
            # can disappear between the handshake and the first desktop request.
            accepted, pipe = pipe, self.open()
            if not self.limit.acquire(False):
                accepted.Close()
                continue
            threading.Thread(target=self.handle, args=(accepted,), daemon=True).start()
        pipe.Close()

    def stop(self):
        self.running = False
        if self.ready.is_set():
            try:
                h = win32file.CreateFile(
                    self.pipe,
                    win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                    0,
                    None,
                    win32con.OPEN_EXISTING,
                    0,
                    None,
                )
                h.Close()
            except pywintypes.error:
                pass
        for p in (INFO, CREDENTIALS):
            try:
                if json.loads(p.read_bytes())["pipe"] == self.pipe:
                    p.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass

    def handle(self, h):
        try:
            raw = read(h)
            try:
                payload = json.loads(raw)
                key = payload.get("token", "")
                if not isinstance(key, str) or not key.isascii():
                    raise ServiceError("UNAUTHORIZED", "无效的连接。", 401)
                admin = secrets.compare_digest(key, self.admin)
                if payload.get("v") != 1 or (not admin and not secrets.compare_digest(key, self.cli)):
                    raise ServiceError("UNAUTHORIZED", "协议或连接凭据无效。", 401)
                self.last_call = time.monotonic()
                method = payload["method"]
                if method == "hello":
                    result = dict(v=1, pid=os.getpid(), app="EmotionScope")
                else:
                    result = self.dispatcher.call(method, payload.get("params", {}), admin)
                answer = (
                    b"@" + result if isinstance(result, bytes) else pack(dict(ok=True, result=result))
                )
                if len(answer) > MAX:
                    raise ServiceError("LARGE_RESPONSE", "结果过大，请缩小时间范围。")
            except ServiceError as exc:
                answer = pack(dict(ok=False, error=exc.error, status=exc.status))
            except (ValueError, TypeError, KeyError) as exc:
                reason = "请检查操作参数和所选轨道。"
                if isinstance(exc, ValidationError):
                    reason = exc.errors()[0].get("msg", reason).removeprefix("Value error, ")
                e = ServiceError("INVALID_REQUEST", reason, 422)
                answer = pack(dict(ok=False, error=e.error, status=e.status))
            except Exception as exc:
                import traceback

                frame = traceback.extract_tb(exc.__traceback__)[-1]
                e = ServiceError(
                    "ENGINE_ERROR",
                    "操作失败，请检查文件权限、磁盘空间和模型状态。",
                    500,
                    details=[
                        dict(
                            type=type(exc).__name__, stage=f"{Path(frame.filename).name}@{frame.lineno}"
                        )
                    ],
                )
                answer = pack(dict(ok=False, error=e.error, status=e.status))
            write(h, answer)
            win32file.FlushFileBuffers(h)
        except (pywintypes.error, EOFError, ServiceError):
            pass
        finally:
            h.Close()
            self.limit.release()
