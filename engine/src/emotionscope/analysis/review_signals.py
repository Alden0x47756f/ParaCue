"""Compact, time-local observations for the optional statement review."""

from __future__ import annotations

from collections import defaultdict
from itertools import pairwise
from math import hypot
from statistics import median

from ..vision.temporal import GAP_MS
from . import gesture_samples
from .personal import BREAKS


def _eyes(weights):
    # Eye-in-head movement, not camera coordinates or eye contact. Mirror the
    # horizontal directions of the two eyes before taking their average.
    try:
        if max(weights["eyeBlinkLeft"], weights["eyeBlinkRight"]) >= 0.35:
            return None
        x = weights["eyeLookOutLeft"] - weights["eyeLookInLeft"]
        x += weights["eyeLookInRight"] - weights["eyeLookOutRight"]
        y = sum(weights["eyeLookUp" + s] - weights["eyeLookDown" + s] for s in ("Left", "Right"))
        return x / 2, y / 2
    except KeyError:
        return None


def _facial(rows):
    units = defaultdict(list)
    paired, eyes, poses = [], {}, {}
    for r in rows:
        d, t = r["data"], r["start_ms"]
        if r["topic"] == "face.au" and d.get("scale") == "probability":
            v = d["values"]
            for k in ("AU04", "AU07", "AU24"):
                if k in v:
                    units[k].append(v[k])
            if "AU06" in v and "AU12" in v:
                paired.append((t, v["AU06"], v["AU12"]))
        elif r["topic"] == "face.pose":
            poses[t] = (d["yaw_deg"], d["pitch_deg"], d["roll_deg"])
        elif r["topic"] == "face.shape":
            point = _eyes(d["weights"])
            if point is not None:
                eyes[t] = point

    out = {}
    tension = {k: round(median(v), 3) for k, v in units.items() if len(v) >= 3}
    if tension:
        out["tension_au"] = tension
    # Activation at the same instant, never the independent peaks of two AUs.
    if len(paired) >= 3:
        smiling = [(t, eye, lip) for t, eye, lip in paired if lip >= 0.5]
        if smiling:
            t, eye, lip = max(smiling, key=lambda x: min(x[1], x[2]))
            out["smile"] = {
                "samples": len(paired),
                "au12_on": len(smiling),
                "both_on": sum(e >= 0.5 for _, e, _ in smiling),
                "at_ms": t,
                "AU06": round(eye, 3),
                "AU12": round(lip, 3),
            }

    # Use only comparable, nearly frontal frames. Skip abrupt head movement,
    # long holes, blinks and too-short observations rather than filling gaps.
    ts = sorted(t for t in eyes if t in poses and abs(poses[t][0]) <= 30)
    if (
        len(ts) >= 6
        and ts[-1] - ts[0] >= 400
        and all(b - a <= GAP_MS for a, b in pairwise(ts))
        and all(max(axis) - min(axis) <= 10 for axis in zip(*(poses[t] for t in ts)))
    ):
        x, y = (median(axis) for axis in zip(*(eyes[t] for t in ts)))
        spread = median(hypot(eyes[t][0] - x, eyes[t][1] - y) for t in ts)
        out["gaze"] = {
            "spread": round(spread, 4),
            "samples": len(ts),
            "from_ms": ts[0],
            "to_ms": ts[-1],
        }
    return out


def _voice(rows, records):
    # The continuous mix is not a speaker track. Attribute only voiced frames
    # wholly inside one transcript turn belonging to the target speaker.
    speaker = records["A"].get("speaker")
    if not speaker:
        return {}
    turns = [r for r in records.values() if "from_ms" in r]
    measured = defaultdict(list)
    for r in rows:
        d = r["data"]
        if r["topic"] != "audio.prosody" or r["status"] != "ok" or not d.get("f0_hz"):
            continue
        a, b = r["start_ms"], r["end_ms"]
        if r.get("source") == "prosody-1":
            a -= 32
        hits = [line for line in turns if line["from_ms"] < b and line["to_ms"] > a]
        if len(hits) != 1 or hits[0].get("speaker") != speaker:
            continue
        if a < hits[0]["from_ms"] or b > hits[0]["to_ms"]:
            continue
        for k in ("f0_hz", "rms_dbfs", "spectral_ratio_db"):
            if d.get(k) is not None:
                measured[k].append(d[k])
    if len(measured["f0_hz"]) < 6:
        return {}
    return dict(
        speaker=speaker,
        samples=len(measured["f0_hz"]),
        **{k: round(median(v), 2) for k, v in measured.items() if len(v) >= 6},
    )


def enrich(windows, rows, face, records):
    """Return aggregates only. No camera frames, audio, raw AU or gaze series."""
    for w in windows.values():
        a, b = w["from_ms"], w["to_ms"]
        if b <= a:
            continue
        part = [r for r in rows if a <= r["start_ms"] < b and r["end_ms"] <= b]
        voice = _voice(part, records)
        if voice:
            w["voice"] = voice
        if not face:
            continue
        clean = [
            r
            for r in part
            if r["track_id"] == face
            and r["status"] == "ok"
            and (r.get("quality") is None or r["quality"] >= 0.45)
            and r["topic"] in ("face.shape", "face.au", "face.pose")
        ]
        tracks = {r.get("source_track_id") or face for r in clean}
        if len(tracks) != 1:
            continue
        # A single missed frame must not discard an entire turn of actual AU
        # observations. Keep a brief, bounded loss on the same raw track only.
        breaks = {r.get("reason") for r in part if r["track_id"] in (None, face)} & BREAKS
        if breaks - {"face_lost"}:
            continue
        if breaks:
            ts = sorted({r["start_ms"] for r in clean})
            if any(t2 - t1 > GAP_MS for t1, t2 in pairwise(ts)):
                continue
        w.update(_facial(clean))


def short_movements(rows, face, a, b):
    if not face:
        return []
    points = defaultdict(list)
    for _ in gesture_samples.collect((r for r in rows if r["track_id"] in (None, face)), points):
        pass
    return [
        r["data"]
        for r in gesture_samples.derived(points, a, b, rows)
        if r["track_id"] == face
        and 0 < r["end_ms"] - r["start_ms"] <= 500
        and r["data"]["label"] != "低头后抬回"
    ][:12]
