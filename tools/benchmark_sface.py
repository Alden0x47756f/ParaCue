"""Compare the original SFace graph with the explicit Q/DQ graph on real video.

Run with the project's engine environment. The output has no images, speech,
face templates or source paths. The --video argument is an existing local file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import time
from pathlib import Path


def bench(video: Path):
    from emotionscope.settings import ModelRegistry, runtime_env

    runtime_env()
    from emotionscope.audio.models import _session, preload_runtime

    preload_runtime()
    import numpy as np
    import onnxruntime as ort
    import torch

    from emotionscope.sources.file import decode, inspect_file
    from emotionscope.vision.focus import SFace
    from emotionscope.vision.models import Pool

    if not torch.cuda.is_available():
        raise RuntimeError("This comparison requires CUDA")
    pool = Pool(ModelRegistry())
    sface = SFace(pool)
    detector = pool.detector()
    frames = []
    info = inspect_file(video)
    for sample in decode(video, info, ["visual"], hz=5, end=10000):
        faces = [face for face in detector.detect(sample.value) if face.landmarks5 is not None]
        faces.sort(key=lambda f: -f.box[2] * f.box[3])
        h, w = sample.value.shape[:2]
        for face in faces[:4]:
            pts = face.landmarks5 * np.array((w, h), np.float32)
            if min(face.box[2] * w, face.box[3] * h) < 36 or np.linalg.norm(pts[1] - pts[0]) < 10:
                continue
            chip = sface.model.alignCrop(sample.value, np.array([0, 0, w, h, *pts.flat, 1], np.float32))
            frames.append(np.ascontiguousarray(chip.transpose(2, 0, 1)[None], dtype=np.float32))
    if not frames:
        raise RuntimeError("No usable faces")
    sessions = {
        name: _session(pool.registry, name, "cuda") for name in ("sface.int8.onnx", "sface.cuda.onnx")
    }

    def forward(session, frame):
        return session.run(None, {"data": frame})[0].ravel()

    def run(model):
        elapsed, rows = [], []
        for frame in frames:
            t = time.perf_counter_ns()
            rows.append(forward(sessions[model], frame))
            elapsed.append((time.perf_counter_ns() - t) / 1e6)
        matrix = np.asarray(rows)
        return np.asarray(elapsed), matrix / np.linalg.norm(matrix, axis=1, keepdims=True)

    for session in sessions.values():
        for _ in range(5):
            forward(session, frames[0])
    times = {k: [] for k in sessions}
    cosines = []
    for index in range(4):
        results = []
        for model in list(sessions) if index % 2 == 0 else list(reversed(sessions)):
            ms, vectors = run(model)
            times[model].append(ms)
            results.append(vectors)
        cosines.extend(np.sum(results[0] * results[1], axis=1).tolist())
    with video.open("rb") as reader:
        digest = hashlib.file_digest(reader, "sha256").hexdigest()
    return {
        "video_sha256": digest,
        "clip_ms": 10000,
        "hz": 5,
        "chips": len(frames),
        "warmup_per_session": 5,
        "rounds": "AB BA AB BA",
        "gpu": torch.cuda.get_device_name(),
        "ort": ort.__version__,
        "request": "one chip per call, RGB float32, synchronous host input/output",
        "session_run_ms": {
            k: {
                "round_medians": [round(statistics.median(x), 4) for x in v],
                "p50": round(float(np.median(v)), 4),
                "p95": round(float(np.percentile(v, 95)), 4),
            }
            for k, v in times.items()
        },
        "same_chip_cosine": {
            "min": round(min(cosines), 6),
            "median": round(statistics.median(cosines), 6),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(bench(args.video.resolve(strict=True)), ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result + "\n", encoding="utf8")
    print(result)
