"""Face-track reference in media time. Values describe this recording, never honesty."""

from __future__ import annotations

from collections import defaultdict
from itertools import pairwise
from statistics import mean, median

from ..contracts import Query
from ..vision.temporal import GAP_MS, SCORES, preferred
from .observations import VISION_BREAKS

LOOKBACK = 30_000
MIN_BLOCKS = 5
FIELDS = (*SCORES, "smile")
BREAKS = VISION_BREAKS | {"face_lost", "select_face", "dropped"}


def values(data):
    scores = preferred(data).get("scores", {})
    row = {k: scores[k] for k in SCORES if k in scores}
    if data.get("dynamics"):
        row["smile"] = data["dynamics"]["smile"]
    return row


def average(samples):
    grouped = defaultdict(list)
    for row in samples:
        for key, v in row.items():
            grouped[key].append(v)
    return {key: mean(v) for key, v in grouped.items()}


def reference(rows, face, at):
    """Use only the continuous run leading into at, leaving the latest second out.

    Blocks are anchored to the requested point, not to session start or the
    wall clock. Sparse frames cannot outweigh complete seconds.
    """
    samples = []
    stop = at
    raw = None
    for r in reversed(rows):
        ms = r["start_ms"]
        if ms >= at:
            continue
        if ms < at - LOOKBACK or ms < stop - GAP_MS:
            break
        topic, track = r["topic"], r.get("track_id")
        if topic == "system.quality" and r.get("reason") in BREAKS and track in (None, face):
            break
        if topic not in ("face.box", "face.expression") or track not in (None, face):
            continue
        if r["status"] != "ok":
            break
        if topic == "face.expression" and track == face:
            key = r.get("source_track_id", face)
            if raw is not None and key != raw:
                break
            raw = key
            stop = ms
            if ms < at - 1000:
                samples.append((ms, values(r["data"])))
    bins = defaultdict(list)
    for ms, row in samples:
        bins[(at - ms - 1) // 1000].append(row)
    valid = {i: average(rows) for i, rows in bins.items() if len(rows) >= 3}
    groups = defaultdict(list)
    for block in valid.values():
        for name, value in block.items():
            groups[name].append(value)
    center = {key: median(v) for key, v in groups.items() if len(v) >= MIN_BLOCKS}
    spread = {key: median(abs(x - center[key]) for x in groups[key]) for key in center}
    return {
        "n": len(valid),
        "from_ms": at - 1000 * (max(valid) + 1) if valid else None,
        "to_ms": at - 1000 if valid else None,
        "center": center,
        "mad": spread,
    }


def compare(ref, sample):
    actual = average(sample)
    change = []
    for k, center in ref["center"].items():
        if k not in actual:
            continue
        delta = actual[k] - center
        # Presentation thresholds only. Never alter a classification.
        if abs(delta) >= max(0.15, 2.9652 * ref["mad"][k]):
            change.append(
                {
                    "key": k,
                    "from": round(center, 4),
                    "to": round(actual[k], 4),
                    "delta": round(delta, 4),
                }
            )
    change.sort(key=lambda r: -abs(r["delta"]))
    return {
        "n": ref["n"],
        "from_ms": ref["from_ms"],
        "to_ms": ref["to_ms"],
        "current": {k: round(v, 4) for k, v in actual.items()},
        "center": {k: round(v, 4) for k, v in ref["center"].items()},
        "changes": change,
    }


def for_slice(rows, face, lo, hi, history):
    if not face:
        return None
    valid = [
        r
        for r in rows
        if lo <= r["start_ms"] < hi
        and r["topic"] == "face.expression"
        and r["track_id"] == face
        and r["status"] == "ok"
    ]
    if len(valid) < 3:
        return None
    ref = reference(history, face, lo)
    previous = next(
        (
            r
            for r in reversed(history)
            if r["topic"] == "face.expression" and r.get("track_id") == face and r["start_ms"] < lo
        ),
        None,
    )
    # A change of shot can reuse a face ID. Do not compare across that boundary.
    interrupted = (
        previous is None
        or valid[0]["start_ms"] - previous["start_ms"] > GAP_MS
        or hi - valid[-1]["start_ms"] > GAP_MS
        or any(r.get("source_track_id", face) != previous.get("source_track_id", face) for r in valid)
        or any(b["start_ms"] - a["start_ms"] > GAP_MS for a, b in pairwise(valid))
        or any(
            lo <= r["start_ms"] < hi
            and (
                (
                    r["topic"] == "system.quality"
                    and r.get("reason") in BREAKS
                    and r.get("track_id") in (face, None)
                )
                or (
                    r["topic"] in ("face.box", "face.expression")
                    and r.get("track_id") in (face, None)
                    and r["status"] != "ok"
                )
            )
            for r in rows
        )
    )
    if interrupted:
        ref = reference([], face, lo)
    return compare(ref, [values(r["data"]) for r in valid])


def preceding(store, sid, segment, at, seq):
    if at <= 0:
        return []
    q = Query(
        segment_id=segment,
        from_ms=max(0, at - LOOKBACK),
        to_ms=at,
        limit=1000,
        topics=["face.box", "face.expression", "system.quality"],
    )
    return list(store.iterate(sid, q, workbench=True, watermark=seq))
