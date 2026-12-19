"""One manually chosen face. No templates in the model pool, checkpoints or events."""

from __future__ import annotations

import cv2
import numpy as np

from ..contracts import ServiceError
from .models import iou


class SFace:
    """Shared alignment, with optional ONNX Runtime CUDA feature extraction."""

    def __init__(self, pool):
        self.pool = pool
        self.info = {"backend": "cpu", "version": "2021dec/int8"}
        self.encoder = None
        if getattr(pool, "sface_gpu", False):
            from ..audio.models import OnnxModel

            try:
                self.encoder = OnnxModel(pool.registry, "sface.cuda.onnx", "2021dec/qdq", True)
                self.info = self.encoder.info
                if self.info["backend"] == "cpu":
                    self.encoder = None
            except Exception:
                self.info["reason"] = "cuda_init_failed"
        weights = pool.registry.get("sface.int8.onnx")
        self.model = cv2.FaceRecognizerSF.create(
            "onnx", np.frombuffer(weights.read_bytes(), np.uint8), np.empty(0, np.uint8)
        )

    def embeddings(self, rgb, faces):
        h, w = rgb.shape[:2]
        detected = None
        for face in faces:
            landmarks = face.landmarks5
            if face.mesh is not None and len(face.mesh) > 473:
                # MediaPipe iris centres, nose and both corners of the mouth.
                landmarks = face.mesh[[468, 473, 1, 61, 291], :2]
            elif landmarks is None:
                # Compatibility with box-only adapters. Never run a second
                # detector when the original five-point output is available.
                if detected is None:
                    detected = self.pool.detector().detect(rgb)
                hit = max(detected, key=lambda f: iou(f.box, face.box), default=None)
                if hit is not None and iou(hit.box, face.box) >= 0.65:
                    landmarks = hit.landmarks5
            if landmarks is None or min(face.box[2] * w, face.box[3] * h) < 36:
                yield None
                continue
            pts = landmarks * np.array((w, h), np.float32)
            if not np.isfinite(pts).all() or np.linalg.norm(pts[1] - pts[0]) < 10:
                yield None
                continue
            row = np.array([0, 0, w, h, *pts.flat, 1], np.float32)
            chip = self.model.alignCrop(rgb, row)
            if self.encoder is not None:
                data = np.ascontiguousarray(chip.transpose(2, 0, 1)[None], dtype=np.float32)
                vector = self.encoder.run(None, {"data": data})[0].ravel()
            else:
                vector = self.model.feature(cv2.cvtColor(chip, cv2.COLOR_RGB2BGR)).ravel().copy()
            norm = np.linalg.norm(vector)
            yield vector / norm if np.isfinite(norm) and norm > 1e-6 else None


def _patch(gray, face):
    """Tiny luminance signature to notice a subject swap inside a stationary box."""
    h, w = gray.shape
    x, y, bw, bh = face.box
    crop = gray[int(y * h) : int((y + bh) * h), int(x * w) : int((x + bw) * w)]
    if not crop.size:
        return None
    small = cv2.resize(crop, (20, 20), interpolation=cv2.INTER_AREA).flatten().astype(np.float32)
    small -= small.mean()
    return small / max(float(np.linalg.norm(small)), 1.0)


def _similar(a, b):
    return a is not None and b is not None and float(a @ b) >= 0.88


class Focus:
    """Anchor to the user's selection, never to an automatically found face."""

    def __init__(self, pool, rgb, gray, face, ms):
        self.anchor = self.model = None
        self.patch = _patch(gray, face)
        self.checked = ms
        self.retry_at = 0
        self.rejected = []
        self.reason = None
        try:
            self.model = SFace(pool)
            self.anchor = next(self.model.embeddings(rgb, [face]))
            if self.anchor is None:
                self.reason = "low_quality"
        except (ServiceError, cv2.error, OSError, KeyError, RuntimeError) as exc:
            self.reason = exc.error["code"] if isinstance(exc, ServiceError) else "sface_unavailable"

    def runtime(self):
        info = getattr(self.model, "info", {"backend": "cpu", "version": "2021dec/int8"})
        if self.reason:
            return {**info, "reason": self.reason}
        info.setdefault("reason", None)
        return info

    def match(self, rgb, gray, faces, previous, ms):
        # Fast path only for continuous, visually stable motion. Recheck
        # periodically even if both boxes stay perfectly stationary.
        nearest = max(faces, key=lambda f: iou(f.box, previous)) if previous else None
        if nearest and iou(nearest.box, previous) >= 0.55:
            patch = _patch(gray, nearest)
            if (
                _similar(self.patch, patch)
                and (self.anchor is None or 0 <= ms - self.checked < 800)
                and not any(iou(f.box, nearest.box) > 0.25 for f in faces if f is not nearest)
            ):
                self.patch = patch
                return nearest

        # Never replace a lost subject by the nearest or only visible bystander.
        if self.anchor is None:
            return None
        # Bound repeated work on the same bystanders while the target is
        # absent. A newly arrived face should bypass the cooldown immediately.
        if (
            ms < self.retry_at
            and len(faces) == len(self.rejected)
            and all(
                iou(f.box, box) >= 0.55 and _similar(_patch(gray, f), patch)
                for f, (box, patch) in zip(faces, self.rejected, strict=True)
            )
        ):
            return None
        try:
            scores = [
                float(self.anchor @ v) if v is not None else -1.0
                for v in self.model.embeddings(rgb, faces)
            ]
        except (ServiceError, cv2.error, OSError, KeyError, RuntimeError):
            self.rejected = [(f.box, _patch(gray, f)) for f in faces]
            self.retry_at = ms + 500
            return None
        best = max(scores)
        index = scores.index(best)
        # A positive match must stand apart from the runner-up. These scores
        # are cosine similarities, not probabilities or permanent identities.
        if best < 0.48 or best - max(scores[:index] + scores[index + 1 :], default=-1.0) < 0.09:
            self.rejected = [(f.box, _patch(gray, f)) for f in faces]
            self.retry_at = ms + 160
            return None
        winner = faces[index]
        self.checked = ms
        self.rejected = []
        self.retry_at = 0
        self.patch = _patch(gray, winner)
        return winner
