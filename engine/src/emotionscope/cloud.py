"""Desktop-only cloud profiles and cancellable single-use requests."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from . import research
from .cloud_transport import ROUTES, endpoint, is_local
from .contracts import ServiceError
from .review import INSTRUCTION, evidence, parse_review

ERRORS = {
    400: "请检查模型名称、协议和输入长度。",
    401: "API 密钥无效，请重新填写。",
    403: "服务拒绝访问，请检查密钥和模型权限。",
    404: "找不到接口或模型，请检查地址和模型名称。",
    413: "内容过长，请缩短分析范围。",
    429: "调用过于频繁或额度不足，请检查可用额度。",
    504: "服务响应超时，请稍后重试。",
    "TLS": "无法验证服务证书，请检查地址。",
    "NETWORK": "无法连接模型服务，请检查地址和网络。",
    "FORMAT": "没有收到有效的模型回复，请检查接口协议。",
}


def profile(args, saved):
    if not isinstance(args, dict):
        raise ServiceError("PROFILE", "请选择有效的模型配置。")
    protocol = args.get("protocol")
    base = str(args.get("base_url") or "").strip().rstrip("/")
    model = str(args.get("model") or "").strip()
    try:
        target = endpoint(protocol, base)
    except (ValueError, TypeError):
        raise ServiceError(
            "ADDRESS", "请填写与协议匹配的 HTTPS 地址。本机回环地址也支持 HTTP。"
        ) from None
    if not model or len(model) > 200 or not model.isprintable():
        raise ServiceError("MODEL", "请填写模型名称。")
    key = str(args.get("key") or "").strip()
    record = {"protocol": protocol, "base_url": base, "model": model}
    slot = args.get("slot")
    if slot is not None:
        if not isinstance(slot, str) or not re.fullmatch(r"custom-[0-9a-f-]{36}", slot):
            raise ServiceError("PROFILE", "配置编号无效，请重新添加。")
        label = str(args.get("label") or "").strip() or model[:40]
        if not label.isprintable() or len(label) > 48:
            raise ServiceError("PROFILE", "请填写 48 个字符以内的配置名称。")
        if slot not in saved and len(saved) >= 50:
            raise ServiceError("PROFILE", "配置过多，请移除不再使用的配置。")
        record.update(slot=slot, label=label)
    previous = saved.get(slot or protocol)
    if (
        not key
        and not args.get("clear_key")
        and previous
        and previous["protocol"] == protocol
        and target == endpoint(protocol, previous["base_url"])
    ):
        key = previous["key"]
    if (
        (not key and not is_local(target))
        or len(key) > 4096
        or not all(33 <= ord(c) <= 126 for c in key)
    ):
        raise ServiceError("KEY", "请填写此地址的 API 密钥。")
    if not key:
        record["anonymous"] = True
    return {**record, "key": key}


def public(config):
    return {
        k: config[k]
        for k in ("protocol", "base_url", "model", "slot", "label", "anonymous")
        if k in config
    }


class Cloud:
    def __init__(self, svc):
        self.svc = svc
        self.run = None
        self.store = svc.store
        self.path = Path(svc.root) / "cloud.dat"
        self.lock = threading.Lock()
        self.current = None
        self.child = None
        self.cancelled = threading.Event()

    def _load(self):
        import pywintypes
        import win32crypt

        if not self.path.is_file():
            return {"active": None, "profiles": {}}
        try:
            encrypted = base64.b64decode(json.loads(self.path.read_bytes())["sealed"])
            _, clear = win32crypt.CryptUnprotectData(encrypted, None, None, None, 1)
            return json.loads(clear)
        except (ValueError, TypeError, KeyError, pywintypes.error):
            raise ServiceError(
                "PROFILE", "无法解密模型设置，请在原 Windows 账户中打开或重置。"
            ) from None

    def _save(self, config):
        import win32crypt

        from .bridge import save_private

        if not config["profiles"]:
            self.path.unlink(missing_ok=True)
            return
        encoded = json.dumps(config, ensure_ascii=False).encode("utf8")
        secret = win32crypt.CryptProtectData(encoded, "EmotionScope", None, None, None, 1)
        save_private(self.path, {"sealed": base64.b64encode(secret).decode("ascii")})

    def cancel(self, ticket=None):
        with self.lock:
            if self.current is not None and (ticket is None or self.current == ticket):
                self.cancelled.set()
                if self.child is not None and self.child.poll() is None:
                    self.child.kill()
        return True

    def stop_intervals(self, sid=None, *, wait=False):
        with self.lock:
            run = self.run
            if not run or (sid and sid != run.sid):
                return False
            run.cancel()
        if wait:
            run.thread.join()
        return True

    def start_intervals(self, args):
        from .intervals import Run

        if (
            args.get("consent") is not True
            or args.get("interval") not in (5, 10)
            or type(args["interval"]) is not int
        ):
            raise ServiceError("CONSENT", "请确认本次分段分析的服务和间隔。", 403)
        with self.lock:
            if self.run and self.run.thread.is_alive():
                raise ServiceError("BUSY", "请先停止或完成上一次分段分析。", 409)
            config = self._load()
            record = config["profiles"].get(config.get("active"))
            if not record or public(record) != args.get("profile"):
                raise ServiceError("PROFILE", "模型设置已更改，请重新确认目标服务。")
            sid = args["id"]
            if self.store.session(sid).get("model_run"):
                raise ServiceError("ALREADY_STARTED", "此会话已经请求过分段分析。", 409)
            workers = [Cloud(self.svc), Cloud(self.svc)]
            for w in workers:
                w.current = sid
            run = Run(self.store, sid, args["interval"], record, workers)
            run.update()
            self.run = run
            run.thread.start()
            return dict(run.state)

    def save_study(self, args, preview, result=None):
        self.store.save_report(
            args["id"],
            "study",
            {
                "target": {
                    k: args[k] for k in ("id", "segment", "from_ms", "to_ms", "grouped") if k in args
                },
                "choice": research.Choice.model_validate(args["choice"]).model_dump(),
                "preview": preview,
                "result": result,
            },
        )

    def call(self, args):
        action, ticket = args.get("action"), args.get("ticket")
        if action == "results":
            return self.store.reports(args["id"], args.get("after", -1))
        if action == "intervals":
            return self.start_intervals(args)
        if action == "stop_intervals":
            return self.stop_intervals(args["id"])
        if action == "behavior":
            from .behavior import analyze

            report = analyze(self.store, args)
            self.store.save_report(args["id"], "behavior", report)
            return report
        if action == "research_lines":
            return research.catalog(self.store, args)
        if action == "research_preview":
            preview = research.prepare(self.store, args)
            self.save_study(args, preview)
            return preview
        if action == "cancel" and ticket:
            return self.cancel(ticket)
        with self.lock:
            if action in ("save", "remove", "reset") and self.run and self.run.thread.is_alive():
                raise ServiceError("BUSY", "请先停止分段分析，再修改模型配置。", 409)
            if action == "reset":
                self.path.unlink(missing_ok=True)
                return True
            config = self._load()
            profiles = config["profiles"]
            if action == "profiles":
                return {
                    "active": config["active"],
                    "profiles": {k: public(v) for k, v in profiles.items()},
                }
            if action == "save":
                record = profile(args["profile"], profiles)
                config["active"] = record.get("slot") or record["protocol"]
                profiles[config["active"]] = record
                self._save(config)
                return True
            slot = args.get("slot") or args.get("protocol")
            if action == "remove" and isinstance(slot, str) and (slot in profiles or slot in ROUTES):
                profiles.pop(slot, None)
                if slot == config["active"]:
                    config["active"] = next(iter(profiles), None)
                self._save(config)
                return True
            if action not in ("test", "review", "research") or args.get("consent") is not True:
                raise ServiceError("CONSENT", "本次请求需要单独确认。", 403)
            if self.current is not None:
                raise ServiceError("BUSY", "请先完成或取消当前模型请求。", 409)
            if not isinstance(ticket, str) or not 1 <= len(ticket) <= 80:
                raise ServiceError("TICKET", "请重新发起分析。")
            if action == "test":
                record = profile(args["profile"], profiles)
            else:
                record = profiles.get(config["active"])
                if not record or public(record) != args.get("profile"):
                    raise ServiceError("PROFILE", "模型设置已更改，请重新打开分析。")
            self.current = ticket
            self.cancelled.clear()
        try:
            if action == "test":
                self._send(record, "Reply briefly.", "Reply OK.")
                return True
            if action == "research":
                preview = research.prepare(self.store, args)
                if args.get("stamp") != preview["stamp"]:
                    raise ServiceError("STALE", "复核内容已变更，请重新预览后再发送。")
                data = preview["data"]
                answer = self._send(record, research.instruction(data), research.payload(data))
                result = research.parse_research(answer, data)
                self.save_study(
                    args, preview, dict(result, model=record["model"], protocol=record["protocol"])
                )
                return result
            points, text = evidence(
                self.store, args["id"], args["segment"], args["from_ms"], args["to_ms"], self.cancelled
            )
            answer = self._send(record, INSTRUCTION, text)
            report = parse_review(answer, points)
            report["speech_count"] = sum(len(p.get("speech", ())) for p in points)
            self.store.save_report(
                args["id"],
                "review",
                dict(
                    report,
                    model=record["model"],
                    segment=args["segment"],
                    from_ms=args["from_ms"],
                    to_ms=args["to_ms"],
                ),
            )
            return report
        finally:
            with self.lock:
                self.current = self.child = None

    def _send(self, record, instruction, text):
        payload = json.dumps(
            {"profile": record, "instruction": instruction, "text": text}, ensure_ascii=False
        ).encode("utf8")
        if len(payload) >= 256 * 1024:
            raise ServiceError("RANGE", "请缩短分析范围。")
        with self.lock:
            if self.cancelled.is_set():
                raise ServiceError("CANCELLED", "已取消。")
            self.child = subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(__file__).with_name("cloud_transport.py"))],
                env={
                    k: v
                    for k, v in os.environ.items()
                    if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
                },
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        with self.child as child:
            try:
                raw, _ = child.communicate(payload, timeout=90)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                raise ServiceError("TIMEOUT", ERRORS[504], 504) from None
        if self.cancelled.is_set():
            raise ServiceError("CANCELLED", "已取消。")
        if child.returncode or not raw:
            raise ServiceError("WORKER", "无法启动模型请求，请重试。", 502)
        result = json.loads(raw)
        if "error" in result:
            message = ERRORS.get(result["error"], "模型服务请求失败，请检查地址或稍后再试。")
            raise ServiceError(
                "CLOUD", message, 502, retryable=result["error"] in (408, 500, 502, 503, 504)
            )
        return result["text"]
