"""Read-only one-second forecasts for the response panel.

The first moment t is an as-of boundary. All covariates are from [t-90 s,t).
Only after [t,t+1 s) is complete do we compare it with the frozen prediction.
"""

from __future__ import annotations

import hashlib
import logging
from bisect import bisect_right
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np

from .response_features import STEP
from .response_model import FEATURES

MODEL = "personal-forecast-v1"
CHECKPOINT = Path(__file__).with_name("forecast_v1.safetensors")
SHA256 = "e627c0d6e11f6bff3946a04517deb9099acdf15f22ede24e630f4687696a9605"
VOICE_CHECKPOINT = Path(__file__).with_name("voice_forecast_v1.safetensors")
VOICE_SHA256 = "d9a90d8da345cf5dd535fd0e297df392f6feef3ec15eeafd4f4cb75496d23c0c"
ENERGY = 4
# Indexing must match the six-way indicators of the training graph. Other
# channels did not pass the cross-corpus checks; do not infer them here.
KEYS = ("corner", "brow", "press")
MEMORY = 180
MIN_OBS = 16
SEEDS = (181, 281, 381)


@lru_cache(maxsize=2)
def weights(voice=False):
    try:
        from safetensors.numpy import load

        content = (VOICE_CHECKPOINT if voice else CHECKPOINT).read_bytes()
        if hashlib.sha256(content).hexdigest() != (VOICE_SHA256 if voice else SHA256):
            raise ValueError("Forecast checksum mismatch")
        return load(content)
    except (ImportError, OSError, ValueError):
        logging.getLogger(__name__).warning(
            "Personal forecast unavailable (voice=%s)", voice, exc_info=True
        )
        return None


def _previous(values, width, index):
    padded = np.pad(values, (width, 0), constant_values=np.nan)
    return np.lib.stride_tricks.sliding_window_view(padded, width)[index]


def _features(hist, recent, n, idx, floor):
    """Export of the selected short + personal feature set. No post-event fields."""
    last = recent[:, 0]

    def relative(v):
        return (v - last) / floor

    # Sort once per reference, with missing cells after all finite values.
    ordered = np.sort(hist, axis=1)
    row = np.arange(len(hist))

    def quantile(q):
        rank = (n - 1) * q
        i = rank.astype(np.int64)
        a = ordered[row, i]
        return a + (rank - i) * (ordered[row, np.minimum(i + 1, n - 1)] - a)

    low, q1, mid, q3, high = (quantile(q) for q in (0.1, 0.25, 0.5, 0.75, 0.9))
    x = np.column_stack(
        (
            np.zeros_like(last) if idx == ENERGY else last / floor,
            relative(recent[:, :2].mean(1)),
            relative(np.nanmean(recent[:, :4], 1)),
            relative(np.nanmean(recent, 1)),
            relative(recent[:, 2]),
            relative(recent[:, 3]),
            np.nanstd(recent, axis=1) / floor,
            np.isfinite(recent).sum(1) / 8,
            np.broadcast_to(np.eye(6)[idx], (len(hist), 6)),
            relative(mid),
            relative(np.nanmean(hist, axis=1)),
            relative(q1),
            relative(q3),
            relative(low),
            relative(high),
            (high - low) / floor,
            np.nanstd(hist, axis=1) / floor,
            n / MEMORY,
            relative(np.nanmean(hist[:, -20:], axis=1)),
            relative(np.nanmean(hist[:, -50:], axis=1)),
            (hist < last[:, None]).sum(1) / n,
            (hist > last[:, None]).sum(1) / n,
        )
    )
    return np.where(np.isfinite(x), x, 0.0).clip(-7, 7).astype(np.float32)


def _predict(x, last, floor, w):
    x = ((x - w["center"]) / w["scale"]).clip(-6, 6)
    outputs = []
    for seed in SEEDS:
        key = f"m{seed}.blocks."
        h = x @ w[key + "0.weight"].T + w[key + "0.bias"]
        h /= 1 + np.exp(-h.clip(-60, 60))
        z = h @ w[key + "1.weight"].T + w[key + "1.bias"]
        median = z[:, 0]
        width = np.logaddexp(np.float32(0), z[:, 1:])
        outputs.append(np.column_stack((median - width[:, 0], median, median + width[:, 1])))
    return last[:, None] + np.mean(outputs, axis=0) * floor


def _channel(t, raw, v, shape, idx, lower, w):
    available = np.isfinite(v) & (raw >= 0)
    if available.sum() < MIN_OBS + 2:
        return []
    breaks = (np.diff(raw) != 0) | ~available[1:] | ~available[:-1]
    chain = np.r_[0, breaks.cumsum()]
    i = np.arange(2, len(t) - 1)
    i = i[(chain[i - 2] == chain[i + 1]) & (t[i] >= lower)]
    if not len(i):
        return []
    hist = _previous(v, MEMORY, i)
    n = np.isfinite(hist).sum(1)
    take = n >= MIN_OBS
    if not take.any():
        return []
    hist, n, i = hist[take], n[take], i[take]
    recent = hist[:, -8:][:, ::-1]
    same = _previous(chain.astype(float), 8, i)[:, ::-1] == chain[i - 1, None]
    recent = np.where(same, recent, np.nan)
    voice = idx == ENERGY
    floor = FEATURES["energy" if voice else KEYS[idx]].floor
    x = _features(hist, recent, n, idx, floor)
    limits = (-160.0, 5.0) if voice else (0.0, 1.0)
    estimates = _predict(x, recent[:, 0], floor, w).clip(*limits)
    # Outcomes only enter here. Check geometry on its own scale; disagreement
    # suppresses a highlight, never the actual reading or the prediction.
    actual = (v[i] + v[i + 1]) * 0.5
    delta = actual - estimates[:, 1]
    shift = (shape[i] + shape[i + 1] - shape[i - 2] - shape[i - 1]) * 0.5
    both = ((v[i] - estimates[:, 1]) * delta > 0) & ((v[i + 1] - estimates[:, 1]) * delta > 0)
    hit = ((actual < estimates[:, 0]) | (actual > estimates[:, 2])) & (np.abs(delta) >= floor)
    hit &= both & (~np.isfinite(shift) | (shift * delta >= 0))
    # Emit the first in each burst. Even a suppressed candidate extends that
    # burst, so 2 s of warmup reproduces a full replay on any page.
    last = -2000
    previous = -1
    for j in np.flatnonzero(hit):
        stamp = t[i[j]]
        current = chain[i[j]]
        if previous == current and stamp - last < 2000:
            hit[j] = False
        last, previous = stamp, current
    # Source ms, available seconds, q10/q50/q90, measurement (% or dBFS), flag.
    values = np.column_stack((estimates, actual))
    values = np.round(values, 5) if voice else np.round(values * 100, 2)
    return [
        [int(t[pos]), int(n[j]) * 0.5, *values[j].tolist(), bool(hit[j])] for j, pos in enumerate(i)
    ]


def solo_comparison(series, cuts, lo, hi):
    """Score only a continuous speaker-owned solo span. A turn may contain gaps."""
    edges = sorted(cuts)
    groups = defaultdict(list)
    warm = lo - 2000
    for s in series:
        if s.lane != "voice" or not s.person or not s.run or s.solo is None:
            continue
        if s.start < warm - MEMORY * STEP or s.end > hi or s.end != s.start + STEP or s.start % STEP:
            continue
        part = bisect_right(edges, s.start)
        if part < len(edges) and edges[part] < s.end:
            continue
        groups[(s.person, part)].append(s)
    for (person, _), items in sorted(groups.items()):
        if len(items) < MIN_OBS + 2:
            continue
        w = weights(voice=True)
        if w is None:
            return
        items.sort(key=lambda s: s.start)
        t = np.arange(items[0].start, items[-1].end, STEP)
        raw = np.full(len(t), -1, int)
        energy = np.full(len(t), np.nan)
        ids = {}
        for s in items:
            j = (s.start - t[0]) // STEP
            if raw[j] != -1:
                raw[j], energy[j] = -2, np.nan
                continue
            a, b, v = s.solo
            raw[j] = ids.setdefault((s.run, a, b), len(ids))
            if -160 <= v <= 5:
                energy[j] = v
        for point in _channel(t, raw, energy, np.full(len(t), np.nan), ENERGY, warm, w):
            stamp = point[0]
            if stamp >= lo:
                j = (stamp - t[0]) // STEP
                yield person, point, energy[j - 2 : j + 2]


def compare(series, cuts, lo, hi, face=None):
    """A sidecar to one response page. Inputs are already revision-resolved samples."""
    w = weights()
    if w is None:
        return {"model": MODEL, "status": "unavailable", "faces": {}}
    edges = sorted(cuts)
    groups = defaultdict(list)
    # Include enough pre-page context for local repeats and their rolling reference.
    warm = lo - 2000
    for s in series:
        if s.lane != "face" or (face and s.person != face) or not s.person or not s.forecastable:
            continue
        if s.start < warm - MEMORY * STEP or s.end > hi or s.end != s.start + STEP or s.start % STEP:
            continue
        part = bisect_right(edges, s.start)
        if part < len(edges) and edges[part] < s.end:
            continue
        groups[(s.person, part)].append(s)
    faces = {}
    for (person, _), items in sorted(groups.items()):
        if len(items) < MIN_OBS + 2:
            continue
        items.sort(key=lambda s: s.start)
        t = np.arange(items[0].start, items[-1].end, STEP)
        raw = np.full(len(t), -1, int)
        data = np.full((len(KEYS), 2, len(t)), np.nan)
        tracks = {}
        last_au = None
        epoch = 0
        for s in items:
            j = (s.start - t[0]) // STEP
            if raw[j] != -1:
                raw[j] = -2
                data[:, :, j] = np.nan
                continue
            if s.au_clock and last_au is not None and s.au_clock[0] - last_au > 260:
                epoch += 1
            last_au = s.au_clock[1] if s.au_clock else None
            raw[j] = tracks.setdefault((epoch, s.run), len(tracks))
            for k, name in enumerate(KEYS):
                for l, field in enumerate((name, "shape_" + name)):
                    value = s.values.get(field)
                    if value is not None and 0 <= value <= 1:
                        data[k, l, j] = value
        for k, name in enumerate(KEYS):
            windows = _channel(t, raw, *data[k], k, warm, w)
            present = [z for z in windows if z[0] >= lo]
            if present:
                faces.setdefault(person, {}).setdefault(name, []).extend(present)
    return {"model": MODEL, "status": "ready" if faces else "insufficient", "faces": faces}
