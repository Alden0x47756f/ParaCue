"""Explicit, per-import permission. A disposable network process returns files, never signed URLs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path

from ..contracts import ServiceError
from ..settings import ROOT, ffmpeg
from ..storage.store import now_ms, safeid
from .file import AUDIO, VIDEO, inspect_file
from .network import check_url
from .resolve import MAX_DURATION, worker

__all__ = ["desktop_asset", "fetch", "worker"]


def _seal_source(aid, url, index):
    # Page links can contain private query parameters. Keep them out of the
    # asset JSON, reports, CLI/API views and process command lines.
    try:
        import pywintypes
        import win32crypt
    except ImportError:
        return None
    data = json.dumps({"url": url, "index": index}).encode("ascii")
    try:
        return win32crypt.CryptProtectData(data, "EmotionScope", aid.encode(), None, None, 1)
    except pywintypes.error:
        return None


def _read_source(store, aid):
    sealed = store.web_source(aid)
    if sealed:
        try:
            import pywintypes
            import win32crypt
        except ImportError:
            pass
        else:
            try:
                _, data = win32crypt.CryptUnprotectData(sealed, aid.encode(), None, None, 1)
                source = json.loads(data)
                return source["url"], source["index"]
            except (ValueError, TypeError, KeyError, pywintypes.error):
                pass
    raise ServiceError("WEB_SOURCE_MISSING", "无法读取原链接，请用原 Windows 账户打开或重新导入。", 409)


def desktop_asset(svc, aid):
    with svc.lock:
        if aid in svc.web_recoveries:
            return svc.web_recoveries[aid].copy()
        item = svc.store.asset(aid)
        if (
            item.get("origin") == "web"
            and item["status"] == "ready"
            and (not item.get("path") or not Path(item["path"]).is_file())
        ):
            item.update(status="expired", path=None)
        return item


def fetch(svc, url, consent, index=None, *, once=False, asset_id=None):
    if svc.settings.network != "fetch_only" and once is not True:
        raise ServiceError("NETWORK_DISABLED", "仅本机模式已阻止联网，请在桌面端为本次获取授权。", 403)
    if consent is not True:
        raise ServiceError("CONSENT_REQUIRED", "请确认本次联网并暂存媒体。", 403)
    with svc.lock:
        if svc.web_tasks or asset_id in svc.transcodes:
            raise ServiceError("BUSY", "请先完成或取消正在获取的网页素材。", 409)
        if asset_id is not None:
            item = svc.store.asset(asset_id)
            if (
                url is not None
                or item.get("origin") != "web"
                or not item.get("cache")
                or not item.get("fingerprint")
            ):
                raise ServiceError("RELINK_FORBIDDEN", "仅可重新获取已导入的网页素材。", 403)
            if item["status"] == "ready" and item.get("path") and Path(item["path"]).is_file():
                return item
            url, saved_index = _read_source(svc.store, asset_id)
            if index is None:
                index = saved_index
            item.pop("downloaded", None)
            item.pop("expected", None)
        check_url(url)
        if index is not None and (type(index) is not int or not 1 <= index <= 40):
            raise ServiceError("BAD_INDEX", "请从列表中选择一条视频。", 422)
        budget = min(
            svc.settings.cache_limit_mb * 2**20 - svc.cache_size(),
            shutil.disk_usage(svc.root).free - 64 * 2**20,
        )
        if budget < 1024**2:
            raise ServiceError("CACHE_FULL", "可用缓存不足，请清理后重试。", 409)
        aid = asset_id or safeid("a")
        if asset_id is None:
            item = {
                "asset_id": aid,
                "origin": "web",
                "kind": "web",
                "name": "网页媒体",
                "cache": True,
                "created_ms": now_ms(),
                "channels": [],
                "audio_tracks": [],
            }
        item.update(status="resolving", path=None, progress=0)
        task = Fetch(svc, dict(item), {"url": url, "budget": budget, "index": index})
        if asset_id is None:
            svc.store.put_asset(item)
        else:
            svc.web_recoveries[aid] = item.copy()
        svc.web_tasks[aid] = task
        task.thread.start()
        return item


class Fetch:
    def __init__(self, svc, item, request):
        self.svc = svc
        self.item = item
        self.aid = item["asset_id"]
        self.request = request
        self.original_fingerprint = item.get("fingerprint")
        self.source = _seal_source(self.aid, request["url"], request["index"])
        self.folder = svc.root / "cache" / (safeid("a") if self.original_fingerprint else self.aid)
        self.cancelled = threading.Event()
        self.exceeded = False
        self.child = None
        self.thread = threading.Thread(target=self.run, daemon=True, name="url-import")

    def cancel(self):
        with self.svc.lock:
            if self.item["status"] == "ready":
                return
            self.cancelled.set()
        if self.child and self.child.poll() is None:
            try:
                self.child.terminate()
            except OSError:
                pass

    def deadline(self):
        self.exceeded = True
        self.cancel()

    def save(self, **changes):
        with self.svc.lock:
            item = {**self.item, **changes}
            if self.original_fingerprint:
                if self.aid not in self.svc.web_recoveries:
                    return  # Last referencing session was deleted.
                self.svc.web_recoveries[self.aid] = item.copy()
            else:
                self.svc.store.put_asset(item)
            self.item = item

    def commit(self, info, path):
        with self.svc.lock:
            if self.cancelled.is_set():
                return False
            if self.original_fingerprint and info["fingerprint"] != self.original_fingerprint:
                raise ServiceError(
                    "FILE_CHANGED", "重新获取的素材与原视频指纹不符，已保留原会话。", 409
                )
            item = {
                **self.item,
                **info,
                "path": str(path),
                "status": "ready",
                "progress": 1,
                "web_source": self.original_fingerprint is not None or self.source is not None,
            }
            self.svc.store.put_asset(item, web_source=self.source)
            self.svc.web_recoveries.pop(self.aid, None)
            self.item = item
            return True

    def merge(self, parts):
        target = self.folder / "tracks.mkv"
        args = [ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", "-n"]
        for p in parts:
            inspect_file(p)
            args += [
                "-protocol_whitelist",
                "file,pipe",
                "-format_whitelist",
                "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,aac,mp3",
                "-i",
                str(p),
            ]
        args += [
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c",
            "copy",
            "-map_metadata",
            "-1",
            "-sn",
            "-dn",
            # Random Matroska segment/track IDs otherwise change the fingerprint
            # on every re-download of exactly the same two streams.
            "-fflags",
            "+bitexact",
            str(target),
        ]
        self.child = subprocess.Popen(
            args,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=self.folder,
        )
        while self.child.poll() is None:
            if self.cancelled.wait(0.1):
                self.cancel()
                break
            if self.svc.cache_size() > self.svc.settings.cache_limit_mb * 2**20:
                self.cancel()
                raise ServiceError("CACHE_FULL", "缓存空间不足，请清理后重试。", 409)
        if self.child.wait(timeout=8) != 0:
            raise ServiceError("MERGE_FAILED", "获取的音视频轨道无法合并，请改用本地文件。", 422)
        return target

    def run(self):
        keep = None
        created = False
        timer = threading.Timer(900, self.deadline)
        timer.daemon = True
        timer.start()
        try:
            self.folder.mkdir(parents=True)
            created = True
            if self.cancelled.is_set():
                return
            env = {
                k: v
                for k, v in os.environ.items()
                if k.upper()
                in {
                    "PATH",
                    "SYSTEMROOT",
                    "TEMP",
                    "TMP",
                    "SYSTEMDRIVE",
                    "WINDIR",
                    "LOCALAPPDATA",
                    "USERPROFILE",
                    "PROGRAMFILES",
                    "APPDATA",
                }
            }
            with subprocess.Popen(
                [sys.executable, "-I", "-B", str(ROOT / "engine/run.py"), "fetch-worker"],
                env=env,
                cwd=self.folder,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            ) as child:
                self.child = child
                if self.cancelled.is_set():
                    self.cancel()
                    return
                child.stdin.write(json.dumps(self.request).encode("ascii") + b"\n")
                child.stdin.close()
                self.request.clear()
                result = {}
                for line in child.stdout:
                    if self.cancelled.is_set():
                        self.cancel()
                        break
                    result = json.loads(line)
                    if result.get("status") == "downloading":
                        self.save(**result)
                code = child.wait(timeout=5)
            if self.cancelled.is_set():
                return
            if code or result.get("status") not in ("candidates", "failed", "fetched"):
                raise ServiceError("FETCH_FAILED", "取源进程提前结束，请重新获取。", 502, True)
            if result["status"] != "fetched":
                self.save(**result)
                return
            files = []
            for i, name in enumerate(result["parts"]):
                part = Path(name)
                if (
                    part.stem != "part" + str(i)
                    or part.name != name
                    or part.suffix not in VIDEO | AUDIO
                ):
                    raise ServiceError("FETCH_FAILED", "收到无效的媒体格式。", 422)
                files.append(self.folder / name)
            path = self.merge(files) if len(files) > 1 else files[0]
            info = inspect_file(path)
            if not 0 < info["duration_ms"] <= MAX_DURATION * 1000:
                raise ServiceError("DURATION_LIMIT", "媒体时长未知或超过 6 小时，请使用本地文件。", 422)
            if self.cancelled.is_set():
                return
            info["name"] = result["title"]
            if self.commit(info, path):
                keep = path
        except Exception as exc:  # noqa: BLE001 - never expose worker errors containing signed URLs
            problem = (
                exc
                if isinstance(exc, ServiceError)
                else ServiceError("FETCH_FAILED", "获取媒体失败，请检查网络和存储空间。", 502, True)
            )
            self.save(status="failed", error=problem.error)
        finally:
            timer.cancel()
            self.request.clear()
            try:
                if self.child and self.child.poll() is None:
                    with suppress(OSError, subprocess.TimeoutExpired):
                        self.child.kill()
                        self.child.wait(timeout=5)
                if self.cancelled.is_set():
                    error = ServiceError(
                        "FETCH_TIMEOUT" if self.exceeded else "CANCELLED",
                        "获取超时，已停止。" if self.exceeded else "已取消本次获取。",
                        408,
                        True,
                    )
                    self.save(status="failed", path=None, error=error.error)
                if created:
                    # Startup cleanup retries any file still locked by Windows.
                    with suppress(OSError):
                        for path in self.folder.iterdir():
                            if path != keep:
                                self.svc.discard_path(path)
                        if not keep:
                            self.folder.rmdir()
            finally:
                with self.svc.lock:
                    self.svc.web_tasks.pop(self.aid, None)
