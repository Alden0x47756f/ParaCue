"""Bounded, in-memory ingress from the native capture host. No device access in Python."""

from __future__ import annotations

import mmap
import secrets
import struct
import threading
import time
from collections import deque
from pathlib import Path
import shutil
from fractions import Fraction

import av
import cv2
import numpy as np

from ..contracts import AssetRef, Control, SessionRequest, ServiceError
from ..core.clock import Sampler
from ..core.jobs import Finish
from ..storage.store import safeid
from .file import Sample

AUDIO_BYTES = 65536
MAX_PIXELS = 4096 * 2160
MAX_US = 2_000_000


class Stream:
    """Two alternating slots per track, each eligible for reuse after the feed ACK."""

    def __init__(self, svc, req):
        self.svc = svc
        self.req = req
        self.lock = threading.Condition()
        rect = getattr(req.source, "rect_px", None)
        pixels = rect.w * rect.h if rect else 1920 * 1080
        if pixels > MAX_PIXELS:
            raise ServiceError("ROI_SIZE", "选区超过 4K，请缩小后再试。", 422)
        self.stride = pixels * 4 if "visual" in req.channels else 0
        self.name = "Local\\EmotionScope." + secrets.token_hex(24)
        self.memory = mmap.mmap(-1, self.stride * 2 + 2 * AUDIO_BYTES, tagname=self.name)
        self.ready = False
        self.closed = False
        self.failed = None
        self.queues = {"audio": deque(), "visual": deque()}
        self.dropped = 0
        self.recording_gaps = []
        self.recorder = None
        self.gaps = 0
        self.seq = {}
        self.preview = None
        self.shown = None
        self.epoch = 0
        self.base = None
        self.until = 0
        self.last = {}
        self.sampler = Sampler(req.sampling.vision_hz)
        self.resampler = None
        self.preview_us = -100000
        self.last_heartbeat = time.monotonic()
        self.limit = svc.settings.cache_limit_mb * 1024**2
        self.rates = {}

    def descriptor(self):
        return dict(name=self.name, stride=self.stride, audio_bytes=AUDIO_BYTES)

    def drain(self):
        with self.lock:
            for queue in self.queues.values():
                queue.clear()
            self.seq.clear()
            self.preview = None
            self.shown = None
            self.preview_us = self.until - 65000
            self.gaps = 0
            self.epoch += 1
            self.base = None
            self.resampler = None
            self.sampler = Sampler(self.req.sampling.vision_hz, self.until)
            self.lock.notify_all()

    def close(self):
        if self.recorder is not None:
            self.recorder.close()
            self.recorder = None
        with self.lock:
            self.closed = True
            self.drain()
            self.preview = None
            self.memory.close()

    def frame(self):
        with self.lock:
            pic = self.preview
            # Keep a reference to the last requested preview, not the newest
            # camera frame, so a click survives the pause/resume boundary.
            if pic is not None:
                self.shown = Sample("visual", self.preview_us, pic)
        if pic is None:
            return b""
        h, w = pic.shape[:2]
        return struct.pack("<II", w, h) + cv2.cvtColor(pic, cv2.COLOR_RGB2RGBA).tobytes()

    def fail(self, error):
        with self.lock:
            self.failed = error
            self.lock.notify_all()

    def receive(self, job, p):
        with self.lock:
            self.last_heartbeat = time.monotonic()
            state = dict(
                active=not (self.closed or job.stop or self.failed),
                ready=self.ready and not job.paused,
                epoch=self.epoch,
            )
            if (
                not state["active"]
                or not state["ready"]
                or not p.get("track")
                or p["epoch"] != self.epoch
            ):
                return state
            track = p["track"]
            seq = int(p["seq"])
            slot = int(p["slot"])
            if track not in self.req.channels or slot not in (0, 1) or seq <= self.seq.get(track, -1):
                raise ServiceError("PIPE_SEQUENCE", "采集缓冲区顺序错误。", 409)
            stamp = int(p["qpc_us"])
            if self.base is None:
                self.base = stamp - self.until
            us = max(0, stamp - self.base)
            if us <= self.last.get(track, -1):
                return state
            lost = max(0, seq - self.seq.get(track, seq - 1) - 1)
            self.seq[track] = seq
            self.last[track] = us
            self.gaps += lost
            self.dropped += lost
            if track == "visual":
                if not self.sampler.due(us):
                    return state
                w, h = int(p["w"]), int(p["h"])
                size = w * h * 4
                if not (w > 0 and h > 0 and size <= self.stride and p["format"] == "bgra8"):
                    raise ServiceError("FRAME_SIZE", "画面尺寸或格式已变更，请重新选区。", 409)
                offset = self.stride * slot
                bgra = np.ndarray((h, w, 4), np.uint8, buffer=self.memory, offset=offset)
                if max(w, h) > 1024 and self.req.mode == "live":
                    scale = 1024 / max(w, h)
                    bgra = cv2.resize(bgra, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                rgb = cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB)
                if us - self.preview_us >= 65000:
                    self.preview = (
                        rgb
                        if max(w, h) <= 1024 or self.req.mode == "live"
                        else cv2.resize(
                            rgb,
                            None,
                            fx=1024 / max(w, h),
                            fy=1024 / max(w, h),
                            interpolation=cv2.INTER_AREA,
                        )
                    )
                    self.preview_us = us
                self.push(Sample("visual", us, rgb))
            else:
                n = int(p["n"])
                if not 0 < n <= AUDIO_BYTES // 8 or p["format"] != "f32le_48k_stereo":
                    raise ServiceError("PCM_SIZE", "采集音频的格式或长度不正确。", 409)
                offset = self.stride * 2 + AUDIO_BYTES * slot
                frame = av.AudioFrame(format="flt", layout="stereo", samples=n)
                frame.sample_rate = 48000
                frame.time_base = Fraction(1, 48000)
                frame.pts = round(us * 0.048)
                frame.planes[0].update(self.memory[offset : offset + n * 8])
                if lost or p.get("gap") or abs(us - getattr(self, "audio_end", us)) > 25000:
                    self.resampler = None
                if not self.resampler:
                    self.resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
                self.audio_end = us + n / 0.048
                for out in self.resampler.resample(frame):
                    ts = round(out.pts * 1_000_000 * out.time_base)
                    self.push(
                        Sample(
                            "audio",
                            max(0, ts),
                            out.to_ndarray().reshape(-1),
                            int(bool(lost or p.get("gap"))),
                        )
                    )
            self.lock.notify_all()
            return state

    def push(self, s):
        q = self.queues[s.kind]
        self.until = max(self.until, s.until * 1000 + 1)
        q.append(s)
        limit = (
            (3 if self.req.mode == "live" else max(3, min(16, 96 * 1024**2 // max(1, s.value.nbytes))))
            if s.kind == "visual"
            else 220
        )
        while len(q) > limit or q[-1].us - q[0].us > MAX_US:
            q.popleft()
            self.dropped += 1
            self.gaps += 1
            if s.kind == "audio":
                q[0].gap = 1

    def samples(self, job):
        with self.lock:
            self.ready = True
            self.last_heartbeat = time.monotonic()
        while True:
            # Finish freezes receive(), then drains acknowledged slots, including
            # the resampler tail. Cancellation and suspension still preempt immediately.
            job.gate(drain=True)
            with self.lock:
                if self.failed and not job.stop:
                    raise self.failed
                if self.closed:
                    return
                if job.stop == "finish":
                    if self.resampler is not None:
                        for out in self.resampler.resample(None):
                            ts = (
                                round(out.pts * 1_000_000 * out.time_base)
                                if out.pts is not None
                                else self.until
                            )
                            self.push(Sample("audio", max(0, ts), out.to_ndarray().reshape(-1)))
                        self.resampler = None
                    if not any(self.queues.values()):
                        return
                elif time.monotonic() - self.last_heartbeat > 5:
                    raise ServiceError("CAPTURE_LOST", "本地采集连接中断。", 409)
                q = min((q for q in self.queues.values() if q), key=lambda q: q[0].us, default=None)
                if not q:
                    self.lock.wait(0.1)
                    continue
                sample = q.popleft()
                lost, self.gaps = self.gaps, 0
            if lost:
                yield Sample("gap", sample.us, None, lost)
            yield sample

    def record(self, job, store):
        try:
            for sample in self.samples(job):
                if not self.record_frame(job, store, sample):
                    break
            return self.finish_recording()
        finally:
            self.close()

    def record_frame(self, job, store, sample):
        # The analysis worker owns this encoder. Keep a single timeline across
        # capture pauses and tracker restarts, without a second capture queue.
        if self.recorder is None:
            self.recorder = self.recording(job, store)
            next(self.recorder)
        return self.recorder.send(sample)

    def finish_recording(self):
        if self.recorder is None:
            raise ServiceError("NO_SAMPLES", "未收到可用的采集样本，请确认来源有画面或声音。", 409)
        try:
            self.recorder.send(None)
        except StopIteration as done:
            return done.value
        finally:
            self.recorder.close()
            self.recorder = None

    def recording(self, job, store):
        if not self.req.retention.allow_spool:
            raise ServiceError("SPOOL_DISABLED", "需要允许暂存。", 403)
        folder = store.root / "cache"
        folder.mkdir(parents=True, exist_ok=True)
        budget = self.limit - self.svc.cache_size()
        if min(budget, shutil.disk_usage(folder).free) < 8 * 1024**2:
            raise ServiceError("CACHE_FULL", "缓存可用空间不足，请清理后重试。", 409)
        path = folder / (safeid("capture") + ".mp4")
        ok = False
        try:
            overflow = yield from self.write_recording(job, store, path, budget)
            if overflow:
                # Let the input loop stop before probing the finalised file.
                yield False
            asset = self.svc.import_file(path, "recording", True)
            ok = True
            store.update(
                job.id,
                asset_id=asset["asset_id"],
                fingerprint=asset["fingerprint"],
                duration_ms=asset["duration_ms"],
                progress_ms=0 if self.req.mode == "batch" else asset["duration_ms"],
                ending=False,
                dropped=self.dropped,
                recording_stopped="cache_full" if overflow else None,
            )
            return asset
        finally:
            if not ok:
                self.svc.discard_path(path)

    def write_recording(self, job, store, path: Path, budget: int):
        video = audio = None
        overflow = False
        commit = 0
        count = 0
        last_pts = -1
        with av.open(str(path), mode="w", format="mp4") as dst:
            if "audio" in self.req.channels:
                audio = dst.add_stream("aac", rate=16000)
                audio.layout = "mono"
                audio.bit_rate = 64000
            if "visual" in self.req.channels:
                video = dst.add_stream("libx264", rate=30)
                video.pix_fmt = "yuv420p"
                video.time_base = Fraction(1, 90000)
                video.codec_context.time_base = video.time_base
                video.options = {"preset": "ultrafast", "crf": "20", "tune": "zerolatency"}
                video.thread_count = 4
            # Wait for the first video frame before starting a multi-track muxer.
            init = []
            waiting = bool(video)
            counter = 0

            def mux(packets):
                nonlocal counter
                for packet in packets:
                    counter += packet.size
                    dst.mux(packet)

            try:
                while (s := (yield True)) is not None:
                    if s.kind == "gap":
                        if self.req.mode == "live":
                            continue
                        self.recording_gaps.append((s.ms, s.gap))
                        if not job.paused and not job.stop:
                            self.svc.control(job.id, Control(action="pause"))
                            store.update(job.id, paused_reason="recording_slow")
                            job.gate(drain=True)
                        continue
                    if waiting and s.kind != "visual":
                        if len(init) > 600:
                            raise ServiceError(
                                "NO_FRAME", "未收到所选画面，请检查设备及系统权限。", 409
                            )
                        init.append(s)
                        continue
                    if waiting:
                        h, w = s.value.shape[:2]
                        video.width, video.height = w + w % 2, h + h % 2
                        waiting = False
                    init.append(s)
                    for current in init:
                        if current.kind == "visual":
                            rgb = current.value
                            h, w = rgb.shape[:2]
                            if h % 2 or w % 2:
                                rgb = cv2.copyMakeBorder(rgb, 0, h % 2, 0, w % 2, cv2.BORDER_REPLICATE)
                            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                            last_pts = frame.pts = max(last_pts + 1, round(current.us * 0.09))
                            frame.time_base = Fraction(1, 90000)
                            mux(video.encode(frame))
                        else:
                            frame = av.AudioFrame.from_ndarray(
                                current.value.reshape(1, -1), format="flt", layout="mono"
                            )
                            frame.sample_rate = 16000
                            frame.pts = round(current.us * 0.016)
                            frame.time_base = Fraction(1, 16000)
                            mux(audio.encode(frame))
                        count += 1
                    init.clear()
                    if time.monotonic() - commit > 0.2:
                        store.update(
                            job.id,
                            **({"progress_ms": self.until // 1000} if self.req.mode == "batch" else {}),
                            dropped=self.dropped,
                            record_bytes=counter,
                        )
                        commit = time.monotonic()
                        if shutil.disk_usage(path.parent).free < 8 * 1024**2:
                            overflow = True
                            break
                    if counter > budget - 4 * 1024**2:
                        overflow = True
                        break
            except Finish:
                pass
            if not count:
                raise ServiceError("NO_SAMPLES", "未收到可用的采集样本，请确认来源有画面或声音。", 409)
            for stream in (video, audio):
                if stream is not None:
                    mux(stream.encode(None))
        return overflow


def command(dispatcher, method, args):
    svc = dispatcher.svc
    if method == "start_capture":
        req = SessionRequest.model_validate(args["request"])
        if isinstance(req.source, AssetRef):
            raise ServiceError("DEVICE_REQUIRED", "请选择一个实时来源。", 422)
        stream = Stream(svc, req)
        try:
            with svc.lock:
                info = svc.create(req, live=stream)
                dispatcher.captures = {info["id"]: stream}
                return dict(session=info, buffer=stream.descriptor())
        except Exception:
            stream.close()
            raise
    sid = args.get("id")
    live = dispatcher.captures.get(sid)
    job = svc.jobs.get(sid)
    if method == "live_frame":
        return live.frame() if live else b""
    if not live or not job or live.closed:
        return {"active": False, "ready": False}
    if method == "feed":
        return live.receive(job, args)
    if method == "capture_error":
        reason = args.get("code")
        message = {
            "CONNECTION": "采集端多次无法连接分析引擎，请检查运行库后重试。",
            "MIC": "麦克风不可用，请检查隐私设置和设备状态。",
            "LOOPBACK": "所选回放设备不可用，请重新选择音源。",
            "PROCESS": "无法独立采集所选应用，未切换到系统声音。请检查该应用是否仍在播放。",
            "CAMERA": "摄像头不可用，请检查系统权限或关闭占用摄像头的程序。",
            "ROI": "屏幕选区失效，请检查分辨率并重新框选。",
            "WINDOW": "目标窗口已关闭、最小化、大小改变或无法捕获，请还原窗口并重新框选。",
            "MAPPING": "无法创建采集缓冲区，请重试或缩小选区。",
        }.get(reason, "设备连接中断，请检查所选来源。")
        live.fail(ServiceError("CAPTURE_" + str(reason), message, 409))
    return True
