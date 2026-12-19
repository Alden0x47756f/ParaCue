"""CPU inference for the frozen 15-sample, causal hand-to-face fusion network."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import numpy as np

MODEL = "posture-v1"
SHA256 = "b144fb5d0a73e6433ff62d7e9250b5111b716a276192f0f572af6091937954e6"
HISTORY = 15
DIMS = (55, 53, 64, 16)
MESH = [1, 10, 152, 234, 454, 61, 291, 13, 14, 33, 263, 172, 397, 50, 280]
UPPER = [0, *range(11, 23)]


@lru_cache(maxsize=1)
def weights():
    from safetensors.numpy import load

    raw = Path(__file__).with_name("posture_v1.safetensors").read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Invalid posture-v1 checkpoint")
    w = load(raw)
    # Prepack each dilated conv into a single time-major matrix for a short CPU window.
    for i in range(3):
        key = f"layers.{i}.conv.weight"
        kernel = w[key]
        w[key] = np.ascontiguousarray(kernel.transpose(2, 1, 0).reshape(-1, kernel.shape[0]))
    return w


def features(face, mouth, pose, hand, width, height):
    """Same order and coordinate system as the training set. Missing groups stay zero."""
    x, y, bw, bh = face.box
    scale = [bw, bh]
    z = np.zeros(sum(DIMS), dtype=np.float32)
    lips = (np.asarray(mouth) - [x, y]) / scale if mouth is not None else (0.5, 0.74)
    mesh = face.mesh if face.mesh is not None and len(face.mesh) > max(MESH) else None
    z[:7] = [
        1,
        bw * width / max(bh * height, 1),
        face.score or 0,
        *lips,
        mesh is not None,
        bool(face.pose),
    ]
    if face.pose:
        z[7:10] = np.asarray([face.pose[k] for k in ("yaw_deg", "pitch_deg", "roll_deg")]) / 60
    if mesh is not None:
        points = mesh[MESH]
        rel = z[10:55].reshape(-1, 3)
        rel[:, :2] = (points[:, :2] - [x, y]) / scale
        rel[:, 2] = points[:, 2] / bw
    if pose is not None:
        z[55] = 1
        joints = z[56:108].reshape(-1, 4)
        for i, j in enumerate(UPPER):
            p = pose[j]
            joints[i] = ((p.x - x) / bw, (p.y - y) / bh, p.visibility or 0, p.presence or 0)
    if hand is not None:
        z[108] = 1
        z[109:172] = hand.ravel()
        if mesh is not None:
            delta = hand[1:, None, :2] - rel[None, :, :2]
            dist2 = (delta[..., 0] * z[1]) ** 2 + delta[..., 1] ** 2
            z[172] = 1
            z[173:] = np.sqrt(dist2.min(0))
    if not np.isfinite(z).all():
        raise ValueError("Invalid posture geometry")
    return np.clip(z, -3.0, 3.0)


def _silu(x):
    return x / (1 + np.exp(-x))


def _normalize(x, w, key):
    centered = x - x.mean(axis=-1, keepdims=True)
    return (
        centered / np.sqrt((centered**2).mean(axis=-1, keepdims=True) + 1e-5) * w[key + ".weight"]
        + w[key + ".bias"]
    )


def predict(history, w):
    """Latest contact score. The four auxiliary training outputs do not choose the site."""
    x = np.stack(history)
    parts = []
    start = 0
    for i, n in enumerate(DIMS):
        k = f"enc.{i}.0"
        parts.append(_silu(x[:, start : start + n] @ w[k + ".weight"].T + w[k + ".bias"]))
        start += n
    x = np.concatenate(parts, axis=1)
    for i, dilation in enumerate((1, 2, 4)):
        k = f"layers.{i}"
        y = _normalize(x, w, k + ".norm")
        padded = np.zeros((len(x) + 2 * dilation, y.shape[1]), dtype=np.float32)
        padded[2 * dilation :] = y
        windows = np.concatenate([padded[j : j + len(x)] for j in (0, dilation, 2 * dilation)], axis=1)
        y = windows @ w[k + ".conv.weight"] + w[k + ".conv.bias"]
        x += _silu(y) @ w[k + ".out.2.weight"].T + w[k + ".out.2.bias"]
    last = _normalize(x[-1], w, "head.0")
    logit = last @ w["head.1.weight"][0] + w["head.1.bias"][0]
    return float(1.0 / (1.0 + np.exp(-logit)))
