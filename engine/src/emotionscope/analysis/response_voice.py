"""Measure completed solo speech on a source-time grid, without reading the journal.

A snapshot provides the current speaker for each member. Only audio.expression
provides its diarizer's solo intervals. A transcript, VAD, or a turn-wide
average alone cannot establish who produced a particular acoustic sample.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import groupby, takewhile
from math import isfinite

from .voice import weighted_median

# Same acoustic boundaries as turns.Segment, without importing the vision stack.
_AUDIO_BREAKS = {"audio_gap", "capture_gap", "resume", "recording_slow"}


@dataclass(slots=True)
class _Window:
    turn: dict
    spans: list[tuple[int, int]] = field(default_factory=list)
    track: str | None = None
    last_end: int = -1


def _grid(a, b, low, high, step):
    return range(max(low, a // step * step), min(high, b), step)


def _owners(turns, low, high, right, step):
    """Reserve cells before examining samples, including unnamed competing turns."""
    windows, members = {}, {}
    for turn in turns:
        a, b = turn["start_ms"], turn["end_ms"]
        usable = turn.get("speaker_id") and not turn.get("stale") and b <= right
        for start in _grid(a, b, low, high, step):
            # One sample series cannot represent a handoff, even between two
            # consecutive turns of the same speaker. Never use a majority vote.
            windows[start] = _Window(turn) if usable and start not in windows else None
        if usable:
            for ref in turn["members"]:
                if a <= ref["start_ms"] < ref["end_ms"] <= b:
                    key = (ref["id"], ref["rev"], ref["start_ms"], ref["end_ms"])
                    members[key] = turn
    return {t: w for t, w in windows.items() if w}, members


def _solo(row):
    data = row["data"]
    # Untimed background events (e.g. music) cannot be subtracted from the mix.
    if row["status"] != "ok" or any(e.lower() != "speech" for e in data.get("events", ())):
        return []
    spans = []
    previous = row["start_ms"]
    for a, b in data.get("solo_ms") or ():
        if not previous <= a < b <= row["end_ms"]:
            return []
        if spans and previous == a:
            spans[-1] = (spans[-1][0], b)
        else:
            spans.append((a, b))
        previous = b
    return spans


def _claim(row, windows, members, low, high, right, step):
    a, b = row["start_ms"], row["end_ms"]
    if b <= low or a >= b:
        return
    key = (row["event_id"], row["rev"], a, b)
    owner = members.get(key) if b <= right else None
    spans = _solo(row) if owner else []
    track = row.get("track_id")
    for t in _grid(a, b, low, high, step):
        win = windows.get(t)
        if win is None:
            continue
        if (
            win.turn is not owner
            or not spans
            or a < win.last_end
            or (win.last_end >= 0 and win.track != track)
        ):
            # An unclaimed voice or overlapping expression vetoes this cell.
            del windows[t]
            continue
        win.last_end, win.track = b, track
        win.spans.extend((x, y) for x, y in spans if x < t + step and y > t)


def _measure(win, samples, start, step, track_solo):
    """Samples and solo runs are both ordered, half-open and non-overlapping."""
    points = {"pitch": [], "energy": []}
    previous = start
    index = 0
    for a, pair in samples.items():
        if len(pair) != 2 or "audio.vad" not in pair or "audio.prosody" not in pair:
            continue
        vad, prosody = pair["audio.vad"], pair["audio.prosody"]
        b = vad["end_ms"]
        if b != prosody["end_ms"] or a >= b or b > start + step:
            continue
        if a < previous:
            return None
        previous = b
        if (
            vad.get("track_id") != win.track
            or prosody.get("track_id") != win.track
            or vad["status"] != "ok"
            or prosody["status"] != "ok"
            or vad["data"].get("speech") is not True
        ):
            continue
        while index < len(win.spans) and win.spans[index][1] <= a:
            index += 1
        if index == len(win.spans):
            break
        left, right = win.spans[index]
        if a < left or b > right:
            # RMS and pitch summarize an entire frame. Clipping a mixed frame's
            # duration would still include the other speaker in its value.
            continue
        data = prosody["data"]
        db, hz = data.get("rms_dbfs"), data.get("f0_hz")
        if db is not None and isfinite(db):
            points["energy"].append((a, b, float(db)))
        # The native extractor uses a two-frame window for F0, one for RMS.
        lookback = 32 if prosody.get("source") == "prosody-1" else 0
        if hz is not None and a - lookback >= left and isfinite(hz) and hz > 0:
            points["pitch"].append((a, b, float(hz)))
    values = {}
    valid_ms = step
    for key, data in points.items():
        duration = sum(b - a for a, b, _ in data)
        if 10 * duration >= 7 * step:
            values[key] = weighted_median(data)
            valid_ms = min(valid_ms, duration)
    if values:
        result = {
            "start_ms": start,
            "end_ms": start + step,
            "values": values,
            "valid_ms": valid_ms,
            "turn_id": win.turn["id"],
        }
        if track_solo and "energy" in values:
            # The older within-turn measurement can use several disjoint
            # solo spans. The predictor needs a single uninterrupted run.
            for a, b in win.spans:
                if 10 * (b - a) < 7 * step:
                    continue
                same = [p for p in points["energy"] if a <= p[0] and p[1] <= b]
                if 10 * sum(v - u for u, v, _ in same) >= 7 * step:
                    result["solo"] = (a, b, weighted_median(same))
                    break
        return result
    return None


def blocks(
    turns: list[dict],
    rows: Iterable[dict],
    left: int,
    right: int,
    step: int = 500,
    *,
    track_solo: bool = False,
) -> dict[str, list[dict]]:
    """Return non-overlapping, complete cells of one snapshot in [left, right).

    rows must be revision-resolved and ordered by start_ms. A full cell needs
    at least 70% VAD-positive solo coverage independently for pitch (median Hz)
    and energy (median dBFS). valid_ms is the least support among emitted
    measurements. No pending turn, incomplete frame, or mixed-language text
    rate contributes. Acoustic frames are buffered for just one cell at a time.
    """
    if step <= 0:
        raise ValueError("step must be positive")
    low = (left + step - 1) // step * step
    high = right // step * step
    if low >= high:
        return {}
    active = [t for t in turns if t["end_ms"] > low and t["start_ms"] < high]
    segments = {t["segment_id"] for t in active}
    if len(segments) != 1:
        return {}
    segment = segments.pop()
    windows, members = _owners(active, low, high, right, step)
    if not windows:
        return {}
    pending = []
    cuts = []
    played = takewhile(lambda row: row["start_ms"] < right, rows)
    for start, group in groupby(played, key=lambda r: r["start_ms"] // step * step):
        samples = {}
        for row in group:
            if row["segment_id"] != segment:
                continue
            topic = row["topic"]
            a, b = row["start_ms"], row["end_ms"]
            if topic == "audio.expression":
                _claim(row, windows, members, low, high, right, step)
            elif topic == "system.quality":
                data = row["data"]
                if (row.get("reason") or data.get("reason")) in _AUDIO_BREAKS or (
                    row["status"] == "gap" and data.get("module") in ("audio", "capture")
                ):
                    cuts.append(a)
                    if a > start:
                        windows.pop(start, None)
                    if b > a:
                        for t in _grid(a, b, low, high, step):
                            windows.pop(t, None)
            elif topic in ("audio.vad", "audio.prosody") and start in windows:
                pair = samples.setdefault(a, {})
                if topic in pair:
                    # Ambiguous tracks must not double the amount of support.
                    windows.pop(start)
                else:
                    pair[topic] = row
        win = windows.pop(start, None)
        if win and win.spans and (block := _measure(win, samples, start, step, track_solo)):
            pending.append((win.turn, block))

    # A discontinuity can arrive later than its expression in source order.
    # As in turns.Segment, withhold the whole turn if it spans that boundary.
    result = defaultdict(list)
    for turn, block in pending:
        i = bisect_right(cuts, turn["start_ms"])
        if i == len(cuts) or cuts[i] >= turn["end_ms"]:
            result[turn["speaker_id"]].append(block)
    return dict(result)
