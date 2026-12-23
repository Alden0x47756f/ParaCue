"""Compare the exported graph with the unmodified Py-Feat wrapper on local videos."""

import argparse
import json
from collections import Counter
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import cv2
import numpy as np
import torch
from convert_pyfeat import DEFAULT, OUTPUTS, ROOT, digest, original, reference, session
from emotionscope.vision import dynamics, temporal
from emotionscope.vision.models import ExpressionModel, Face, YuNet, crop_face, iou
from feat.utils import MP_BLENDSHAPE_NAMES


def sequences(video, detector, starts, frames):
    cap = cv2.VideoCapture(str(video))
    try:
        if not cap.isOpened():
            raise ValueError(f"Cannot read {video}")
        fps = cap.get(cv2.CAP_PROP_FPS)
        for start in starts:
            index = round(start * fps)
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            last = None
            for step in range(frames):
                target = round((start + step / 10) * fps)
                while index <= target:
                    if not cap.grab():
                        return
                    index += 1
                ok, bgr = cap.retrieve()
                if not ok:
                    raise ValueError(f"Cannot decode {video} at {target}")
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                faces = detector.detect(rgb)
                if not faces:
                    last = None
                    continue
                if last is None:
                    face = max(faces, key=lambda f: f.box[2] * f.box[3])
                else:
                    face = max(faces, key=lambda f: iou(f.box, last))
                reset = last is None or iou(face.box, last) < 0.5
                last = face.box
                chip, _ = crop_face(rgb, last)
                yield reset, round(target * 1000 / fps), chip[None]
    finally:
        cap.release()


class Readout:
    def __init__(self, ref):
        self.ref = ref
        self.names = MP_BLENDSHAPE_NAMES
        self.short = temporal.Temporal()
        self.deep = dynamics.Dynamics()

    def step(self, values, ms):
        emotion, au, va, pose, mesh, shapes, latent = values
        output = SimpleNamespace(
            emotion=emotion,
            au=au,
            valence=va[:, 0],
            arousal=va[:, 1],
            pose=pose,
            mesh478=mesh,
            blendshapes=shapes,
            emotion_names=self.ref.emotion_names,
            au_names=self.ref.au_names,
        )
        box = [0, 0, 1, 1]
        expr, units, geometry = ExpressionModel._decode(self, output, 0, Face(box), box)
        row = dynamics.observation(
            expr, units, geometry.shape, geometry.pose, latent[0]
        )
        return self.short.update("f", ms, expr, units), self.deep.update("f", ms, row)


def verify(args):
    ref = reference()
    runtime = session(args.model)
    detector = YuNet({"yunet.onnx": ROOT / "models/yunet.onnx"})
    maximum = dict.fromkeys(OUTPUTS, 0.0)
    errors = Counter()
    timing = []
    top = Counter()
    counts = Counter()
    sources = []
    for video in args.videos:
        before = len(timing)
        for reset, ms, rgb in sequences(video, detector, args.starts, args.frames):
            if reset:
                left, right = Readout(ref), Readout(ref)
            expected = original(ref, rgb)
            start = perf_counter()
            actual = runtime.run(list(OUTPUTS), {"rgb": rgb})
            timing.append((perf_counter() - start) * 1000)
            for name, a, b in zip(OUTPUTS, expected, actual, strict=True):
                if (
                    a.shape != b.shape
                    or not np.isfinite(a).all()
                    or not np.isfinite(b).all()
                ):
                    raise ValueError(f"Invalid {name} at {ms} ms")
                diff = np.abs(a - b)
                maximum[name] = max(maximum[name], float(diff.max()))
                errors[name] += float(diff.mean())
            counts["emotion"] += 1
            top["emotion"] += int(expected[0].argmax() == actual[0].argmax())
            for name, a, b in zip(
                ("Conv16", "Deep32"),
                left.step(expected, ms),
                right.step(actual, ms),
                strict=True,
            ):
                if a is None and b is None:
                    continue
                if a is None or b is None:
                    raise ValueError(f"Different window status for {name} at {ms} ms")
                counts[name] += 1
                va, vb = (
                    list(v["scores"].values())
                    if name == "Conv16"
                    else dynamics.vector(v)
                    for v in (a, b)
                )
                top[name] += int(np.argmax(va[:6]) == np.argmax(vb[:6]))
                maximum[name] = max(
                    maximum.get(name, 0), float(np.max(np.abs(np.subtract(va, vb))))
                )
        size = len(timing) - before
        print(video.name, size, flush=True)
        if not size:
            raise ValueError(f"No valid faces in {video}")
        sources.append({"sha256": digest(video), "faces": size})
    if not counts["Conv16"] or not counts["Deep32"]:
        raise ValueError("No valid temporal windows")
    passed = (
        top == counts
        and max(maximum[k] for k in OUTPUTS) <= 1e-4
        and max(maximum.values()) <= 1e-3
    )
    result = {
        "model_sha256": digest(args.model),
        "videos": sources,
        "start_seconds": args.starts,
        "requested_frames_per_start": args.frames,
        "sample_hz": 10,
        "max_abs": maximum,
        "mean_abs": {k: v / len(timing) for k, v in errors.items()},
        "top1_matches": dict(top),
        "counts": dict(counts),
        "passed": passed,
        "windows_ort_cpu_4threads_ms_p50_p95": np.percentile(timing, [50, 95]).tolist(),
    }
    report = json.dumps(result, indent=2)
    print(report)
    args.model.with_suffix(".parity.json").write_text(report + "\n", encoding="utf8")
    if not passed:
        raise SystemExit("Parity gate failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("videos", type=Path, nargs="+")
    parser.add_argument("--model", type=Path, default=DEFAULT)
    parser.add_argument("--starts", type=float, nargs="+", default=[5, 20, 35, 50])
    parser.add_argument("--frames", type=int, default=40)
    torch.set_num_threads(4)
    verify(parser.parse_args())
