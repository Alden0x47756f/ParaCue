"""Short changes *within* a response, separate from departures from prior behavior."""

from __future__ import annotations

import itertools
from collections import defaultdict
from statistics import mean

from .response_model import CHECKS, FEATURES

_NAMES = {
    "smile": ("笑容增强", "笑容减弱"),
    "corner": ("嘴角上扬", "嘴角回落"),
    "press": ("抿唇加深", "抿唇减弱"),
    "brow": ("压眉加深", "压眉减弱"),
    "pitch": ("音高上移", "音高下移"),
    "energy": ("音量增大", "音量减小"),
    "arm": ("手臂移动加快", "手臂移动放缓"),
}


def _values(group, key):
    return [s.values[key] for s in group if key in s.values]


def _agrees(group, key, sign):
    # A shape, action unit and smile score from one face are still one lane.
    # Do not call an isolated prediction fluctuation a change in expression.
    if key == "smile":
        candidates = (("corner", 0.16), ("shape_corner", 0.10))
    elif key in CHECKS:
        candidates = ((CHECKS[key], 0.10),)
        if key == "corner":
            candidates += (("smile", 0.25),)
    else:
        return True
    for channel, amount in candidates:
        values = _values(group, channel)
        if len(values) == 4 and sign * (mean(values[2:]) - mean(values[:2])) >= amount:
            return True
    return False


def _scores(group):
    pivot = group[2]
    for key, names in _NAMES.items():
        if FEATURES[key].lane != pivot.lane:
            continue
        values = _values(group, key)
        if len(values) < 4:
            continue
        lo, hi = mean(values[:2]), mean(values[2:])
        band = FEATURES[key].floor
        if key == "pitch":
            band = max(band, 0.2 * lo)
            if max(values) > min(values) * 2:
                continue
        if abs(hi - lo) < band:
            continue
        sign = 1 if hi > lo else -1
        # Require separation on *both* sides. A single extreme value must
        # not generate an up/down pair, even on an otherwise flat track.
        if min(sign * v for v in values[2:]) - max(sign * v for v in values[:2]) < 0.45 * band:
            continue
        if not _agrees(group, key, sign):
            continue
        yield (
            abs(hi - lo) / band,
            {
                "key": key,
                "lane": pivot.lane,
                "direction": sign,
                "label": names[sign < 0],
                "at_ms": pivot.start,
                "start_ms": group[0].start,
                "end_ms": group[-1].end,
                "before": round(lo * FEATURES[key].scale, 2),
                "after": round(hi * FEATURES[key].scale, 2),
                "unit": FEATURES[key].unit,
            },
        )


def within(series, window, face):
    """A one-second vs one-second change is not a personal abnormality.

    Four complete half-second cells must be consecutive on the same raw
    trajectory or utterance. No look-ahead past the currently played range.
    """
    tracks = defaultdict(list)
    for s in series:
        if s.start < window["from_ms"] or s.end > window["to_ms"]:
            continue
        if s.lane == "voice":
            if s.person != window["speaker_id"] or (
                window["pair_status"] != "window" and s.run not in window["answer_ids"]
            ):
                continue
        elif not face or s.person != face:
            continue
        tracks[(s.lane, s.run)].append(s)
    scores = []
    for track in tracks.values():
        for i in range(3, len(track)):
            group = track[i - 3 : i + 1]
            if group[2].start < window["question_ms"] or any(
                a.end != b.start for a, b in itertools.pairwise(group)
            ):
                continue
            scores.extend(_scores(group))
    # Nearby corner and smile changes can describe the same movement.
    # Prefer the more specific smile only if its own level also changed.
    out = []
    for _, x in sorted(scores, key=lambda p: (p[1]["key"] == "smile", p[0]), reverse=True):
        if any(
            y["direction"] == x["direction"]
            and abs(y["at_ms"] - x["at_ms"]) <= 1000
            and (y["key"] == x["key"] or {y["key"], x["key"]} == {"smile", "corner"})
            for y in out
        ):
            continue
        out.append(x)
    return sorted(out, key=lambda x: x["at_ms"])
