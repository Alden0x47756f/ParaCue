"""Causal Conv16 readout. The seven Py-Feat scores always stay on the original event."""

from __future__ import annotations

import hashlib
import logging
from collections import deque
from functools import lru_cache
from itertools import groupby
from pathlib import Path

import numpy as np

from ..contracts import Query

CLASSES = ("angry", "disgust", "fear", "happy", "neutral", "sad")
SCORES = (*CLASSES, "surprise")
AUS = tuple(
    f"AU{i:02d}" for i in (1, 2, 4, 5, 6, 7, 9, 10, 11, 12, 14, 15, 17, 20, 23, 24, 25, 26, 28, 43)
)
STEPS, MIN_FRAMES, WINDOW_MS, GAP_MS = 24, 8, 4000, 260
# Only an explicitly observed, temporary loss can extend the normal sample gap.
# Measure from the last valid observation, never from the most recent heartbeat.
RECOVERY_MS = 500
TRANSIENT = frozenset({"face_lost", "low_quality", "unmatched_face"})
MODEL = "conv16-v1"
# Frozen seed 42, epoch 8. The digest pins the input order and normalization too.
SHA256 = "2f362d3ff756d13478f661fbe5d51956991803f0264c9cfd1449ea191cad1596"


def preferred(data):
    return data.get("temporal") or data


def load_weights(path):
    from safetensors.numpy import load

    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Incorrect Conv16 checkpoint")
    return load(raw)


@lru_cache(maxsize=1)
def weights():
    # No GPU context or PyTorch import is needed to open a previous analysis.
    try:
        return load_weights(Path(__file__).with_name("conv16.safetensors"))
    except (ImportError, OSError, ValueError):
        logging.getLogger(__name__).warning("Conv16 unavailable, using Py-Feat", exc_info=True)
        return None


def _silu(x):
    return x / (1 + np.exp(-x))


def predict(x, w):
    """Same padding, depthwise convolution and pooling as the trained PyTorch head."""
    x = np.clip((x - w["center"]) / w["scale"], -6, 6)
    h = _silu(x @ w["core.0.weight"][:, :, 0].T + w["core.0.bias"])
    padded = np.pad(h, ((2, 2), (0, 0)))
    spans = np.lib.stride_tricks.sliding_window_view(padded, 5, axis=0)
    h = np.einsum("tck,ck->tc", spans, w["core.2.weight"][:, 0]) + w["core.2.bias"]
    h = _silu(h @ w["core.3.weight"][:, :, 0].T + w["core.3.bias"])
    pooled = np.concatenate((h.mean(0), h.max(0)))
    logits = w["head.weight"] @ pooled + w["head.bias"]
    probs = np.exp(logits - logits.max())
    return probs / probs.sum()


def features(expression, au):
    if not expression or not au or au.get("scale") != "probability":
        return None
    try:
        row = np.asarray(
            [
                *(expression["scores"][name] for name in SCORES),
                *(au["values"][name] for name in AUS),
                expression["valence"],
                expression["arousal"],
            ],
            dtype=np.float32,
        )
    except (KeyError, TypeError, ValueError):
        return None
    return row if np.isfinite(row).all() else None


class TrackWindows:
    """Shared per-track interruption policy for the two causal face readouts."""

    def __init__(self, model):
        self.model = model
        self.tracks = {}
        self.interrupted = set()

    def reset(self, track=None):
        if track is None:
            self.tracks.clear()
            self.interrupted.clear()
        else:
            self.tracks.pop(track, None)
            self.interrupted.discard(track)

    def interrupt(self, track, ms, reason):
        recent = self.tracks.get(track)
        if reason in TRANSIENT and recent and 0 < ms - recent[-1][0] <= RECOVERY_MS:
            self.interrupted.add(track)
        else:
            self.reset(track)

    def _append(self, track, ms, row):
        for key, recent in list(self.tracks.items()):
            limit = RECOVERY_MS if key in self.interrupted else GAP_MS
            if ms - recent[-1][0] > limit:
                self.reset(key)
        self.interrupted.discard(track)
        window = self.tracks.setdefault(track, deque())
        if window and ms <= window[-1][0]:
            window.clear()
        window.append((ms, row))
        return window


class Temporal(TrackWindows):
    """One instance per continuous segment. Only keep a short history of tracked faces."""

    def __init__(self):
        super().__init__(weights())

    def update(self, track, ms, expression, au):
        if self.model is None or not track:
            return None
        row = features(expression, au)
        if row is None:
            self.reset(track)
            return None
        window = self._append(track, ms, row)
        while ms - window[0][0] > WINDOW_MS:
            window.popleft()
        if len(window) < MIN_FRAMES:
            return None
        times, samples = zip(*window)
        t = np.asarray(times)
        positions = np.linspace(t[0], ms, STEPS)
        right = np.searchsorted(t, positions).clip(1, len(t) - 1)
        left = right - 1
        ratio = ((positions - t[left]) / (t[right] - t[left])).astype(np.float32)[:, None]
        x = np.asarray(samples)
        probs = predict(x[left] + (x[right] - x[left]) * ratio, self.model)
        return {
            "model": MODEL,
            "from_ms": times[0],
            "to_ms": ms,
            "top": CLASSES[int(probs.argmax())],
            "scores": {name: round(float(v), 7) for name, v in zip(CLASSES, probs, strict=True)},
        }


def legacy_expression(row):
    return (
        row["topic"] == "face.expression"
        and row["status"] == "ok"
        and row["source"] == "pyfeat-2.8"
        and "temporal" not in row["data"]
    )


def replay(store, sid):
    """Rebuild old readouts from the event journal only. No decoding or writes.

    Align AU and expression by segment, track and source time, including across
    query pages. A new session already stores its answer (or explicit warm-up).
    """
    q = Query(topics=["face.expression", "face.au", "system.quality"], limit=1000)
    segments = {}
    results = {}
    for ms, rows in groupby(store.iterate(sid, q), key=lambda r: r["start_ms"]):
        pairs = {}
        uncertain = set()
        for row in rows:
            seg, track = row["segment_id"], row["track_id"]
            if row["topic"] == "system.quality":
                if row["reason"] in ("scene_cut", "frames_dropped", "late_frame"):
                    segments.pop(seg, None)
                elif row["reason"] == "track_changed" and seg in segments:
                    segments[seg].reset(track)
                elif row["reason"] == "face_uncertain":
                    uncertain.add(seg)
            elif track:
                pairs.setdefault((seg, track), {})[row["topic"]] = row
        for (seg, track), pair in pairs.items():
            face, au = pair.get("face.expression"), pair.get("face.au")
            if not (
                face
                and legacy_expression(face)
                and au
                and au["source"] == "pyfeat-2.8"
                and au["status"] == "ok"
            ):
                if seg in segments:
                    # Missing legacy AU data is not evidence of a tracking loss.
                    # Only preserve history if the journal explicitly says so.
                    reason = (
                        face.get("reason")
                        if face and face["status"] != "ok" and seg not in uncertain
                        else None
                    )
                    segments[seg].interrupt(track, ms, reason)
                continue
            if seg not in segments:
                segments[seg] = Temporal()
            reading = segments[seg].update(track, ms, face["data"], au["data"])
            if reading:
                results[face["seq"]] = reading
    return results
