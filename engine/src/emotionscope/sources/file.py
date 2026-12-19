"""Read-only media input. The demuxer sees a local file object and cannot open nested URLs."""

from __future__ import annotations
import hashlib
import math
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageOps

from ..contracts import ServiceError
from ..core.clock import US, Sampler, pts_us, AudioClock
from ..settings import local_path

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO = {
    ".mp4",
    ".mov",
    ".mkv",
    ".webm",
    ".avi",
    ".m4v",
    ".wmv",
    ".mpg",
    ".mpeg",
    ".ts",
    ".mts",
    ".m2ts",
    ".ogv",
}
AUDIO = {".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".ac3", ".mka"}
PIXEL_LIMIT = 50_000_000
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,wav,mp3,ogg,flac,aac,ac3,aiff,asf,mpeg,mpegts,mpegvideo,opus"


@dataclass(slots=True)
class Sample:
    kind: str
    us: int
    value: np.ndarray
    gap: int = 0

    @property
    def ms(self):
        return max(0, round(self.us / 1000))

    @property
    def until(self):
        return self.ms if self.kind == "visual" else round(self.us / 1000 + len(self.value) / 16)


def fingerprint(path: Path):
    stat = path.stat()
    h = hashlib.sha256()
    h.update(str(stat.st_size).encode())
    with path.open("rb") as f:
        for offset in sorted({0, max(0, stat.st_size // 2 - 262144), max(0, stat.st_size - 524288)}):
            f.seek(offset)
            h.update(f.read(524288))
    return h.hexdigest()


def deny_io(*_):
    raise OSError("External references are disabled")


@contextmanager
def container(path, hw=None):
    with path.open("rb") as stream:
        with av.open(
            stream,
            mode="r",
            hwaccel=hw,
            io_open=deny_io,
            options={
                "format_whitelist": FORMATS,
                "protocol_whitelist": "pipe",
                "enable_drefs": "0",
                "use_absolute_path": "0",
                "max_pixels": str(PIXEL_LIMIT),
            },
        ) as source:
            yield source


def real_video(container):
    return next((s for s in container.streams.video if not int(s.disposition) & 1024), None)


def origin_us(src):
    if src.start_time is not None:
        return src.start_time
    starts = [pts_us(s.start_time, s.time_base) for s in src.streams if s.start_time is not None]
    return min(starts, default=0)


def check_size(w, h):
    if not (w > 0 and h > 0 and w * h <= PIXEL_LIMIT):
        raise ServiceError("INVALID_SIZE", "画面过大或尺寸无效，请缩小输入。", 422)


def inspect_file(value):
    path = local_path(value)
    if not path.is_file():
        raise ServiceError("FILE_MISSING", "找不到原始素材，请重新关联。", 404)
    if path.suffix.lower() not in IMAGES | VIDEO | AUDIO:
        raise ServiceError("MEDIA_TYPE", "请选择常用图片、音频或视频格式。", 422)
    info = dict(
        name=path.name,
        size_bytes=path.stat().st_size,
        fingerprint=fingerprint(path),
        duration_ms=0,
        origin_us=0,
        channels=[],
        audio_tracks=[],
        video=None,
    )
    try:
        if path.suffix.lower() in IMAGES:
            with Image.open(path, formats=["JPEG", "PNG", "WEBP", "BMP", "TIFF"]) as img:
                w, h = img.size
                check_size(w, h)
                if img.getexif().get(274, 1) >= 5:
                    w, h = h, w
                info.update(
                    kind="image",
                    channels=["visual"],
                    video=dict(width=w, height=h, codec=img.format, fps=0, offset_ms=0),
                )
                return info
        with container(path) as src:
            origin = origin_us(src)
            info["origin_us"] = origin
            duration = src.duration or 0
            video = real_video(src)
            info["kind"] = "video" if video else "audio"
            for stream in ([video] if video else []) + list(src.streams.audio):
                start = (
                    pts_us(stream.start_time, stream.time_base) - origin
                    if stream.start_time is not None
                    else 0
                )
                if stream.duration:
                    duration = max(duration, pts_us(stream.duration, stream.time_base) + start)
                base = {
                    "index": stream.index,
                    "offset_ms": round(start / 1000),
                    "codec": stream.codec_context.name,
                }
                if stream.type == "video":
                    check_size(stream.width, stream.height)
                    info["video"] = dict(
                        **base,
                        width=stream.width,
                        height=stream.height,
                        fps=float(stream.average_rate or 0),
                    )
                    info["channels"].append("visual")
                else:
                    info["audio_tracks"].append(
                        dict(
                            **base,
                            language=stream.metadata.get("language", "und"),
                            sample_rate=stream.rate,
                            channels=stream.codec_context.channels,
                        )
                    )
            if info["audio_tracks"]:
                info["channels"].append("audio")
            if not info["channels"]:
                raise ServiceError("TRACK_MISSING", "素材中没有可以分析的轨道。", 422)
            info["duration_ms"] = max(1, math.ceil(duration / 1000))
            return info
    except (av.FFmpegError, ValueError, OSError, Image.DecompressionBombError) as exc:
        raise ServiceError(
            "DECODE_FAILED", "无法读取媒体，文件可能不完整或编码不受支持。", 422
        ) from exc


def picture(path, max_edge=None):
    with Image.open(path) as im:
        check_size(*im.size)
        im = ImageOps.exif_transpose(im)
        if max_edge:
            im.thumbnail((max_edge, max_edge))
        return np.ascontiguousarray(im.convert("RGB"))


def rgb(frame, max_edge=0):
    check_size(frame.width, frame.height)
    angle = round(getattr(frame, "rotation", 0) / 90)
    if max_edge and max(frame.width, frame.height) > max_edge:
        factor = max_edge / max(frame.width, frame.height)
        frame = frame.reformat(
            width=max(2, round(frame.width * factor)),
            height=max(2, round(frame.height * factor)),
            format="rgb24",
        )
    arr = frame.to_ndarray(format="rgb24")
    return np.ascontiguousarray(np.rot90(arr, angle)) if angle else arr


def seek(src, origin, start_us):
    if start_us <= 0:
        return
    try:
        src.seek(max(0, origin + start_us), any_frame=False, backward=True)
    except av.FFmpegError:
        src.seek(0, backward=True)


def nvdec_candidate(info, channels):
    v = info.get("video") or {}
    return (
        "visual" in channels
        and info.get("kind") == "video"
        and v.get("codec") in {"h264", "hevc", "av1", "libdav1d", "vp9", "mpeg2video", "vp8"}
        and v.get("width", 0) > 0
        and v.get("height", 0) > 0
    )


def decode(
    path,
    info,
    channels,
    hz=30,
    track=0,
    start=0,
    end=None,
    max_edge=1152,
    grid_origin=None,
    *,
    accelerate=False,
    decoder=None,
    gate=None,
):
    """Try NVDEC for supported video streams when requested. Rewind both streams on a hardware failure.
    Verify the last delivered timestamp of each stream before resuming its output.
    """
    args = (path, info, channels, hz, track, start, end, max_edge, grid_origin)
    delivered = {"visual": 0, "audio": 0}
    last = {}
    if decoder is not None:
        decoder.update(backend="cpu", version="FFmpeg")
    if accelerate and nvdec_candidate(info, channels):
        try:
            from av.codec.hwaccel import HWAccel

            # Let FFmpeg own the decoder context. Requiring the primary CUDA
            # context can conflict with an already running Torch or ORT model.
            hw = HWAccel("cuda", allow_software_fallback=False)
            for sample in _decode(*args, hw=hw):
                if decoder is not None and sample.kind == "visual":
                    decoder.update(backend="cuda", version="NVDEC")
                delivered[sample.kind] += 1
                last[sample.kind] = (sample.us, sample.until)
                yield sample
            if not delivered["visual"] and not start and end is None:
                raise ValueError("No video from the hardware decoder")
            return
        except (av.FFmpegError, ValueError, OSError, RuntimeError, MemoryError, ImportError, TypeError):
            if decoder is not None:
                decoder.update(backend="cpu", version="FFmpeg", reason="nvdec_failed")
    # Replay on the same PTS grid, including the exact audio resampler state. No
    # already-published audio blocks or video frames are sent to the models twice.
    for sample in _decode(*args):
        k = sample.kind
        if delivered[k]:
            if gate:
                gate()
            delivered[k] -= 1
            if not delivered[k] and last[k] != (sample.us, sample.until):
                raise ServiceError(
                    "DECODE_DISCONTINUITY", "解码器切换后时间戳不一致，请使用 CPU 重新分析。", 409
                )
            continue
        yield sample
    if any(delivered.values()):
        raise ServiceError("DECODE_DISCONTINUITY", "软件解码无法恢复原有时间轴，请检查素材。", 409)


def _decode(path, info, channels, hz, track, start, end, max_edge, grid_origin, hw=None):
    """Yield selected RGB frames and mono f32 at 16 kHz. Use a single origin for all streams."""
    path = Path(path)
    if info["kind"] == "image":
        if "visual" in channels and not start:
            yield Sample("visual", 0, picture(path, max_edge))
        return
    if not set(channels) <= set(info["channels"]) or (
        "audio" in channels and not 0 <= track < len(info["audio_tracks"])
    ):
        raise ServiceError("TRACK_MISSING", "所选轨道不存在。", 422)
    begin = start * 1000
    stop = end * 1000 if end is not None else 2**62
    sampler = Sampler(hz, (start if grid_origin is None else grid_origin) * 1000)
    clock = AudioClock()
    # FFmpeg prefers libdav1d for AV1. It is software-only and masks the
    # native AV1 decoder's NVDEC support when HWAccel is passed to av.open.
    native_av1 = hw is not None and (info.get("video") or {}).get("codec") in ("libdav1d", "av1")
    av1 = None
    with container(path, hw=None if native_av1 else hw) as src:
        streams = []
        if "visual" in channels:
            visual = real_video(src)
            if hw is None:
                visual.thread_count = 3
            elif native_av1:
                base = visual.codec_context
                av1 = av.CodecContext.create("av1", "r", hwaccel=hw)
                av1.width, av1.height = base.width, base.height
                av1.extradata, av1.pix_fmt = base.extradata, base.pix_fmt
                if not av1.is_hwaccel:
                    raise ValueError("AV1 NVDEC not active")
            elif not visual.codec_context.is_hwaccel:
                raise ValueError("NVDEC not active")
            streams.append(visual)
        if "audio" in channels:
            streams.append(src.streams.audio[track])
        origin = origin_us(src)
        seek(src, origin, max(0, begin - 250000))
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        finished = set()

        def pcm(frame):
            for chunk in resampler.resample(frame):
                if chunk.pts is None:
                    continue
                us, gap = clock.add(pts_us(chunk.pts, chunk.time_base) - origin, chunk.samples)
                left = max(0, math.ceil((begin - us) * 16000 / US))
                right = min(chunk.samples, math.ceil((stop - us) * 16000 / US))
                if right > left:
                    samples = chunk.to_ndarray().reshape(-1)[left:right]
                    yield Sample(
                        "audio", us + round(left * US / 16000), np.ascontiguousarray(samples), gap
                    )

        def frames():
            if av1 is None:
                yield from src.decode(*streams)
                return
            for packet in src.demux(*streams):
                if packet.stream.index == visual.index:
                    yield from av1.decode(packet)
                else:
                    yield from packet.decode()

        for frame in frames():
            if frame.pts is None:
                raise ServiceError("MISSING_PTS", "源文件缺少显示时间戳，无法精确定位。", 422)
            us = pts_us(frame.pts, frame.time_base) - origin
            kind = "visual" if isinstance(frame, av.VideoFrame) else "audio"
            if us >= stop:
                finished.add(kind)
                if len(finished) == len(streams):
                    break
                continue
            if kind == "audio":
                yield from pcm(frame)
            elif us >= begin and sampler.due(us):
                yield Sample("visual", us, rgb(frame, max_edge))
        if "audio" in channels:
            yield from pcm(None)


def resume_decode(path, info, channels, hz, track, begin, end, anchor_us, *, accelerate, decoder, gate):
    """Recreate the original time grids after an interrupted background run.

    Starting a resampler at a new keyframe changes its phase. On audio with
    discontinuities that can also move the 512-sample analysis grid. Demux audio
    from the original range; only video seeks to the last saved visual warmup
    anchor. Merge in source time and release both inputs on cancellation.
    """
    import heapq
    from contextlib import ExitStack

    with ExitStack() as stack:
        inputs = []

        def keep(stream):
            stack.callback(stream.close)
            return stream

        if "visual" in channels:
            frames = keep(
                decode(
                    path,
                    info,
                    ["visual"],
                    hz,
                    track,
                    start=max(begin, anchor_us // 1000),
                    end=end,
                    max_edge=1440,
                    grid_origin=begin,
                    accelerate=accelerate,
                    decoder=decoder,
                    gate=gate,
                )
            )
            inputs.append((f for f in frames if f.us >= anchor_us))
        if "audio" in channels:
            inputs.append(keep(decode(path, info, ["audio"], hz, track, start=begin, end=end)))
        yield from heapq.merge(*inputs, key=lambda s: s.us)


def locate(path, info, at_ms, direction=0, max_edge=1920):
    """Resolve the displayed, previous or next frame. PTS is returned alongside the image."""
    if not info["video"]:
        raise ServiceError("TRACK_MISSING", "素材没有画面。", 422)
    if info["kind"] == "image":
        return Sample("visual", 0, picture(path, max_edge))
    at_ms = min(max(0, at_ms), info["duration_ms"])
    with container(Path(path)) as src:
        origin = origin_us(src)
        stream = real_video(src)
        seek(src, origin, max(0, at_ms * 1000 - (1000000 if direction < 0 else 100000)))
        prev = None
        for frame in src.decode(stream):
            if frame.pts is None:
                continue
            t = max(0, pts_us(frame.pts, frame.time_base) - origin)
            if (direction < 0 and round(t / 1000) >= at_ms) or round(t / 1000) > at_ms:
                if direction > 0 or prev is None:
                    prev = t, frame
                break
            prev = t, frame
        if prev:
            return Sample("visual", prev[0], rgb(prev[1], max_edge))
    raise ServiceError("FRAME_MISSING", "找不到这个时间点的原始帧。", 422)
