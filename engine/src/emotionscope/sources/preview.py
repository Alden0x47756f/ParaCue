"""User-authorized compatibility proxy. The analysis path always reads the original."""

from __future__ import annotations
import shutil
import subprocess
import threading
from ..contracts import ServiceError
from ..settings import ffmpeg, local_path
from ..storage.store import safeid
from .file import FORMATS


class Preview:
    def __init__(self, svc, asset, track, channels):
        self.svc = svc
        self.item = asset
        self.track = track
        self.channels = channels
        self.cancelled = threading.Event()
        self.process = None
        self.thread = threading.Thread(target=self.run, name="compatibility", daemon=True)
        self.aid = asset["asset_id"]
        self.dest = (
            svc.root / "cache" / (safeid("preview") + (".mp4" if "visual" in channels else ".m4a"))
        )
        self.dest.parent.mkdir(parents=True, exist_ok=True)

    def cancel(self):
        self.cancelled.set()
        if self.process and self.process.poll() is None:
            self.process.terminate()

    def run(self):
        status = "failed"
        problem = None
        try:
            if self.cancelled.is_set():
                return
            args = [
                ffmpeg(),
                "-loglevel",
                "error",
                "-nostdin",
                "-n",
                "-protocol_whitelist",
                "file,pipe",
                "-format_whitelist",
                FORMATS,
                "-copyts",
                "-start_at_zero",
                "-i",
                str(local_path(self.item["path"])),
            ]
            if "visual" in self.channels:
                args += [
                    "-map",
                    "0:V:0",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "20",
                    "-pix_fmt",
                    "yuv420p",
                    "-vf",
                    "scale=w='min(1920,iw)':h=-2:force_divisible_by=2:force_original_aspect_ratio=decrease,setsar=1",
                    "-fps_mode",
                    "vfr",
                    "-threads",
                    "4",
                ]
            if "audio" in self.channels:
                args += [
                    "-map",
                    f"0:a:{self.track}",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-af",
                    "aresample=async=1:first_pts=0",
                ]
            args += ["-sn", "-dn", "-map_metadata", "-1", "-movflags", "+faststart", str(self.dest)]
            self.process = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            while self.process.poll() is None:
                if (
                    self.svc.cache_size() > self.svc.settings.cache_limit_mb * 1024**2
                    or shutil.disk_usage(self.dest.parent).free < 200 * 1024**2
                ):
                    self.process.terminate()
                    problem = "缓存空间不足，请清理后重试。"
                    break
                if self.cancelled.wait(0.25):
                    self.cancel()
                    break
            result = self.process.wait(timeout=10)
            if self.cancelled.is_set():
                status = "cancelled"
            elif result == 0 and self.dest.stat().st_size > 0 and not problem:
                status = "ready"
            else:
                problem = problem or "兼容预览转换失败，仍可按原始帧核对。"
        except Exception:
            if self.process and self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            problem = "无法生成预览，请检查 FFmpeg 和目录权限。"
        finally:
            if status != "ready":
                self.svc.discard_path(self.dest)
            try:
                item = self.svc.store.asset(self.aid)
                item["preview_status"] = status
                item["preview_error"] = (
                    ServiceError("PREVIEW_FAILED", problem).error if problem else None
                )
                if status == "ready":
                    item.update(
                        preview=str(self.dest), preview_track=self.track, preview_channels=self.channels
                    )
                self.svc.store.put_asset(item)
            except ServiceError:
                self.svc.discard_path(self.dest)
            self.svc.transcodes.pop(self.aid, None)


def convert(svc, aid, consent, track=0, channels=None):
    # Serialize registration with session deletion. The worker itself only
    # needs the store lock, so deletion can safely wait for its final write.
    with svc.lock:
        return _convert(svc, aid, consent, track, channels)


def _convert(svc, aid, consent, track, channels):
    if consent is not True:
        raise ServiceError("SPOOL_DISABLED", "生成兼容预览需要允许暂存。", 403)
    item = svc.store.asset(aid)
    svc.verify(item)
    channels = channels or item["channels"]
    if not channels or not set(channels) <= set(item["channels"]) or item["kind"] == "image":
        raise ServiceError("INVALID_SOURCE", "请选择有相应轨道的媒体。", 422)
    if (
        not isinstance(track, int)
        or track < 0
        or ("audio" in channels and track >= len(item["audio_tracks"]))
    ):
        raise ServiceError("TRACK_MISSING", "所选音轨不存在。", 422)
    if aid in svc.transcodes:
        return item
    if item.get("preview"):
        svc.discard_path(item["preview"])
        item.pop("preview")
    job = Preview(svc, item, track, channels)
    svc.transcodes[aid] = job
    item.update(preview_status="working", preview_error=None)
    svc.store.put_asset(item)
    job.thread.start()
    return item
