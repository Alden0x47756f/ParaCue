"""Shared local application service for desktop, API and CLI clients."""

from __future__ import annotations
from collections import deque
from pathlib import Path
import hashlib
import contextlib
import re
import threading
import time

from .contracts import (
    wants_gpu,
    AssetRef,
    Control,
    MarkerRequest,
    ServiceError,
    SessionRequest,
    in_region,
    manifests,
    Retention,
)
from .core.events import Draft
from .core.jobs import Cancelled, Finish, Suspended, Job, Runner, TERMINAL
from .settings import Settings, DATA, ModelRegistry, local_path
from .sources.file import inspect_file, fingerprint
from .storage.store import Store, safeid, now_ms


class SessionService:
    def __init__(self, data=DATA, settings=None, start_worker=True):
        self.startup_notice = None
        try:
            self.settings = settings or Settings.read()
        except ServiceError as exc:
            if exc.error["code"] != "CONFIG_INVALID":
                raise
            self.settings = Settings(history=False)
            self.startup_notice = (
                "配置文件无法读取，已临时使用仅本机设置并关闭默认历史。再次保存设置时会备份原文件。"
            )
        self.store = Store(data)
        self.root = data
        try:
            self.registry = ModelRegistry(self.settings.model_dir)
        except (ServiceError, OSError):
            self.settings.model_dir = "models"
            self.registry = ModelRegistry("models")
            self.startup_notice = "配置的模型目录不可用，本次临时使用程序内置模型。请检查设置。"
        self.pool = None
        self.lock = threading.Condition(threading.RLock())
        self.queue = deque()
        self.jobs = {}
        self.current = None
        self.closed = False
        self.profiling = False
        self.user_devices = []
        self.web_tasks = {}
        # Pending downloads never overwrite a session's last known media record.
        self.web_recoveries = {}
        self.transcodes = {}
        self.repairs = {}
        self.last_run = time.monotonic()
        self.worker = None
        self.recover()
        self.cleanup()
        if start_worker:
            self.worker = threading.Thread(target=self._worker, name="analysis", daemon=True)
            self.worker.start()

    def recover(self):
        for info in self.store.list_sessions(limit=0):
            if info.get("model_run", {}).get("state") in ("waiting", "running", "checking"):
                self.store.update(info["id"], model_run={**info["model_run"], "state": "interrupted"})
            if info.get("repairing"):
                self.store.update(
                    info["id"], repairing=False, repair_error="补转写已中断，可重新开始。"
                )
            if info["status"] in TERMINAL:
                continue
            req = SessionRequest.model_validate(info["request"])
            if info.get("asset_id") and req.mode == "batch":
                self.store.update(info["id"], status="paused", interrupted=True, ending=False)
            else:
                self.store.update(
                    info["id"],
                    status="failed",
                    error=ServiceError(
                        "INTERRUPTED", "上次采集或同步观看已中断，已提交的结果仍可查看。", 409
                    ).error,
                )

    def capabilities(self):
        models = self.registry.check()
        ready = {
            m: all(r["ready"] for r in models.values() if r["module"] == m)
            for m in ["pyfeat", "mediapipe", "silero", "sensevoice", "sensevoice_cuda", "yunet"]
        }
        import importlib.util

        ready["pyfeat"] = (
            ready["pyfeat"] and ready["yunet"] and importlib.util.find_spec("feat") is not None
        )
        catalog = []
        for name, desc in manifests().items():
            enabled = True
            backends = ["cpu"]
            if name in {"body.action", "body.motion"}:
                enabled = (ready["pyfeat"] or ready["mediapipe"]) and all(
                    models.get(k, {}).get("ready")
                    for k in ("pose_landmarker_full.task", "hand_landmarker.task")
                )
            if name.startswith("face."):
                if name in {"face.au", "face.expression"}:
                    enabled = ready["pyfeat"]
                else:
                    enabled = ready["mediapipe"] or ready["pyfeat"]
                backends = ["cuda", "cpu"] if ready["pyfeat"] else ["cpu"]
            if name in {"speech.text", "audio.expression"}:
                enabled = ready["sensevoice"]
                if ready.get("sensevoice_cuda"):
                    backends = ["cuda", "cpu"]
            if name == "audio.vad":
                enabled = ready["silero"]
                if enabled:
                    backends = ["cuda", "cpu"]
            if name == "state.expression":
                enabled = ready["pyfeat"] or ready["sensevoice"]
            catalog.append(
                {
                    **desc,
                    "available": bool(enabled),
                    "backends": backends,
                    "recommended_hz": 4
                    if name in {"body.action", "body.motion"}
                    else 10
                    if name in {"face.au", "face.expression"}
                    else 30
                    if name.startswith("face")
                    else None,
                    "unavailable_reason": None if enabled else "model_missing",
                }
            )
        return dict(
            protocol=1,
            startup_notice=self.startup_notice,
            sources=["file", "web", "roi", "camera", "mic", "loopback", "process"],
            modes=["live", "batch"],
            backends=["cuda", "cpu"],
            modules=catalog,
            models=models,
            network=self.settings.network,
            permissions=["read", "create", "control", "delete", "export"],
            cache={"quota_mb": self.settings.cache_limit_mb, "used_bytes": self.cache_size()},
        )

    def import_file(self, path, kind="file", cache=False, asset_id=None, *, cli_import=False):
        path = local_path(path)
        info = inspect_file(path)
        asset = dict(
            **info,
            path=str(path),
            asset_id=asset_id or safeid("a"),
            status="ready",
            origin=kind,
            cache=cache,
            created_ms=now_ms(),
        )
        if cli_import:
            asset["cli_import"] = True
        self.store.put_asset(asset)
        return asset

    def relink(self, aid, path):
        asset = self.store.asset(aid)
        expired_web = asset.get("origin") == "web" and asset.get("status") == "expired"
        if asset.get("cache") and (not expired_web or asset.get("web_source")):
            raise ServiceError("RELINK_FORBIDDEN", "只能重新关联本地原始文件。", 403)
        path = local_path(path)
        if not path.is_file() or fingerprint(path) != asset["fingerprint"]:
            raise ServiceError("FILE_CHANGED", "所选文件与原来的素材指纹不符。", 409)
        if asset.get("archived") and asset.get("path") and Path(asset["path"]).is_file():
            raise ServiceError("ARCHIVED", "已保留本机副本，无需重新关联。", 409)
        asset.update(path=str(path), name=path.name, archived=False)
        if expired_web:
            # A user-supplied local file must never be deleted as a download.
            asset.update(origin="file", cache=False, status="ready")
        self.store.put_asset(asset)
        return asset

    def verify(self, asset, req=None):
        if asset["status"] != "ready":
            raise ServiceError("NOT_READY", "素材还未就绪或缓存已清理。", 409)
        path = local_path(asset["path"])
        if not path.is_file():
            raise ServiceError("FILE_MISSING", "原始素材已移动，请重新关联。", 404)
        if fingerprint(path) != asset["fingerprint"]:
            raise ServiceError("FILE_CHANGED", "素材已变更，请另建新任务。", 409)
        if req:
            for channel in req.channels:
                if channel not in asset["channels"]:
                    raise ServiceError(
                        "TRACK_MISSING",
                        "所选文件没有音轨。" if channel == "audio" else "所选文件没有画面。",
                        422,
                        details=[{"field": "channels", "reason": channel + "_unavailable"}],
                    )
            if "audio" in req.channels and req.source.audio_track >= len(asset["audio_tracks"]):
                raise ServiceError("TRACK_MISSING", "所选音轨不存在。", 422)
            if req.visual_region and asset["kind"] != "video":
                raise ServiceError("INVALID_REGION", "画面框选只适用于视频。", 422)
            if asset["kind"] == "image" and req.range.from_ms:
                raise ServiceError("INVALID_RANGE", "单图的时间固定为 0。", 422)
            if asset["duration_ms"] > 1 and (
                req.range.from_ms >= asset["duration_ms"]
                or req.range.to_ms is not None
                and req.range.to_ms > asset["duration_ms"] + 1
            ):
                raise ServiceError("INVALID_RANGE", "选区超出了素材时长。", 422)

    def create(self, req: SessionRequest, scope="desktop", key=None, live=None):
        token = None
        with self.lock:
            if key:
                if len(key) > 160:
                    raise ServiceError("KEY_TOO_LONG", "请求编号过长。")
                # An omitted model follows settings. Preserve old hashes and distinguish explicit rules.
                omit = {"body_model"} if "body_model" not in req.model_fields_set else set()
                if req.visual_region is None:
                    omit.add("visual_region")
                payload = req.model_dump_json(exclude=omit).encode()
                token = (scope, key, hashlib.sha256(payload).hexdigest())
                known = self.store.idempotent(*token)
                if known:
                    return known
            if req.gpu_batch is None:
                req = req.model_copy(update={"gpu_batch": self.settings.gpu_batch})
            # Use the saved policy for omitted fields (including CLI/API requests).
            defaults = {
                k: getattr(self.settings, k)
                for k in ("backend", "devices")
                if k not in req.model_fields_set
            }
            if "body.action" in req.modules and "body_model" not in req.model_fields_set:
                defaults["body_model"] = self.settings.body_model
            if defaults:
                req = req.model_copy(update=defaults)
            if req.speech_backend is None:
                req = req.model_copy(update={"speech_backend": self.settings.speech_backend})
            if self.closed:
                raise ServiceError("CLOSING", "程序正在退出。", 409)
            if self.profiling:
                raise ServiceError("PROFILING", "请先完成或停止设置中的性能测试。", 409)
            if self.repairs:
                raise ServiceError("BUSY", "正在补转写，请等待完成。", 409)
            if len(self.jobs) >= 128:
                raise ServiceError("QUEUE_FULL", "任务队列已满，请稍候。", 429, True)
            is_file = isinstance(req.source, AssetRef)
            if is_file:
                asset = self.store.asset(req.source.asset_id)
                self.verify(asset, req)
                if req.retention.media and not asset.get("cache") and scope != "desktop":
                    raise ServiceError("ARCHIVE", "请在桌面端选择是否保留本地副本。", 403)
                if not req.retention.allow_spool and asset.get("cache"):
                    raise ServiceError("SPOOL_DISABLED", "使用下载缓存需要允许暂存。", 403)
                if asset["kind"] == "image" and req.mode == "live":
                    req = req.model_copy(update={"mode": "batch", "follow_player": False})
            elif live is None:
                raise ServiceError("VISIBLE_CAPTURE_REQUIRED", "请在桌面端选择来源并确认采集。", 403)
            else:
                asset = None
            if (not is_file or req.mode == "live") and self.jobs:
                raise ServiceError("BUSY", "正在处理其他任务，请先完成或取消，再开始实时分析。", 409)
            sid = safeid("s")
            job = Job(sid, req, start=req.range.from_ms, clock=req.range.from_ms, live=live)
            name = (
                asset["name"]
                if asset
                else {
                    "roi": "屏幕选区",
                    "camera": "摄像头",
                    "mic": "麦克风",
                    "process": "应用声音",
                    "loopback": "系统声音",
                }[req.source.kind]
            )
            info = dict(
                id=sid,
                status="queued",
                created_ms=now_ms(),
                name=name,
                kind=asset["kind"] if asset else req.source.kind,
                asset_id=asset["asset_id"] if asset else None,
                fingerprint=asset["fingerprint"] if asset else None,
                duration_ms=asset["duration_ms"] if asset else 0,
                progress_ms=job.start,
                segment_id=0,
                checkpoint_ms=0,
                modules=req.modules,
                config_version=1,
                request=req.model_dump(),
                model_hashes={n: m["sha256"] for n, m in self.registry.files.items()},
                backend={},
                dropped=0,
                error=None,
                watermark_seq=0,
            )
            self.store.create(info, token)
            self.enqueue(job)
            return info

    def configure(self, changes):
        safe = {k: v for k, v in changes.items() if k in Settings.model_fields and k != "version"}
        updated = Settings.model_validate({**self.settings.model_dump(), **safe})
        if "cli" in safe:
            if not updated.cli.import_root or "create" not in updated.cli.permissions:
                updated.cli.import_root = None
            else:
                root = local_path(updated.cli.import_root)
                if not root.is_dir():
                    raise ServiceError("INVALID_ROOT", "请选择存在的本机素材目录。", 422)
                updated.cli.import_root = str(root)
        with self.lock:
            if self.settings.model_dir != updated.model_dir:
                if self.jobs or self.profiling:
                    raise ServiceError("BUSY", "结束当前任务后再更换模型目录。", 409)
                registry = ModelRegistry(updated.model_dir)
                if self.pool:
                    self.pool.release()
                    self.pool = None
                self.registry = registry
            updated.save(backup_invalid=bool(self.startup_notice))
            self.startup_notice = None
            self.settings = updated
            return updated.model_dump()

    def enqueue(self, job):
        self.jobs[job.id] = job
        self.queue.append(job)
        self.lock.notify_all()

    def transition(self, job, status, **changes):
        with job.condition:
            job.was = status
            return self.store.update(job.id, status="paused" if job.paused else status, **changes)

    def control(self, sid, ctl: Control, *, expected_segment=None):
        with self.lock:
            info = self.store.session(sid)
            act = ctl.action
            job = self.jobs.get(sid)
            if info["status"] in TERMINAL:
                raise ServiceError("ALREADY_ENDED", "任务已经结束。", 409)
            if not job and info["status"] == "paused" and act == "resume":
                if self.profiling:
                    raise ServiceError("PROFILING", "请先停止性能测试。", 409)
                req = SessionRequest.model_validate(info["request"])
                if not isinstance(req.source, AssetRef):
                    stored = self.store.asset(info["asset_id"])
                    req = req.model_copy(
                        update={
                            "source": AssetRef(kind="asset", asset_id=info["asset_id"]),
                            "channels": stored["channels"],
                        }
                    )
                asset = self.store.asset(req.source.asset_id)
                self.verify(asset, req)
                if info["model_hashes"] != {n: m["sha256"] for n, m in self.registry.files.items()}:
                    raise ServiceError("MODELS_CHANGED", "模型版本已经变化，请新建分析任务。", 409)
                start = max(req.range.from_ms, info["checkpoint_ms"])
                job = Job(sid, req, segment=info["segment_id"], start=start, checkpoint=start)
                self.enqueue(job)
                return self.store.update(
                    sid, status="queued", interrupted=False, ending=False, error=None, ended_ms=None
                )
            if act == "cancel" and (not job or job in self.queue):
                if job:
                    self.queue.remove(job)
                    self.jobs.pop(sid, None)
                    if job.live:
                        job.live.close()
                self.remove_cache(info)
                return self.store.update(sid, status="cancelled", ended_ms=now_ms())
            if not job:
                raise ServiceError("INVALID_STATE", "此任务只能恢复或取消。", 409)
            with job.condition:
                if job.stop is not None:
                    raise ServiceError("ENDING", "正在结束任务。", 409)
                status = info["status"]
                changes = {}
                if act == "pause" and status in {"running", "capturing", "queued", "preparing"}:
                    job.was = status
                    job.paused = True
                    job.pause_begin = time.monotonic()
                    status = "paused"
                elif act == "resume" and job.paused:
                    job.paused = False
                    if job.pause_begin is not None:
                        job.paused_seconds += time.monotonic() - job.pause_begin
                    if job.live and not job.live.closed:
                        job.force_segment = job.req.mode == "live" and job.live.ready
                        job.live.drain()
                    status = job.was
                elif act in {"finish", "cancel"} and job not in self.queue:
                    job.stop = act
                    job.paused = False
                elif act in {"clock", "seek", "region"} and not job.device and job.req.mode == "live":
                    if (
                        act == "clock"
                        and expected_segment is not None
                        and (
                            job.seek is not None
                            or expected_segment != job.segment
                            or ctl.at_ms < job.clock
                        )
                    ):
                        # A delayed player callback must not advance a different continuous segment.
                        return info
                    t = ctl.at_ms
                    if not job.req.range.from_ms <= t <= (job.req.range.to_ms or info["duration_ms"]):
                        raise ServiceError("INVALID_TIME", "定位已超出所选范围。", 422)
                    if act == "region":
                        if info["kind"] != "video" or "visual" not in job.req.channels:
                            raise ServiceError("INVALID_STATE", "当前任务没有视频画面。", 409)
                        if expected_segment is not None and expected_segment != job.segment:
                            raise ServiceError("INVALID_STATE", "播放位置已变更，请重新框选。", 409)
                        updated = {"visual_region": ctl.visual_region, "selected_point": None}
                        changes["request"] = {**info["request"], **updated}
                        job.req = job.req.model_copy(update=updated)
                        job.user_point = None
                        job.region_changed = True
                    job.clock = t
                    job.last_clock = time.monotonic()
                    if act in {"seek", "region"}:
                        job.seek = t
                        if job.req.follow_player:
                            job.was = "preparing"
                            status = "paused" if job.paused else "preparing"
                elif (
                    act == "parallel"
                    and job.req.mode == "batch"
                    and wants_gpu(job.req, "pyfeat")
                    and "visual" in job.req.channels
                    and job.req.vision != "mediapipe"
                    and info.get("kind") != "image"
                ):
                    if info.get("backend", {}).get("pyfeat", {}).get("backend") == "cpu":
                        raise ServiceError(
                            "CUDA_NOT_ACTIVE", "当前任务正在使用 CPU，无法调整 GPU 并行帧数。", 409
                        )
                    job.req = job.req.model_copy(update={"gpu_batch": ctl.gpu_batch})
                    job.next_batch = ctl.gpu_batch
                    job.condition.notify_all()
                    return self.store.update(
                        sid, request={**info["request"], "gpu_batch": ctl.gpu_batch}
                    )
                elif act in {"select", "unselect"} and "visual" in job.req.channels:
                    if job.req.subject == "multi":
                        raise ServiceError("MULTI_FACE", "请在时间轴切换分析对象。", 409)
                    if act == "select":
                        if not in_region(job.req.visual_region, ctl.point):
                            raise ServiceError("OUTSIDE_REGION", "请在框选区域内选择人脸。", 422)
                        shown = job.live.shown if job.live and not job.live.closed else None
                        job.user_point = ctl.point, ctl.at_ms, shown
                    else:
                        job.user_point = None, None, None
                else:
                    raise ServiceError("INVALID_STATE", "当前任务状态不支持此操作。", 409)
                job.condition.notify_all()
                if act in {"clock", "select", "unselect"}:
                    return info
                self.lock.notify_all()
                return self.store.update(
                    sid, status=status, ending=job.stop is not None, paused_reason=None, **changes
                )

    def _worker(self):
        while True:
            with self.lock:
                while not self.closed and not any(not j.paused for j in self.queue):
                    self.lock.wait(2.0)
                    if self.pool and time.monotonic() - self.last_run > 90:
                        self.pool.release()
                        self.pool = None
                if self.closed:
                    return
                job = next(j for j in self.queue if not j.paused)
                self.queue.remove(job)
                self.current = job
            status = "completed"
            error = None
            try:
                self.transition(job, "preparing")
                asset = None
                if not job.device:
                    asset = self.store.asset(job.req.source.asset_id)
                    self.verify(asset, job.req)
                    if job.req.retention.signals and job.req.retention.media and not asset["cache"]:
                        from .storage.archive import preserve

                        asset = preserve(self.store, job, asset)
                if self.pool is None:
                    from .vision.models import Pool

                    self.pool = Pool(self.registry)
                self.pool.prepare(job.req)
                # Keep only shared weights between jobs. A local runner would
                # otherwise retain the last user's face until another job runs.
                Runner(self, job).run(asset)
            except Cancelled:
                status = "cancelled"
            except Suspended:
                status = "paused"
            except Finish:
                status = "completed"
            except Exception as exc:
                status = "failed"
                if isinstance(exc, ServiceError):
                    error = exc.error
                else:
                    import traceback

                    # Neither media paths, model inputs nor exception text go to the support log.
                    trace = traceback.extract_tb(exc.__traceback__)
                    diagnostic = " > ".join(
                        f"{Path(frame.filename).name}@{frame.lineno}" for frame in trace[-5:]
                    )
                    error = ServiceError(
                        "ANALYSIS_FAILED",
                        "分析中断，已提交的结果仍可用。",
                        500,
                        details=[{"reason": type(exc).__name__, "stage": diagnostic}],
                    ).error
            finally:
                with self.lock:
                    job.user_point = None
                    if job.stop == "cancel":
                        status = "cancelled"
                    if job.live:
                        job.live.close()
                    self.jobs.pop(job.id, None)
                    self.current = None
                    self.last_run = time.monotonic()
                    try:
                        self.store.flush(job.id)
                        entry = self.store.session(job.id)
                        if status == "completed" and job.device and entry["duration_ms"] == 0:
                            self.store.update(job.id, duration_ms=entry["progress_ms"])
                        if status == "cancelled" or (
                            status == "completed" and not job.req.retention.media
                        ):
                            self.remove_cache(entry, replay=status == "completed")
                        self.store.update(
                            job.id,
                            status=status,
                            error=error,
                            ending=False,
                            interrupted=status == "paused",
                            ended_ms=now_ms() if status in TERMINAL else None,
                        )
                    except Exception:
                        # Keep the worker alive if a removable disk goes offline. Recovery
                        # checks unfinished sessions again on the next clean start.
                        import contextlib

                        with contextlib.suppress(Exception):
                            self.store.update(
                                job.id,
                                status="failed",
                                ending=False,
                                error=ServiceError(
                                    "STORAGE", "写入或清理本地数据失败，请检查磁盘空间与权限。", 500
                                ).error,
                            )
                    finally:
                        self.lock.notify_all()

    def playback(self, sid, args):
        """Save only presentation state. It never changes processing or source timestamps."""
        with self.store.lock:
            info = self.store.session(sid)
            span = info["request"]["range"]
            low, high = span["from_ms"], span["to_ms"] or info["duration_ms"]
            pos, ranges = args.get("at_ms"), args.get("ranges")
            if (
                not info["request"].get("follow_player")
                or type(pos) is not int
                or not 0 <= pos <= info["duration_ms"]
                or not isinstance(ranges, list)
                or len(ranges) > 4096
            ):
                raise ServiceError("RANGE", "无效的播放位置。")
            prev = low
            for pair in ranges:
                if (
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or not all(type(t) is int for t in pair)
                    or not prev <= pair[0] < pair[1] <= high
                ):
                    raise ServiceError("RANGE", "无效的播放区间。")
                prev = pair[1]
            view = dict(at_ms=pos, ranges=ranges, all=args.get("all") is True)
            self.store.update(sid, playback=view)
            return True

    def repair_captions(self, sid, segment):
        from .audio.repair import Repair

        with self.lock:
            if self.jobs or self.repairs or self.profiling or self.closed:
                raise ServiceError("BUSY", "请先等待当前分析结束。", 409)
            info = self.store.session(sid)
            if info["status"] not in TERMINAL or not info.get("asset_id"):
                raise ServiceError("NO_AUDIO", "需要已结束且保留了原片的会话。", 409)
            task = Repair(self, info, segment)
            self.repairs[sid] = task
            updated = self.store.update(sid, repairing=True, repair_error=None, repair_progress=0)
            task.thread.start()
            return updated

    def marker(self, sid, mark: MarkerRequest):
        info = self.store.session(sid)
        if mark.segment_id > info["segment_id"] or mark.at_ms > (
            info["duration_ms"] or info["progress_ms"]
        ):
            raise ServiceError("INVALID_TIME", "标记位置超出范围。", 422)
        draft = Draft(
            "user.marker",
            mark.at_ms,
            {"label": mark.label},
            track=mark.track_id,
            source="user",
            key=safeid("m"),
        )
        return self.store.append(
            sid, [draft], mark.segment_id, Retention(**info["request"]["retention"])
        )[0].model_dump()

    def delete(self, sid):
        with self.lock:
            if sid in self.repairs:
                raise ServiceError("BUSY", "补转写结束后可以删除。", 409)
            info = self.store.session(sid)
            if info["status"] not in TERMINAL:
                raise ServiceError("ACTIVE_SESSION", "请先结束分析，再删除会话。", 409)
            aid = info["asset_id"]
            others = [r for r in self.store.list_sessions(limit=0) if r["id"] != sid]
            last_reference = aid and not any(r["asset_id"] == aid for r in others)
            if last_reference:
                # A preview can still be reading a saved source and publishing
                # its replacement. Finish cancelling it before removing either.
                if preview := self.transcodes.get(aid):
                    preview.cancel()
                    preview.thread.join(timeout=5)
                    if preview.thread.is_alive():
                        raise ServiceError("BUSY", "正在停止兼容预览，请稍后重试。", 409)
                if aid in self.web_tasks:
                    self.web_tasks[aid].cancel()
                self.web_recoveries.pop(aid, None)
                asset = self.store.asset(aid)
                try:
                    if asset.get("preview"):
                        self.discard_path(asset["preview"])
                    if asset.get("cache") and asset.get("path"):
                        self.discard_path(asset["path"])
                    if asset.get("archived"):
                        from .storage.archive import discard

                        discard(self.store, asset)
                except OSError as exc:
                    raise ServiceError(
                        "MEDIA_BUSY", "无法清理会话素材，请关闭占用文件的程序后重试。", 409
                    ) from exc
            self.store.delete(sid)
            if last_reference:
                self.store.forget_asset(aid)
            if not others:
                self.store.compact_if_empty()

    def cache_size(self):
        root = self.root / "cache"
        used = 0
        for f in root.glob("**/*"):
            with contextlib.suppress(FileNotFoundError):
                if f.is_file():
                    used += f.stat().st_size
        return used

    def discard_path(self, path):
        root = (self.root / "cache").resolve()
        path = Path(path).resolve()
        if root.parent != self.root.resolve() or root not in path.parents or not path.is_file():
            return
        path.unlink(missing_ok=True)
        if re.fullmatch(r"a_[0-9a-f]{20}", path.parent.name):
            with contextlib.suppress(OSError):
                path.parent.rmdir()

    def remove_cache(self, info, *, replay=False):
        aid = info.get("asset_id")
        if not aid:
            return
        asset = self.store.asset(aid)
        # A finished web analysis is still open in the player. A temporary
        # download stays readable until shutdown, even without saved history.
        if replay and asset.get("origin") == "web":
            return
        if any(
            r["asset_id"] == aid
            and r["id"] != info["id"]
            and (
                r["status"] not in TERMINAL
                or r["request"]["retention"]["media"]
                or (asset.get("origin") == "web" and r["status"] == "completed")
            )
            for r in self.store.list_sessions(limit=0)
        ):
            return
        if asset.get("cache") and asset.get("path"):
            self.discard_path(asset["path"])
            asset.update(status="expired", path=None)
            self.store.put_asset(asset)

    def cleanup(self):
        """Run only at process boundaries, with no active fetch or conversion."""
        deadline = now_ms() - self.settings.cache_ttl_hours * 3600000
        sessions = [
            s for s in self.store.list_sessions(limit=0) if s["request"]["retention"]["signals"]
        ]
        referenced = {s["asset_id"] for s in sessions}
        active = {
            s["asset_id"]
            for s in sessions
            if s["status"] not in TERMINAL or s["request"]["retention"]["media"]
        }
        keep = set()
        for asset in self.store.assets():
            aid = asset["asset_id"]
            changed = False
            preview = asset.get("preview")
            if (
                aid in active
                and preview
                and asset.get("preview_status") == "ready"
                and Path(preview).is_file()
            ):
                keep.add(Path(preview).resolve())
            else:
                if preview:
                    with contextlib.suppress(OSError):
                        self.discard_path(preview)
                for key in list(asset):
                    if key.startswith("preview"):
                        del asset[key]
                        changed = True
            if asset.get("cache") and asset.get("path"):
                if aid in active or (
                    asset.get("origin") != "web"
                    and aid in referenced
                    and asset.get("created_ms", 0) >= deadline
                ):
                    keep.add(Path(asset["path"]).resolve())
                else:
                    with contextlib.suppress(OSError):
                        self.discard_path(asset["path"])
                    asset.update(path=None, status="expired")
                    changed = True
            if aid not in referenced:
                if asset.get("archived"):
                    from .storage.archive import discard

                    discard(self.store, asset)
                self.store.forget_asset(aid)
            elif changed:
                self.store.put_asset(asset)
        # A crash can precede creation of an asset record. Only consider known
        # program-generated basenames. Never remove unrelated files.
        library = self.root / "library"
        if library.is_dir() and library.resolve() == self.root.resolve() / "library":
            for path in library.glob("copy_*.tmp"):
                if re.fullmatch(r"copy_[0-9a-f]{20}\.tmp", path.name) and not path.is_symlink():
                    with contextlib.suppress(OSError):
                        path.unlink(missing_ok=True)
        cache = self.root / "cache"
        if not cache.is_dir() or cache.resolve().parent != self.root.resolve():
            return
        for path in list(cache.glob("*")) + list(cache.glob("a_*/*")):
            if path.is_symlink() or not path.is_file() or path.resolve() in keep:
                continue
            name = path.relative_to(cache).as_posix()
            if re.fullmatch(
                r"(?:(?:capture|preview)_[0-9a-f]{20}\.(?:m4a|mp4)|a_[0-9a-f]{20}/(?:part[01]\.[a-z0-9]{2,5}|tracks\.mkv))",
                name,
            ):
                with contextlib.suppress(OSError):
                    self.discard_path(path)
        for folder in cache.glob("a_*"):
            if re.fullmatch(r"a_[0-9a-f]{20}", folder.name) and not folder.is_symlink():
                with contextlib.suppress(OSError):
                    folder.rmdir()

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            repairs = list(self.repairs.values())
            for task in repairs:
                task.cancelled.set()
            for job in list(self.jobs.values()):
                with job.condition:
                    info = self.store.session(job.id)
                    resumable = (
                        job.req.mode == "batch" and info.get("asset_id") and job.req.retention.signals
                    )
                    job.stop = "suspend" if resumable else "cancel"
                    if job in self.queue:
                        if job.live:
                            job.live.close()
                        if resumable:
                            self.store.update(job.id, status="paused", interrupted=True, ending=False)
                        else:
                            self.remove_cache(info)
                            self.store.update(
                                job.id, status="cancelled", ending=False, ended_ms=now_ms()
                            )
                    job.condition.notify_all()
            self.lock.notify_all()
        for task in repairs:
            task.thread.join()
        if self.worker:
            self.worker.join(timeout=15)
            if self.worker.is_alive():
                return
        if self.pool:
            self.pool.release()
        self.cleanup()
        self.store.close()
