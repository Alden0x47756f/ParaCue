"""Small RPC surface shared by a trusted desktop and a capability-scoped CLI."""

from __future__ import annotations

import os
import struct
import threading
from pathlib import Path

import psutil

from .access import Access, denied
from .analysis.contrast import Comparison
from .analysis.contrast import available as comparison_available
from .cloud import Cloud
from .contracts import (
    AssetRef,
    Control,
    MarkerRequest,
    Query,
    ServiceError,
    SessionRequest,
    SpeakerEdit,
)
from .export import write_export


class Commands:
    def __init__(self, svc):
        self.svc = svc
        self.exit = threading.Event()
        self.owner = None
        self.http = None
        self.captures = {}
        self.export_rows: dict[str, int] = {}
        self.cloud = Cloud(svc)
        self.comparison = Comparison()
        self.benchmark = None

    def close(self):
        self.comparison.cancel()
        self.cloud.cancel()
        self.cloud.stop_intervals(wait=True)
        if self.benchmark and self.benchmark.thread.is_alive():
            self.benchmark.cancelled.set()
            self.benchmark.thread.join(timeout=6)
        if self.http:
            self.http.stop()
        imports = list(self.svc.web_tasks.values())
        for task in imports:
            task.cancel()
        for task in imports:
            task.thread.join(timeout=5)
        previews = list(self.svc.transcodes.values())
        for task in previews:
            task.cancel()
        for task in previews:
            task.thread.join(timeout=5)

    def _cli_create(self, args, *, batch):
        svc = self.svc
        with svc.lock:
            # Recheck each item, including re-use of an ID after a grant changed.
            config = svc.settings.cli
            root = config.import_root
            cap = Access(set(config.permissions), set(config.topics), label="cli")
            cap.require("create")
            if batch:
                cap.require("read")
            req = SessionRequest.model_validate(args["request"])
            if (
                not isinstance(req.source, AssetRef)
                or req.follow_player
                or (batch and req.mode != "batch")
            ):
                denied()
            cap.select(req.modules)
            if req.retention.transcript:
                cap.require("transcript")
            if req.retention.mesh:
                cap.require("mesh")
            if root and Path(root).is_absolute():
                cap.roots = (Path(root),)
            if batch and "path" in args:
                if not cap.roots:
                    raise ServiceError("FORBIDDEN", "请先在命令行设置中授权素材目录。", 403)
                path = cap.check_path(args["path"])
                req.source.asset_id = svc.import_file(path, cli_import=True)["asset_id"]
            asset = svc.store.asset(req.source.asset_id)
            if asset.get("cli_import"):
                cap.check_path(asset["path"])
            return cap.create(svc, req)

    def call(self, method, args, admin):
        svc = self.svc
        store = svc.store
        sid = args.get("id")
        cap = (
            Access(set(svc.settings.cli.permissions), set(svc.settings.cli.topics), label="cli")
            if not admin
            else None
        )
        if not admin:
            if method == "capabilities":
                cap.require("read")
                return dict(
                    cap.filtered_caps(svc),
                    batch_files=bool(
                        getattr(svc.settings.cli, "import_root", None) and "create" in cap.permissions
                    ),
                )
            if method in {"create", "batch_item"}:
                return self._cli_create(args, batch=method == "batch_item")
            if method == "export":
                cap.require("export", sid)
            else:
                cap.require("read", sid)
            if method not in {"status", "sessions", "events", "stream", "snapshot", "export", "turns"}:
                denied()

        if method == "turns" and cap:
            from .analysis.review import read

            return read(store, sid, args.get("query", {}), cap)
        if method == "edit_turn" and admin:
            from .analysis.review import edit

            return edit(store, sid, args["edit"])

        if method == "question_hint" and admin:
            from .analysis.review import question_hint

            return question_hint(store, sid, args["query"])

        if method == "study_observe" and admin:
            from .analysis.reaction import observe

            return observe(store, sid, args)

        if method == "response_process" and admin:
            from .analysis.responses import read

            return read(store, sid, args)

        if method == "sessions":
            items = store.list_sessions(
                limit=min(1000, max(1, args.get("limit", 100))),
                offset=max(0, args.get("offset", 0)),
                status=args.get("status"),
            )
            return [dict(cap.present(i), asset_id=i.get("asset_id")) for i in items] if cap else items
        if method == "status":
            info = store.session(sid)
            # The local CLI can address the asset without exposing a media path or name.
            return dict(cap.present(info), asset_id=info.get("asset_id")) if cap else info
        if method == "export_progress" and admin:
            return self.export_rows.get(args["ticket"], 0)
        if method in {"events", "snapshot", "stream", "export"}:
            q = dict(args.get("query", {}))
            if cap:
                q["topics"] = cap.select(q.get("topics"))
            if method == "events":
                page = store.events(sid, Query(**q))
                if admin:
                    store.add_temporal(sid, page["data"])
                return page
            if method == "snapshot":
                return store.snapshot(sid, **q)
            if method == "stream":
                return store.stream(sid, **q)
            ticket = args.get("ticket") if admin else None
            if not ticket:
                return write_export(store, sid, Query(**q), args["format"], args["target"])

            def progress(rows):
                self.export_rows[ticket] = rows

            try:
                return write_export(store, sid, Query(**q), args["format"], args["target"], progress)
            finally:
                self.export_rows.pop(ticket, None)
        if method == "attach":
            pid = int(args["pid"])
            if self.owner is not None and self.owner.pid != pid and self.owner.is_running():
                raise ServiceError("OWNER", "另一个桌面窗口正在使用引擎。", 409)
            self.owner = psutil.Process(pid)
            return {"pid": os.getpid(), "v": 1}
        if method == "exit":
            self.exit.set()
            return True
        if method == "capabilities":
            from .analysis.valence import CHECKPOINT

            return dict(
                svc.capabilities(),
                local_contrast=comparison_available(),
                signal_contrast=CHECKPOINT.is_file(),
            )
        if method == "compare_segment" and admin:
            return self.comparison.call(svc, args)
        if method == "settings":
            return svc.settings.model_dump()
        if method == "cloud" and admin:
            return self.cloud.call(args)
        if method == "configure":
            return svc.configure(args["changes"])
        if method == "asset":
            from .sources.web import desktop_asset

            return desktop_asset(svc, args["asset_id"])
        if method == "import":
            return svc.import_file(args["path"])
        if method == "relink":
            return svc.relink(args["asset_id"], args["path"])
        if method == "create":
            req = SessionRequest.model_validate(args["request"])
            with svc.lock:
                if (
                    isinstance(req.source, AssetRef)
                    and not (req.mode == "live" and req.follow_player)
                    and store.asset(req.source.asset_id)["kind"] != "image"
                ):
                    raise ServiceError("REALTIME_REQUIRED", "请在桌面端随播放实时分析。", 422)
                if svc.jobs:
                    raise ServiceError("BUSY", "请先完成或取消当前分析。", 409)
                return svc.create(req)
        if method == "repair_captions":
            return svc.repair_captions(sid, args.get("segment", 0))
        if method == "playback":
            return svc.playback(sid, args)
        if method == "marker":
            return svc.marker(sid, MarkerRequest(**args["marker"]))
        if method == "rename_speaker":
            edit = SpeakerEdit.model_validate(args["speaker"])
            return store.rename_speaker(sid, edit.speaker_id, edit.name.strip())
        if method == "control":
            return svc.control(sid, Control(**args["command"]), expected_segment=args.get("segment"))
        if method == "delete":
            if store.session(sid)["status"] in ("completed", "failed", "cancelled"):
                self.comparison.cancel(sid)
                self.cloud.stop_intervals(sid, wait=True)
            svc.delete(sid)
            return True
        if method == "overview":
            from .views import overview

            return overview(store, sid, **args.get("view", {}))
        if method == "frame":
            import cv2

            from .sources.file import locate

            asset = store.asset(args["asset_id"])
            if not asset.get("path"):
                raise ServiceError("EXPIRED", "原始画面已清理。", 404)
            frame = locate(asset["path"], asset, int(args["at_ms"]), int(args.get("direction", 0)))
            ok, image = cv2.imencode(
                ".png", cv2.cvtColor(frame.value, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_PNG_COMPRESSION, 2]
            )
            if not ok:
                raise ServiceError("PREVIEW_FAILED", "无法显示画面。", 422)
            return struct.pack("<Q", frame.ms) + image.tobytes()
        if method == "web":
            from .sources.web import fetch

            return fetch(
                svc,
                args.get("url"),
                args.get("consent", False),
                args.get("index"),
                once=args.get("once", False),
                asset_id=args.get("asset_id"),
            )
        if method == "preview":
            from .sources.preview import convert

            return convert(
                svc,
                args["asset_id"],
                args.get("consent", False),
                args.get("track", 0),
                args.get("channels"),
            )
        if method == "cancel_asset":
            for table in (svc.web_tasks, svc.transcodes):
                if task := table.get(args["asset_id"]):
                    task.cancel()
            return True
        if method == "devices":
            svc.user_devices = args["devices"]
            return True
        if method in {"start_capture", "feed", "capture_error", "end_capture", "cameras", "live_frame"}:
            if method == "start_capture" and args["request"].get("mode") != "live":
                raise ServiceError("REALTIME_REQUIRED", "采集仅支持实时分析。", 422)
            from .sources.live import command

            return command(self, method, args)
        if method in {"benchmark", "benchmark_status", "cancel_benchmark"}:
            from .benchmark import command

            return command(self, method, args)
        if method == "http_on":
            from .api import LocalAPI

            if not self.http:
                self.http = LocalAPI(svc)
            return self.http.start(**args)
        if method == "http_off":
            if self.http:
                self.http.stop()
            return True
        if method == "http_status":
            return {"port": self.http.port if self.http else None}
        raise ServiceError("UNKNOWN_COMMAND", "未知的命令。", 404)
