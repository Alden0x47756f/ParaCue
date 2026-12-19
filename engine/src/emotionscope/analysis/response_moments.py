"""Turn model suggestions into observable, owner-specific movements for review."""

from __future__ import annotations

from .forecast import compare, solo_comparison
from .response_model import FEATURES

_MOVEMENTS = {
    "corner": ("嘴角上扬", "嘴角回落"),
    "brow": ("眉头收紧", "眉头舒展"),
    "press": ("双唇抿紧", "双唇放松"),
    "energy": ("音量增大", "音量减小"),
}


def movement(owner, key, t, sign):
    """Do not send internal prediction bands, scores or evidence weights to the UI."""
    return {
        "owner": owner,
        "lane": FEATURES[key].lane,
        "key": key,
        "direction": sign,
        "at_ms": t,
        "start_ms": t - 1000,
        "end_ms": t + 1000,
        "label": _MOVEMENTS[key][sign < 0],
    }


def confirmed(values, floor, sign):
    """An unexpected level alone need not be a change. Check the preceding second too."""
    if any(v is None for v in values):
        return False
    a, b, c, d = values
    before = (a + b) * 0.5
    return (
        sign * ((c + d) * 0.5 - before) >= floor and min(sign * (c - before), sign * (d - before)) > 0
    )


def collect(series, cuts, lo, hi, face=None):
    """Use only flags from the frozen causal replay. Keep the original episodes intact."""
    if not isinstance(series, list):
        series = list(series)
    suggested = compare(series, cuts, lo, hi, face)["faces"]
    by_time = {
        (s.person, s.start): s.values
        for s in series
        if s.lane == "face" and s.person in suggested and s.forecastable
    }
    moments = []
    for owner, channels in suggested.items():
        for key, points in channels.items():
            for t, _, _, estimate, _, actual, flag in points:
                if not flag:
                    continue
                sign = 1 if actual > estimate else -1
                values = [by_time.get((owner, u), {}).get(key) for u in range(t - 1000, t + 1000, 500)]
                if confirmed(values, FEATURES[key].floor, sign):
                    moments.append(movement(owner, key, t, sign))
    for owner, point, values in solo_comparison(series, cuts, lo, hi):
        t, _, _, estimate, _, actual, flag = point
        sign = 1 if actual > estimate else -1
        if flag and confirmed(values, FEATURES["energy"].floor, sign):
            moments.append(movement(owner, "energy", t, sign))
    return sorted(moments, key=lambda c: c["at_ms"])
