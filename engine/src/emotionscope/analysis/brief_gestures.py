"""Short visible movements, separate from sustained personal deviations."""

from __future__ import annotations

from itertools import groupby, pairwise
from math import isfinite
from operator import itemgetter
from statistics import median
from typing import NamedTuple


class _Point(NamedTuple):
    t: int
    main: float
    outer: float
    yaw: float | None

    @property
    def level(self):
        return self.main + self.outer


class _Pressure(NamedTuple):
    t: int
    value: float
    frame: int


def _frames(samples, face, lo, hi):
    """Coalesce separate pose/AU packets. None always ends both histories."""
    prior = None
    for t, rows in groupby(samples, key=itemgetter(0)):
        if t < lo:
            continue
        if t >= hi:
            break
        tracks = {}
        cut = False
        for _, person, raw, data in rows:
            if person not in (face, None):
                continue
            if raw is None:
                cut = True
            elif person == face:
                tracks.setdefault(raw, {}).update(data)
        if cut or len(tracks) > 1:
            yield None
            prior = None
        if len(tracks) == 1:
            raw, values = next(iter(tracks.items()))
            if prior is not None and prior != raw:
                yield None
            prior = raw
            yield t, values


def _valid(v, low, high):
    return type(v) in (float, int) and isfinite(v) and low <= v <= high


def _runs(frames, kind):
    """Determine cadence separately for AU and pose, never filling absent frames."""
    sequence = []
    brow = kind == "brow_raise"
    for index, frame in enumerate(frames + [None]):
        point = None
        if frame is not None and kind == "brow_lower":
            t, d = frame
            if "au04" not in d:
                continue
            if _valid(d["au04"], 0, 1):
                point = _Pressure(t, d["au04"], index)
        elif frame is not None:
            t, d = frame
            if not (("au01" in d or "au02" in d) if brow else "pitch" in d):
                continue
            main, outer = (d.get("au01"), d.get("au02")) if brow else (d.get("pitch"), 0)
            yaw = d.get("yaw")
            usable = (_valid(main, 0, 1) and _valid(outer, 0, 1)) if brow else _valid(main, -60, 60)
            if usable and ("yaw" not in d or _valid(yaw, -45, 45)):
                point = _Point(t, main, outer, yaw)
        if sequence and (point is None or point.t - sequence[-1].t > 235):
            if len(sequence) >= 5:
                cadence = median(b.t - a.t for a, b in pairwise(sequence))
                start = 0
                for i in range(1, len(sequence)):
                    if sequence[i].t - sequence[i - 1].t > 1.6 * cadence + 8:
                        yield sequence[start:i]
                        start = i
                yield sequence[start:]
            sequence = []
        if point is not None:
            sequence.append(point)


def _flank(run, i, step):
    # Two low samples on either side rule out isolated glitches. Pick the
    # nearest such pair in a tie, keeping the reported gesture short.
    best = None
    level = float("inf")
    for j in range(i + 2 * step, len(run) if step > 0 else -1, step):
        dt = abs(run[j].t - run[i].t)
        if dt > 700:
            break
        if dt < 180:
            continue
        score = max(run[j].level, run[j - step].level)
        if score < level:
            best, level = j, score
    return best


def _complete(run, first, i, last, brow):
    peak = run[i]
    edges = [run[first], run[first + 1], run[last - 1], run[last]]
    top = max(p.main for p in edges)
    height = peak.main - top
    if brow:
        # Inner and outer brow raisers must agree on the same frames.
        outer = max(p.outer for p in edges)
        if (
            peak.main < 0.70
            or peak.outer < 0.32
            or height < 0.4
            or peak.outer - outer < 0.20
            or top > 0.5
        ):
            return False
    else:
        # The caller supplies pitch only for a verified positive-down axis.
        # Reject a drift, a change in level or a large horizontal rotation.
        if height < 5.25 or top - min(p.main for p in edges) > max(2.6, 0.42 * height):
            return False
    span = run[first : last + 1]
    yaw = [p.yaw for p in span if p.yaw is not None]
    if yaw and max(yaw) - min(yaw) > (23 if brow else 16):
        return False
    if peak.level < max(p.level for p in span):
        return False

    # Keep only a contiguous, supported peak and two predominantly monotone
    # slopes. A single-frame maximum cannot trigger a gesture.
    def high(p):
        return p.main >= top + 0.56 * height and (not brow or p.outer >= outer + 0.12)

    a = b = i
    while a > first and high(run[a - 1]):
        a -= 1
    while b < last and high(run[b + 1]):
        b += 1
    if run[b].t - run[a].t < 85:
        return False
    for left, right in ((first, i), (i, last)):
        travel = sum(abs(run[j + 1].level - run[j].level) for j in range(left, right))
        if abs(run[right].level - run[left].level) < 0.6 * travel:
            return False
    return True


def _strokes(run, brow):
    candidates = []
    for i in range(2, len(run) - 2):
        p = run[i]
        if p.level < run[i - 1].level or p.level <= run[i + 1].level:
            continue
        first, last = _flank(run, i, -1), _flank(run, i, 1)
        if first is None or last is None or not _complete(run, first, i, last, brow):
            continue
        strength = p.level - max(run[first].level, run[last].level)
        candidates.append((strength, run[first].t, p.t, run[last].t + 1))
    # A small ripple on the way back must not become an additional action.
    accepted = []
    for _, start, at, end in sorted(candidates, reverse=True):
        if any(abs(at - u) < 850 or start < b and a < end for a, u, b in accepted):
            continue
        accepted.append((start, at, end))
    yield from accepted


def _stable_view(span):
    # Pose can be denser than AUs. Check every intervening frame.
    for key, limit, delta in (("yaw", 45, 10), ("pitch", 35, 5), ("look", 0.70, 0.38)):
        values = [d[key] for _, d in span if key in d]
        if values and (
            not all(_valid(v, -limit, limit) for v in values) or max(values) - min(values) > delta
        ):
            return False
    return True


def _tightening(run, frames):
    """Require a low, stable lead-in and a supported high, not just a peak."""
    for i, p in enumerate(run):
        if i < 4 or p.value < 0.55 or run[i - 1].value >= 0.55:
            continue
        j = i + 1
        while j < len(run) and run[j].value >= 0.55:
            j += 1
        high = run[i:j]
        if len(high) < 3 or not 150 <= high[-1].t - p.t <= 700:
            continue
        a = i - 1
        while a and p.t - run[a - 1].t <= 850:
            a -= 1
        prior = [q for q in run[a:i] if p.t - q.t >= 120]
        if len(prior) < 4 or prior[-1].t - prior[0].t < 280:
            continue
        levels = [q.value for q in prior]
        base = median(levels)
        if max(levels) - min(levels) > 0.24 or base > 0.38:
            continue

        # Two low readings are needed to claim a return. A cut, an absent
        # face or the end of playback can only bound the high we actually saw.
        k = j
        end = high[-1]
        while k < len(run) and run[k].t - end.t <= 400 and run[k].value > base + 0.15:
            k += 1
        returned = k + 1 < len(run)
        if run[min(k, len(run) - 1)].t - end.t > 400:
            continue
        if returned:
            if run[k + 1].value > base + 0.15:
                continue
            end = run[k + 1]

        if not _stable_view(frames[prior[0].frame : end.frame + 1]):
            continue
        before, during = (
            [frames[q.frame][1]["down"] for q in group if "down" in frames[q.frame][1]]
            for group in (prior, high)
        )
        paired = len(before) >= 3 and len(during) >= 2
        if paired and median(during) - median(before) < 0.10:
            continue
        peak = max(high, key=lambda q: q.value)
        if peak.value < 0.70 or median(q.value for q in high) - base < (0.35 if paired else 0.48):
            continue
        yield p.t, peak.t, end.t + 1, "眉间收紧后回落" if returned else "眉间收紧（未见回落）"


def detect(samples, face, lo, hi, actions):
    """Return brief movements for one face and one [lo, hi) segment."""
    if not face or lo >= hi:
        return []
    frames = list(_frames(samples, face, lo, hi))
    found = []
    for kind, label in (("brow_raise", "抬眉后回落"), ("nod", "低头后抬回"), ("brow_lower", None)):
        veto = ("brow_lower", "brow_raise", "nod", "turn") if kind == "brow_lower" else (kind,)
        existing = [
            (r["start_ms"], max(r["start_ms"] + 1, r["end_ms"]))
            for r in actions
            if r["topic"] == "face.action"
            and r.get("track_id") == face
            and r.get("status", "ok") == "ok"
            and r["data"].get("kind") in veto
        ]
        if kind == "brow_lower":
            existing.extend((m["start_ms"], m["end_ms"]) for m in found)
        for run in _runs(frames, kind):
            if kind == "brow_lower":
                marks = _tightening(run, frames)
            else:
                marks = ((*item, label) for item in _strokes(run, kind == "brow_raise"))
            for start, at, end, text in marks:
                if any(start < b and a < end for a, b in existing):
                    continue
                found.append(
                    {"lane": "face", "label": text, "start_ms": start, "at_ms": at, "end_ms": end}
                )
    return sorted(found, key=itemgetter("at_ms", "label"))
