"""Summarize a bounded, revision-resolved journal slice without opening the media."""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from ..vision import dynamics
from ..vision.temporal import GAP_MS, MIN_FRAMES, SCORES, features, preferred
from . import valence

VISION_BREAKS = {"scene_cut", "frames_dropped", "late_frame", "capture_gap", "track_changed"}
AUDIO_BREAKS = {"audio_gap", "capture_gap", "resume", "recording_slow"}


def intersection(a, b, c, d):
    left, right = max(a, c), min(b, d)
    return [left, right] if left < right else None


def merge(spans):
    out = []
    for a, b in sorted(spans):
        if a >= b:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return out


def duration(spans):
    return sum(b - a for a, b in merge(spans))


def tracks(rows, turns, selected):
    """Keep a face selection separate from confirmed speech ownership."""
    seen = defaultdict(set)
    bound = set()
    actions = set()
    for r in rows:
        if r["status"] != "ok" or not r["track_id"]:
            continue
        if r["topic"] in ("face.box", "face.expression"):
            seen[r["track_id"]].add(r["start_ms"])
        elif r["topic"] == "body.action":
            actions.add(r["track_id"])
    for turn in turns:
        if turn.get("face_id") and turn.get("face_ranges") and not turn.get("stale"):
            bound.add(turn["face_id"])
    ranking = sorted(seen, key=lambda f: (-len(seen[f]), f))
    # A two-frame false detection must not turn a whole monologue into
    # a group. Keep it selectable, matching the 10% ambiguity rule.
    contested = len(ranking) > 1 and len(seen[ranking[1]]) >= len(seen[ranking[0]]) * 0.1
    if not selected:
        if len(bound) == 1:
            selected = next(iter(bound))
        elif ranking and not contested:
            selected = ranking[0]
    # A long action can overlap an interval without any new face boxes.
    # Include that track in the picker, without letting a movement cast a vote.
    faces = ranking + sorted((actions | bound) - set(ranking))
    if not ranking and not selected and len(faces) == 1:
        selected = faces[0]
    return faces, selected, contested or bool(ranking and selected != ranking[0])


def _runs(rows, face):
    """Return real runs, never concatenate a track across a loss or scene cut."""
    by_time = defaultdict(dict)
    cuts = set()
    raw = None
    for r in rows:
        t = r["start_ms"]
        if r["topic"] == "system.quality" and r.get("reason") in VISION_BREAKS:
            cuts.add(t)
        if r["track_id"] != face:
            continue
        if r["topic"] == "face.box" and r["status"] != "ok":
            cuts.add(t)
        if r["topic"] in ("face.au", "face.expression"):
            source = r.get("source_track_id", face)
            if raw is not None and raw != source:
                cuts.add(t)
            raw = source
            by_time[t][r["topic"]] = r
    run = []
    for t in sorted(cuts | by_time.keys()):
        if run and (t in cuts or t - run[-1][0] > GAP_MS):
            yield run
            run = []
        if t not in by_time:
            continue
        expr, au = by_time[t].get("face.expression"), by_time[t].get("face.au")
        if (
            not expr
            or not au
            or expr["status"] != "ok"
            or au["status"] != "ok"
            or expr["source"] != "pyfeat-2.8"
            or au["source"] != "pyfeat-2.8"
        ):
            pair = None
        else:
            pair = features(expr["data"], au["data"])
        if pair is None:
            if run:
                yield run
                run = []
            continue
        run.append((t, expr, pair))
    if run:
        yield run


def _smiles(readings):
    """Two adjacent >= .70 readings are required, measured in source time."""
    out = []
    prev = None
    for ms, data in readings:
        if not data or data["smile"] < 0.70:
            prev = None
            continue
        if prev is not None and 0 < ms - prev <= GAP_MS:
            if out and out[-1][1] == prev + 1:
                out[-1][1] = ms + 1
            else:
                out.append([prev, ms + 1])
        prev = ms
    return out


def visual(rows, face, lo, hi, multiple):
    meta = {"samples": 0, "smiles": [], "window": None, "history_ms": 0, "change": None}
    if not face:
        return {"visual": "multiple" if multiple else "absent"}, meta
    best = max(_runs(rows, face), key=len, default=[])
    meta["samples"] = len(best)
    if len(best) < MIN_FRAMES:
        return {"visual": "short" if best else "absent"}, meta
    times = np.asarray([x[0] for x in best])
    step = min(GAP_MS, int(np.median(np.diff(times))))
    stop = min(hi, int(times[-1]) + step)
    meta["window"] = [int(times[0]), stop]
    if stop - times[0] < 0.60 * (hi - lo):
        return {"visual": "fragmented"}, meta
    preferred_rows = [preferred(r["data"]) for _, r, _ in best]
    scores = np.asarray([[p["scores"].get(k, 0.0) for k in SCORES] for p in preferred_rows], np.float32)
    v = valence.visual_features([x[2] for x in best], scores)
    observations = [(ms, r["data"].get("dynamics")) for ms, r, _ in best]
    # Older journals lack the unified layer. An observed V0 is preferable to
    # pretending a missing Deep32 series is a sequence of negative detections.
    values = [dynamics.vector(d) for _, d in observations if d]
    extra = valence.stats(values) if values else None
    meta["smiles"] = _smiles(observations)
    meta["history_ms"] = max(
        0,
        lo
        - min(
            [p.get("from_ms", lo) for p in preferred_rows]
            + [d["from_ms"] for _, d in observations if d]
        ),
    )
    n = max(1, len(scores) // 3)
    first, last = SCORES[scores[:n].mean(0).argmax()], SCORES[scores[-n:].mean(0).argmax()]
    if first != last:
        meta["change"] = {"from": first, "to": last, "at_ms": int(times[-n])}
    return {"v": v, "extra": extra, "smile": bool(meta["smiles"]) if len(values) >= 2 else None}, meta


def _words(rows, turns, lo, hi):
    """Use full corrected utterances or tokens inside the selection. No raw text in the report."""
    text = []
    languages = set()
    covered = set()
    partial = edited = False
    for t in turns:
        if not t.get("edited") or t.get("stale"):
            continue
        if t.get("text") == t.get("original"):
            continue
        covered.update(v["id"] for v in t["members"])
        if lo <= t["start_ms"] and t["end_ms"] <= hi:
            text.append((t["start_ms"], t["text"]))
            edited = True
        else:
            partial = True
    for r in rows:
        d = r["data"]
        if (
            r["topic"] != "speech.text"
            or r["event_id"] in covered
            or r["status"] != "ok"
            or not d.get("final")
        ):
            continue
        start = r["start_ms"]
        if start >= lo and r["end_ms"] <= hi:
            value = d.get("text", "")
        else:
            partial = True
            tokens, ms = d.get("tokens", []), d.get("timestamps_ms", [])
            if not tokens or len(tokens) != len(ms):
                continue
            value = "".join(k for k, t in zip(tokens, ms, strict=True) if lo <= t < hi)
        if value:
            text.append((start, value))
            if d.get("language"):
                languages.add(d["language"])
    return " ".join(v for _, v in sorted(text)), {
        "edited": edited,
        "partial": partial,
        "languages": sorted(languages),
    }


def audio(rows, turns, lo, hi):
    vad = {}
    spans = []
    prosody = []
    broken = False
    for r in rows:
        topic = r["topic"]
        if (
            topic == "system.quality"
            and lo < r["start_ms"] < hi
            and (
                r.get("reason") in AUDIO_BREAKS
                or (r["status"] == "gap" and r["data"].get("module") in ("audio", "capture"))
            )
        ):
            broken = True
        if r["status"] != "ok":
            continue
        start = r["start_ms"]
        if topic == "audio.vad":
            vad[(start, r["end_ms"])] = r["data"]
        elif topic == "audio.prosody":
            prosody.append(r)
        elif topic == "audio.expression":
            spans.append((max(lo, start), min(hi, r["end_ms"]), r["data"]))
    blocks = []
    covered = []
    for r in prosody:
        start, end = r["start_ms"], r["end_ms"]
        d = vad.get((start, end))
        if d and start < end:
            blocks.append((d["speech"], d["p_speech"], r["data"]["rms_dbfs"], r["data"]["f0_hz"]))
            covered.append((max(lo, start), min(hi, end)))
    text, meta = _words(rows, turns, lo, hi)
    enough = duration(covered) >= 0.60 * (hi - lo)
    a = valence.acoustic_features(blocks, spans) if enough and not broken else None
    negative = merge((a, b) for a, b, d in spans if d.get("label") in ("angry", "sad"))
    # A selection can start inside an audio block. Use elapsed time once for
    # the optional rule without changing the features of either trained model.
    fraction = sum(end - start for start, end in negative) / (hi - lo)
    meta.update(gap=broken, negative=negative, blocks=len(blocks), sufficient=enough)
    return {"a": a, "text": text if not broken else "", "negative_fraction": fraction}, meta
