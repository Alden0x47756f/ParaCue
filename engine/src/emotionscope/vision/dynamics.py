"""Deep32 + anchored smile readouts for clip analysis, using one existing Py-Feat pass.

A short CPU history is local to one Visual instance. Only the output scores
leave this module. No appearance vectors, crops or tracker templates are stored.
"""

from __future__ import annotations

import hashlib
import logging
from functools import lru_cache
from pathlib import Path

import numpy as np

from .temporal import AUS, CLASSES, MIN_FRAMES, SCORES, STEPS, WINDOW_MS, TrackWindows, features

MODEL = "deep32-anchored-v1"
SHA256 = "0c29cb8a4b8ba63d46f32882149dbf4d1fc9b16c0cdac6f17dca3c5234f0f72b"
CHECKPOINT = Path(__file__).with_name("deep32_v1.safetensors")
# Match the FP32 sampling clock used to train the physical time readout.
_STEP = float(np.float32(1 / (STEPS - 1)))
_CLOCK = np.array([1 - i * _STEP if i < 12 else (23 - i) * _STEP for i in range(STEPS)], np.float32)
_EDGES = np.array([0, 240, 560, 1000, 2000, 4000], np.float32)
_LIPS = [SCORES.index("happy")] + [
    len(SCORES) + AUS.index("AU" + k) for k in ("12", "06", "07", "14", "20", "25", "26")
]
_LEFT = np.array([44, 19, 34, 48]) + 29


@lru_cache(maxsize=1)
def weights():
    try:
        from safetensors.numpy import load

        raw = CHECKPOINT.read_bytes()
        if hashlib.sha256(raw).hexdigest() != SHA256:
            raise ValueError("Deep32 checksum mismatch")
        w = load(raw)
        # Three taps at offsets -d, 0, d. Contiguous small arrays avoid
        # transposing a convolution for each face and presentation timestamp.
        for i in range(4):
            k = f"anchor.base.body.{i}.time.weight"
            w[k] = w[k].transpose(2, 1, 0).copy()
        return w
    except (ImportError, OSError, ValueError):
        logging.getLogger(__name__).warning("Deep32 unavailable, retaining Conv16", exc_info=True)
        return None


def observation(expression, au, shape, pose, latent):
    row = features(expression, au)
    if row is None or latent is None or not shape or not pose:
        return None
    # Py-Feat's decoder builds the shape dict in MP_BLENDSHAPE_NAMES order.
    angles = [pose[k] for k in ("yaw_deg", "pitch_deg", "roll_deg")]
    extra = np.concatenate((np.asarray([*shape.values(), *angles], np.float32), latent))
    if extra.shape != (1079,):
        return None
    # The frozen training cache stored these 1079 dimensions in FP16.
    x = np.concatenate((row, extra.astype(np.float16)))
    return x if np.isfinite(x).all() else None


def _motion(z, span):
    lag = _CLOCK * np.float32(span)
    mask = (lag >= _EDGES[:-1, None]) & (lag < _EDGES[1:, None])
    mask[-1] = (lag >= 2000) & (lag <= 4000)
    count = mask.sum(1).astype(np.float32)
    w = mask / np.maximum(count[:, None], 1)
    mean, age = w @ z[:, :29], w @ lag
    dt = (age[1:] - age[0]) / 1000
    valid = ((count[1:] > 0) & (count[0] > 0)).astype(np.float32)
    diff = (mean[0] - mean[1:]) * valid[:, None]
    slope = (diff / np.maximum(dt[:, None], 0.15)).clip(-8, 8)
    return np.concatenate((mean[0], diff.ravel(), slope.ravel(), valid, valid * dt / 4))


def _articulation(x, t):
    # The selected "pairs" head uses only the first 60 values of the study's
    # history. All intervals are (now-lag, now]. Never borrow a prior track.
    v = np.column_stack((x[:, _LIPS], (x[:, _LEFT] + x[:, _LEFT + 1]) * 0.5)).astype(np.float64)
    a, b, c, d, e = np.searchsorted(t, t[-1] - np.array([220, 360, 740, 760, 1850]), "right")
    now = v[a:].mean(0)
    past = v[c:b].mean(0) if c < b else now
    prior = v[e:d].mean(0) if e < d else past
    first = np.searchsorted(t, t[-1] - 5000, "right")
    slow = v[first:e].mean(0) if first < e else prior
    speed = np.abs(np.diff(v, axis=0, prepend=v[:1]))[t > t[-1] - 640].mean(0)
    return np.concatenate((now, now - past, now - prior, now - slow, speed)).astype(np.float32)


def _softmax(x):
    y = np.exp(x - x.max())
    return y / y.sum()


def _sigmoid(x):
    return 1 / (1 + np.exp(-np.clip(x, -80, 80)))


def _norm(x, w, name):
    h = x - x.mean(1, keepdims=True)
    return h / np.sqrt((h * h).mean(1, keepdims=True) + 1e-5) * w[name + ".weight"] + w[name + ".bias"]


def predict(x, t, w):
    """The last eligible reading of a single ordered track, including its 5 s history."""
    start = int(t.searchsorted(t[-1] - WINDOW_MS))
    if len(t) - start < MIN_FRAMES or t[-1] - t[start] < 680:
        return None
    q = np.linspace(t[start], t[-1], STEPS)
    right = t.searchsorted(q).clip(start + 1, len(t) - 1)
    left = right - 1
    ratio = ((q - t[left]) / (t[right] - t[left])).astype(np.float32)[:, None]
    z = x[left] + (x[right] - x[left]) * ratio
    motion = _motion(z, t[-1] - t[start])
    z = ((z - w["anchor.base.center"]) / w["anchor.base.scale"]).clip(-6, 6)
    h = z[:, :84] @ w["anchor.base.read.weight"].T + w["anchor.base.read.bias"]
    h += 0.5 * (z[:, 84:] @ w["anchor.base.visual.weight"].T)
    for i, dilation in enumerate((1, 2, 4, 8)):
        key = f"anchor.base.body.{i}."
        y = _norm(h, w, key + "norm")
        before, center, after = w[key + "time.weight"]
        u = y @ center + w[key + "time.bias"]
        u[dilation:] += y[:-dilation] @ before
        u[:-dilation] += y[dilation:] @ after
        h += (u / (1 + np.exp(-u))) @ w[key + "mix.weight"].T + w[key + "mix.bias"]
    h = _norm(h, w, "anchor.base.norm")
    pooled = np.concatenate((h.mean(0), h.max(0), h[-6:].mean(0)))
    six = _softmax(w["anchor.base.head.weight"] @ pooled + w["anchor.base.head.bias"])
    motion = ((motion - w["anchor.center"]) / w["anchor.spread"]).clip(-6, 6)
    ref = w["anchor.readout.weight"] @ np.concatenate((pooled, motion)) + w["anchor.readout.bias"]
    e = ((_articulation(x, t) - w["head.center"]) / w["head.spread"]).clip(-4, 4)
    u = w["head.state.0.weight"] @ e + w["head.state.0.bias"]
    delta = w["head.state.3.weight"] @ (u / (1 + np.exp(-u))) + w["head.state.3.bias"]
    smile = _sigmoid(ref[0])
    adjusted = _sigmoid(ref[0] + 0.25 * delta[0])
    return np.asarray([*six, smile, *_softmax(ref[1:]), adjusted], np.float32)


def vector(data):
    return [
        *(data["scores"][k] for k in CLASSES),
        data["smile"],
        *data["direction"],
        data["adjusted_smile"],
    ]


class Dynamics(TrackWindows):
    def __init__(self):
        super().__init__(weights())

    def update(self, track, ms, row):
        if row is None or self.model is None:
            self.reset(track)
            return None
        window = self._append(track, ms, row)
        while window[0][0] <= ms - 5000:
            window.popleft()
        if len(window) < MIN_FRAMES or ms - window[0][0] < 680:
            return None
        times, values = zip(*window)
        result = predict(np.asarray(values), np.asarray(times), self.model)
        if result is None:
            return None
        scores = [round(float(v), 7) for v in result]
        return {
            "model": MODEL,
            "from_ms": times[0],
            "to_ms": ms,
            "scores": dict(zip(CLASSES, scores[:6], strict=True)),
            "smile": scores[6],
            "direction": scores[7:10],
            "adjusted_smile": scores[10],
        }
