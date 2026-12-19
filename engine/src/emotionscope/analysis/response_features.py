"""Half-second observations for within-person comparisons. Never pool people or raw tracks."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from math import hypot, isfinite
from statistics import median

from .personal import BREAKS

STEP = 500


@dataclass(slots=True)
class Sample:
    start: int
    end: int
    person: str
    run: str
    lane: str
    values: dict[str, float]
    # Mouth opening and view direction are visual conditions, not speech labels.
    mouth: int | None = None
    view: int | None = None
    # The learned forecast accepts probability AU samples only. Keep their
    # actual clock separate from the existing half-second reference logic.
    au_clock: tuple[int, int] | None = None
    forecastable: bool = True
    # Covering solo interval and dBFS from that interval alone.
    solo: tuple[int, int, float] | None = None


def _avg(rows, minimum=2):
    grouped = defaultdict(list)
    for row in rows:
        for key, value in row.items():
            if value is not None and isfinite(value):
                grouped[key].append(value)
    return {k: float(median(v)) for k, v in grouped.items() if len(v) >= minimum}


def _expression(data):
    # Never splice single-frame probabilities into the six-class reference.
    out = {}
    if temporal := data.get("temporal"):
        scores = temporal["scores"]
        out["happy"] = scores.get("happy")
        out["negative"] = sum(scores.get(k, 0) for k in ("angry", "sad", "fear", "disgust"))
    if dyn := data.get("dynamics"):
        out["smile"] = dyn["smile"]
    return out


def _units(data):
    a = data["values"]
    return {
        k: a.get(field)
        for k, field in (
            ("brow", "AU04"),
            ("press", "AU24"),
            ("corner", "AU12"),
            ("open", "AU25"),
            ("jaw", "AU26"),
        )
    }


def _shape(data):
    weights = data["weights"]
    return {
        key: (weights[part + "Left"] + weights[part + "Right"]) / 2
        for key, part in (
            ("shape_press", "mouthPress"),
            ("shape_corner", "mouthSmile"),
            ("shape_brow", "browDown"),
        )
        if part + "Left" in weights and part + "Right" in weights
    }


def _head(poses):
    # Use the local angular change rather than the absolute camera angle.
    if len(poses) < 2:
        return None
    speed = []
    first = poses[0]
    for next_ in poses[1:]:
        dt = next_[0] - first[0]
        if dt < 90:
            continue
        if dt <= 260:
            distance = hypot(next_[1] - first[1], next_[2] - first[2])
            if distance < 35:
                speed.append(distance * 1000 / dt)
        first = next_
    return float(median(speed)) if speed else None


def _finish(t, bucket, broken, faces):
    for (face, track), group in bucket.items():
        if track in broken or face in broken or None in broken:
            continue
        if len(faces[face]) != 1:
            # A new raw trajectory during a bin has no continuous motion.
            continue
        by_topic = defaultdict(list)
        poses = []
        rates = []
        clock = []
        probability = True
        for r in group:
            d = r["data"]
            topic = r["topic"]
            if topic == "face.pose":
                poses.append((r["start_ms"], d["yaw_deg"], d["pitch_deg"]))
            elif topic == "face.au":
                by_topic["au"].append(_units(d))
                clock.append(r["start_ms"])
                probability &= d.get("scale") == "probability"
            elif topic == "face.shape":
                by_topic["shape"].append(_shape(d))
            elif topic == "face.expression":
                by_topic["expr"].append(_expression(d))
            elif topic == "body.motion" and d.get("joints", 0) > 0:
                rates.append(d["arm_speed"])
        view = None
        if poses:
            yaw = median(p[1] for p in poses)
            if abs(yaw) > 55:
                by_topic.clear()
            view = 0 if abs(yaw) < 20 else (1 if yaw > 0 else -1)
        values = {**_avg(by_topic["au"]), **_avg(by_topic["expr"])}
        shape = _avg(by_topic["shape"])
        # Geometric values are confirmation on a separate scale. Do not
        # substitute them into a person's AU history if a frame is missing.
        if not values and shape:
            shape = {"geom_" + k[6:]: v for k, v in shape.items()}
        values.update(shape)
        opened, jaw = values.pop("open", None), values.pop("jaw", None)
        mouth = (
            None if opened is None and jaw is None else int((opened or 0) >= 0.40 or (jaw or 0) >= 0.34)
        )
        if values:
            eligible = (
                len(clock) >= 2 and probability and all(0 < b - a <= 260 for a, b in pairwise(clock))
            )
            yield Sample(
                t,
                t + STEP,
                face,
                track,
                "face",
                values,
                mouth,
                view,
                au_clock=(clock[0], clock[-1]) if eligible else None,
                forecastable=eligible,
            )
        motion = {}
        speed = _head(poses)
        if speed is not None:
            motion["head"] = speed
        if rates:
            motion["arm"] = float(median(rates))
        if motion:
            yield Sample(t, t + STEP, face, track, "body", motion, mouth, view)


def visual(rows, left, right):
    """Consume time-ordered latest revisions. A cut invalidates the affected bin."""
    start = None
    bucket = defaultdict(list)
    faces = defaultdict(set)
    broken = set()
    for r in rows:
        stamp = r["start_ms"]
        t = stamp // STEP * STEP
        if t < left or t + STEP > right:
            continue
        if t != start:
            if start is not None:
                yield from _finish(start, bucket, broken, faces)
            bucket.clear()
            faces.clear()
            broken.clear()
            start = t
        topic = r["topic"]
        face = r.get("track_id")
        if topic == "system.quality":
            if r.get("reason") in BREAKS:
                broken.add(face)
            continue
        if not face:
            continue
        raw = r.get("source_track_id") or face
        if r["status"] != "ok":
            if r.get("reason") in BREAKS:
                broken.add(face)
            continue
        if r.get("quality") is not None and r["quality"] < 0.45:
            continue
        faces[face].add(raw)
        bucket[(face, raw)].append(r)
    if start is not None:
        yield from _finish(start, bucket, broken, faces)


def acoustic(blocks):
    for speaker, items in blocks.items():
        for b in items:
            if b["values"]:
                yield Sample(
                    b["start_ms"],
                    b["end_ms"],
                    speaker,
                    b["turn_id"],
                    "voice",
                    b["values"],
                    solo=b.get("solo"),
                )
