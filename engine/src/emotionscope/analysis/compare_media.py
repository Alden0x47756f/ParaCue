"""Isolated local reference run. Decode only the requested cut and use its own 10 Hz grid."""

from __future__ import annotations

import json
import os
import sys
from itertools import batched, pairwise
from pathlib import Path

if __name__ == "__main__":
    engine = Path(__file__).resolve().parents[3]
    sys.path[:0] = [str(engine / "src"), str(engine / "vendor")]
    os.environ.setdefault("EMOTIONSCOPE_ROOT", str(engine.parent))
    from emotionscope.local_only import install
    from emotionscope.settings import runtime_env

    runtime_env()
    install()
    os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")

import numpy as np

from emotionscope.analysis import valence
from emotionscope.vision import dynamics
from emotionscope.vision.temporal import GAP_MS, MIN_FRAMES, SCORES, Temporal, preferred


def section_video(path, begin, end):
    from emotionscope.sources.file import container, origin_us, real_video

    with container(path) as f:
        stream = real_video(f)
        if stream is None:
            return
        stream.thread_count = 2
        origin = origin_us(f) / 1_000_000
        if begin > 0:
            f.seek(int((origin + begin / 1000) * 1000000), backward=True)
        due = 0
        for frame in f.decode(stream):
            if frame.pts is None:
                continue
            ms = round((frame.time - origin) * 1000) - begin
            if ms >= end - begin:
                break
            if ms < due:
                continue
            due = (ms // 100 + 1) * 100
            scale = min(1, 720 / max(frame.width, frame.height))
            yield (
                ms,
                frame.to_ndarray(
                    format="rgb24",
                    width=round(frame.width * scale),
                    height=round(frame.height * scale),
                ),
            )


def section_audio(path, begin, end, track=0):
    import av

    from emotionscope.sources.file import container, origin_us

    with container(path) as c:
        if not 0 <= track < len(c.streams.audio):
            raise ValueError("音轨编号超出范围")
        origin = origin_us(c) / 1_000_000
        if begin > 0:
            c.seek(int((origin + max(0, begin - 250) / 1000) * 1000000), backward=True)
        cvt = av.AudioResampler(format="fltp", layout="mono", rate=16000)
        cursor = None
        output = np.zeros((end - begin) * 16, np.float32)
        lo, hi = len(output), 0

        def push(b):
            nonlocal lo, hi, cursor
            start = (
                (round((b.time - origin) * 16000) - begin * 16) if b.time is not None else (cursor or 0)
            )
            cursor = start + b.samples
            left = max(start, 0)
            right = min(cursor, len(output))
            if right > left:
                output[left:right] = b.to_ndarray().reshape(-1)[left - start : right - start]
                lo = min(lo, left)
                hi = max(hi, right)

        for frame in c.decode(audio=track):
            for b in cvt.resample(frame):
                push(b)
            if cursor is not None and cursor >= len(output):
                break
        for b in cvt.resample(None):
            push(b)
        return output[lo:hi], round(lo / 16) if hi > lo else 0


def picture(registry, images):
    from emotionscope.vision.cuda_yunet import CudaYuNet
    from emotionscope.vision.models import ExpressionModel, iou

    detector = CudaYuNet(registry)
    model = ExpressionModel(registry, "auto")
    if model.device != "cuda" or dynamics.weights() is None:
        raise RuntimeError("visual model unavailable")
    # Reproduce the original clip protocol. This independently selected face
    # is never used to name a person or to attach a session's body events.
    tracks = [[]]
    previous = None
    total = ambiguous = 0
    for batch in batched(images, 64):
        total += len(batch)
        pairs, output = [], []
        boxes = detector.detect_many([im for _, im in batch])
        for (t, image), faces in zip(batch, boxes, strict=True):
            if not faces:
                continue
            ranked = sorted(faces, key=lambda f: f.box[2] * f.box[3], reverse=True)
            face = ranked[0]
            if (
                len(ranked) > 1
                and ranked[1].box[2] * ranked[1].box[3] > 0.4 * face.box[2] * face.box[3]
            ):
                ambiguous += 1
                continue
            if previous and (t - previous[0] > GAP_MS or iou(previous[1], face.box) < 0.20):
                tracks.append([])
            previous = t, face.box
            pairs.append((image, face))
            output.append((t, tracks[-1]))
        if pairs:
            for (at, track), (expr, au, _, x) in zip(output, model.infer_context(pairs), strict=True):
                if x is None:
                    raise ValueError("unavailable features")
                track.append((at, expr, au, x))
    longest = max(tracks, key=len)
    if ambiguous > total * 0.1:
        return {"visual": "multiple"}
    if len(longest) < MIN_FRAMES:
        return {"visual": "short"}
    if len(longest) < total * 0.6:
        return {"visual": "fragmented"}
    conv, deep = Temporal(), dynamics.Dynamics()
    scores, extra, values = [], [], []
    for at, expr, au, x in longest:
        expr["temporal"] = conv.update("f", at, expr, au)
        scores.append([preferred(expr)["scores"].get(k, 0) for k in SCORES])
        values.append(x)
        state = deep.update("f", at, x)
        if state:
            extra.append(dynamics.vector(state))
    smile = any(left[6] >= 0.7 and right[6] >= 0.7 for left, right in pairwise(extra))
    return {
        "v": valence.visual_features(values, scores),
        "extra": valence.stats(extra) if extra else np.zeros(44),
        "smile": smile,
    }


def sound(registry, pcm, offset):
    from types import SimpleNamespace

    from emotionscope.audio.pipeline import Audio
    from emotionscope.contracts import SessionRequest

    if len(pcm) < 1024:
        return {}
    req = SessionRequest(
        source={"kind": "asset", "asset_id": "cut"},
        backend="mixed",
        speech_backend="cuda",
        mode="batch",
        channels=["audio"],
        modules=["speech.text", "audio.vad", "audio.prosody", "audio.expression"],
    )
    pool = SimpleNamespace(registry=registry, vad=None, speech=None)
    engine = Audio(pool, req, round(len(pcm) / 16))
    if engine.warnings or engine.runtime["sensevoice"]["backend"] != "cuda":
        raise RuntimeError("audio model unavailable")
    rows = (
        engine.step(SimpleNamespace(ms=offset, us=offset * 1000, gap=False, value=pcm))
        + engine.finish()
    )
    vad = {e.start: e.data for e in rows if e.topic == "audio.vad"}
    blocks = [
        (vad[e.start]["speech"], vad[e.start]["p_speech"], e.data["rms_dbfs"], e.data["f0_hz"])
        for e in rows
        if e.topic == "audio.prosody"
    ]
    spans = [
        (e.start, e.end, e.data) for e in rows if e.topic == "audio.expression" and e.status == "ok"
    ]
    text = " ".join(e.data["text"] for e in rows if e.topic == "speech.text" and e.data.get("final"))
    return {"a": valence.acoustic_features(blocks, spans), "text": text}


def execute(spec):
    import torch

    from emotionscope.settings import ModelRegistry, local_path
    from emotionscope.sources.file import fingerprint

    if not torch.cuda.is_available():
        return {"error": "cuda"}
    path = local_path(spec["path"])
    if fingerprint(path) != spec["fingerprint"]:
        return {"error": "changed"}
    registry = ModelRegistry()
    lo, hi = spec["from_ms"], spec["to_ms"]
    torch.set_num_threads(1)
    with torch.inference_mode():
        v = picture(registry, section_video(path, lo, hi))
    at = sound(registry, *section_audio(path, lo, hi, spec["track"]))
    if fingerprint(path) != spec["fingerprint"]:
        return {"error": "changed"}
    r = valence.score(**v, **at)
    if not r["branches"]:
        return {"route": "empty"}
    return {
        "rule": "acoustic",
        "available": [k in r["branches"] for k in ("V", "A", "T")],
        "branches": {k: {"scores": y} for k, y in r["branches"].items()},
        "baseline": {"scores": r["baseline"]},
        "dynamic": {"scores": r["adjusted"]},
        "visual": r["visual"],
        "smile": r["smile"],
        "negative_cue": r["cue"],
        "tone_known": r["tone_known"],
        "voice_text_share": r["voice_share"],
    }


if __name__ == "__main__":
    try:
        result = execute(json.load(sys.stdin))
    except (FileNotFoundError, ImportError):
        result = {"error": "missing"}
    except Exception as exc:  # noqa: BLE001 - subprocess boundary, never return paths or tracebacks
        result = {"error": "memory" if "out of memory" in str(exc).lower() else "failed"}
    print("ES_COMPARE " + json.dumps(result, allow_nan=False, ensure_ascii=True), flush=True)
