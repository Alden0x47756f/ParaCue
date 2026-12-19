"""Causal, person-specific departure model. A score is a ratio to a reference band."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from .response_features import STEP


# Floors in the original model's units. These limit the effect of a flat
# history. They are display operating points, not clinical cutoffs.
@dataclass(frozen=True, slots=True)
class Feature:
    name: str
    unit: str
    floor: float
    lane: str
    scale: float = 1
    one_sided: bool = False


FEATURES = {
    "smile": Feature("笑容", "%", 0.25, "face", 100),
    "brow": Feature("压眉", "%", 0.30, "face", 100),
    "press": Feature("抿唇", "%", 0.27, "face", 100),
    "corner": Feature("嘴角上提", "%", 0.27, "face", 100),
    "geom_corner": Feature("嘴角上提幅度", "%", 0.24, "face", 100),
    "geom_press": Feature("抿唇幅度", "%", 0.24, "face", 100),
    "geom_brow": Feature("压眉幅度", "%", 0.24, "face", 100),
    "happy": Feature("愉快分数", "%", 0.25, "face", 100),
    "negative": Feature("负向表情合计", "%", 0.28, "face", 100),
    "head": Feature("头部转动", "°/秒", 18, "body", one_sided=True),
    "arm": Feature("手臂移动", "肩宽/秒", 0.58, "body", one_sided=True),
    "pitch": Feature("音高", "Hz", 21, "voice"),
    "energy": Feature("音量", "dBFS", 5, "voice"),
    "response": Feature("应答间隔", "ms", 450, "voice"),
    "hold": Feature("近脸动作持续", "秒", 1.50, "body", one_sided=True),
    "fold": Feature("抱臂持续", "秒", 2.0, "body", one_sided=True),
}
CLASSES = {"happy", "negative"}
CHECKS = {"press": "shape_press", "brow": "shape_brow", "corner": "shape_corner"}
WINDOW = 300_000
MIN_SECONDS = 8
MIN_HISTORY = 5


@dataclass(slots=True)
class Ref:
    center: float
    radius: float
    n: int
    basis: str
    samples: list[int]


@dataclass(slots=True)
class Point:
    start: int
    end: int
    raw: str
    key: str
    value: float
    ref: Ref
    ratio: float
    supported: bool | None = None


@dataclass(slots=True)
class Run:
    start: int | None
    peak: Point
    stop: int
    recovery: int | None
    strength: float
    observed_from: int

    @property
    def lane(self):
        return FEATURES[self.peak.key].lane


def _reference(examples, key, basis, *, count=False):
    """Use earlier completed seconds, not the 30Hz face and 4Hz body rates as weights."""
    if len(examples) < (MIN_HISTORY if count else MIN_SECONDS):
        return None
    samples = [v for _, v in examples]
    center = median(samples)
    dev = [abs(v - center) for v in samples]
    floor = 0.24 if key.startswith("shape_") else FEATURES[key].floor
    if key == "pitch":
        floor = max(floor, center * 0.16)
    # 2.5 robust standard deviations, with a nonzero practical effect floor.
    radius = max(floor, 2.5 * 1.4826 * median(dev))
    indices = [i * (len(samples) - 1) // min(5, len(samples) - 1) for i in range(min(6, len(samples)))]
    return Ref(
        center, radius, len(samples), basis.format(len(samples)), [examples[i][0] for i in indices]
    )


def _seconds(series, key):
    parts = defaultdict(list)
    for s in series:
        if key in s.values:
            parts[s.start // 1000].append((s.start, s.values[key]))
    return [(v[0][0], median(x for _, x in v)) for _, v in sorted(parts.items())]


class Reference:
    """The baseline is fixed before the question, including for the entire answer."""

    def __init__(self, series, begin, earliest):
        self.series = [s for s in series if max(earliest, begin - WINDOW) <= s.start and s.end <= begin]
        self.cache = {}
        self.available = defaultdict(int)

    def get(self, sample, key):
        lane = sample.lane
        mouth = sample.mouth if lane == "face" else None
        pose = sample.view if lane == "face" else None
        lookup = (lane, sample.person, key, mouth, pose)
        if lookup not in self.cache:
            own = [
                s
                for s in self.series
                if s.lane == lane and s.person == sample.person and key in s.values
            ]
            same = [
                s
                for s in own
                if (mouth is None or s.mouth == mouth) and (pose is None or s.view == pose)
            ]
            ref = None
            if lane == "face" and (mouth is not None or pose is not None):
                ref = _reference(_seconds(same, key), key, "本人相近口形和视角 {} 秒")
            if ref is None:
                # Restrict voice to the same speaker's independently verified solo cells.
                label = "本人独说 {} 个有效秒" if lane == "voice" else "同一人物 {} 个有效秒"
                seconds = _seconds(own, key)
                if key in FEATURES:
                    self.available[lane] = max(len(seconds), self.available[lane])
                ref = _reference(seconds, key, label)
            self.cache[lookup] = ref
        return self.cache[lookup]

    def support(self, sample, p):
        """Require modest agreement in direction, not a second classification.

        A facial shape is not independent evidence. When it is comparable
        it can veto an AU spike without altering the raw AU or its baseline.
        """
        if p.key == "smile" and abs(p.ratio) >= 1:
            # Deep32 can react to eye closure and articulation. A smile
            # departure needs some mouth movement when both are measurable.
            sign = 1 if p.ratio > 0 else -1
            support = []
            for aux in ("corner", "shape_corner"):
                if aux not in sample.values or not (ref := self.get(sample, aux)):
                    continue
                level = sample.values[aux]
                support.append(sign * (level - ref.center) >= 0.10 and max(level, ref.center) >= 0.24)
            # A small shift around a low personal score is common during
            # speech. Below the same .70 band used by the expression view,
            # require both measurable mouth cues rather than one.
            if not support:
                return None
            if max(p.ref.center, p.value) < 0.70:
                return len(support) == 2 and all(support)
            return any(support)
        key = CHECKS.get(p.key)
        if key not in sample.values or abs(p.ratio) < 1:
            return None
        ref = self.get(sample, key)
        if ref is None:
            return None
        sign = 1 if p.ratio > 0 else -1
        # Use the movement detector's exit band. The two scales are
        # deliberately separate, including their per-person references.
        if sign * (sample.values[key] - ref.center) >= 0.10:
            return True
        if p.key == "corner" and "smile" in sample.values:
            other = self.get(sample, "smile")
            if (
                other is not None
                and sign * (sample.values["smile"] - other.center) >= FEATURES["smile"].floor
            ):
                return True
        return False


def _point(t, u, raw, key, value, ref):
    delta = value - ref.center
    if FEATURES[key].one_sided:
        delta = max(delta, 0.0)
    return Point(t, u, raw, key, value, ref, delta / ref.radius)


def _adjacent(a, b):
    return a.raw == b.raw and a.end == b.start


def _runs(points, lo, hi):
    """Find sustained changes and actual recoveries; never interpolate a missing cell."""
    i = 0
    while i < len(points):
        p = points[i]
        if abs(p.ratio) < 1 or p.supported is False:
            i += 1
            continue
        sign = 1 if p.ratio > 0 else -1
        first = i
        i += 1
        while (
            i < len(points)
            and _adjacent(points[i - 1], points[i])
            and sign * points[i].ratio >= 1
            and points[i].supported is not False
        ):
            i += 1
        if i - first < 2:
            continue
        # Only a full pair starting before the end of this episode counts.
        relevant = [x for x in points[first:i] if x.end > lo and x.start < hi]
        if not relevant:
            continue
        peak = max(relevant, key=lambda x: abs(x.ratio))
        entered = (
            first > 0
            and _adjacent(points[first - 1], p)
            and p.start >= lo
            and points[first - 1].supported is not False
        )
        onset = p.start if entered else None
        recovery = None
        stable = 0
        for j in range(i, len(points)):
            r = points[j]
            if not _adjacent(points[j - 1], r) or abs(r.ratio) >= 1:
                break
            stable = stable + 1 if abs(r.ratio) <= 0.65 else 0
            if stable >= 2:
                recovery = points[j - 1].start
                break
        strength = abs(peak.ratio)
        yield Run(onset, peak, points[i - 1].end, recovery, strength, relevant[0].start)


def _event_change(key, prior, value, start, end, owner, label):
    ref = _reference(prior[-20:], key, label, count=True)
    if ref is None:
        return None
    return _point(start, max(start + 1, end), owner, key, value, ref)


def _body_history(actions, face, lo, hi, earliest, start):
    # Legacy journals contain positive events only. A missing detection is
    # never counted as a zero. Compare duration within a movement family.
    past = defaultdict(list)
    for r in actions:
        if r.get("track_id") != face or r["topic"] != "body.action" or r.get("status", "ok") != "ok":
            continue
        t, u = r["start_ms"], r["end_ms"]
        key = "fold" if r["data"]["kind"] == "arms_folded" else "hold"
        value = (u - t) / 1000
        if earliest <= t < u <= lo:
            past[key].append((t, value))
        elif start <= t < u <= hi and (
            point := _event_change(key, past[key], value, t, u, face, "本人此前同类动作 {} 次")
        ):
            yield point


def _latency(current, pairs, lo, earliest):
    delay = current["gap_ms"]
    if delay is None or delay <= 0:
        return
    who = current["speaker_id"]
    pool = [
        p
        for p in pairs
        if earliest <= p["question_ms"]
        and p["answer_end_ms"] <= lo
        and p["gap_ms"] is not None
        and p["gap_ms"] >= 0
        and p["pair_status"] == current["pair_status"]
        and p["speaker_id"] == who
    ]
    # Check only like-for-like pairings. Never inject a guess into confirmed history.
    past = [(p["question_end_ms"], p["gap_ms"]) for p in pool]
    kind = {"candidate": "候选问答", "confirmed": "确认问答", "exchange": "交接"}[
        current["pair_status"]
    ]
    return _event_change(
        "response",
        past,
        delay,
        current["question_end_ms"],
        current["answer_ms"],
        who,
        "本人此前" + kind + " {} 次",
    )


def describe(point, changed):
    spec = FEATURES[point.key]
    return {
        "lane": spec.lane,
        "key": point.key,
        "name": spec.name,
        "unit": spec.unit,
        "value": round(point.value * spec.scale, 2),
        "baseline": round(point.ref.center * spec.scale, 2),
        "n": point.ref.n,
        "basis": point.ref.basis,
        "at_ms": point.start,
        "start_ms": point.start,
        "end_ms": point.end,
        "samples": point.ref.samples,
        "changed": changed,
        "supported": point.supported,
    }


def compare(series, pairs, actions, window, face, earliest):
    lo, hi = window["from_ms"], window["to_ms"]
    start = window["question_ms"]
    ref = Reference(series, lo, earliest)
    tracks = defaultdict(list)
    speakers = window["speaker_id"]
    used = set()
    for s in series:
        if s.start < lo or s.end > hi:
            continue
        if s.lane == "voice":
            if not speakers or s.person != speakers:
                continue
            if window["pair_status"] != "window" and s.run not in window["answer_ids"]:
                continue
        elif not face or s.person != face:
            continue
        used.add(s.lane)
        for key, value in s.values.items():
            if key in FEATURES and (r := ref.get(s, key)):
                p = _point(s.start, s.end, s.run, key, value, r)
                p.supported = ref.support(s, p)
                tracks[key].append(p)

    extra = []
    if prior := _latency(window, pairs, lo, max(earliest, lo - WINDOW)):
        extra.append(prior)
    if face:
        extra.extend(_body_history(actions, face, lo, hi, max(earliest, lo - WINDOW), start))
    trace = {k: {} for k in ("face", "voice", "body")}
    candidates = []
    typical = {}
    for key, points in tracks.items():
        spec = FEATURES[key]
        candidates.extend(_runs(points, start, hi))
        for p in points:
            if p.start >= start:
                prev = typical.get(key)
                if not prev or abs(p.ratio) > abs(prev.ratio):
                    typical[key] = p
            if key in CLASSES or p.supported is False:
                continue
            item = (p.start, p.end)
            trace[spec.lane][item] = max(trace[spec.lane].get(item, 0), abs(p.ratio))
    for p in extra:
        spec = FEATURES[p.key]
        typical[p.key] = p
        trace[spec.lane][p.start, p.end] = abs(p.ratio)
        if abs(p.ratio) >= 1:
            candidates.append(Run(p.start, p, p.end, None, abs(p.ratio), p.start))

    # Changes in class scores alone are common on speaking mouths. Keep
    # them as readings, but require a concurrent direct measurement to flag.
    def near(a, b):
        return a.observed_from <= b.stop + STEP and b.observed_from <= a.stop + STEP

    direct = [c for c in candidates if c.peak.key not in CLASSES]
    candidates = [
        c
        for c in candidates
        if c.peak.key not in CLASSES or any(near(c, d) and d.lane == "face" for d in direct)
    ]

    def rank(c):
        return (
            c.peak.key not in CLASSES,
            c.start is not None,
            min(3, c.strength),
            c.stop - c.peak.start,
        )

    candidates.sort(key=rank, reverse=True)
    winners = {}
    for c in candidates:
        winners.setdefault(c.peak.key, c)
    leader = next(iter(winners.values()), None)
    joint = []
    if leader:
        joint = [leader]
        for c in candidates:
            if c.lane not in {v.lane for v in joint} and near(c, leader):
                joint.append(c)
    joint_keys = {v.peak.key for v in joint}
    ordered = joint + [c for key, c in winners.items() if key not in joint_keys]
    deviations = [describe(c.peak, True) for c in ordered]
    deviations.extend(describe(v, False) for k, v in typical.items() if k not in winners)
    lines = {
        lane: [
            {"start_ms": t, "end_ms": u, "ratio": round(min(3, r), 3)}
            for (t, u), r in sorted(points.items())
        ]
        for lane, points in trace.items()
    }
    status = "change" if leader else "steady" if deviations else "warming" if used else "missing"
    changes = [
        {
            "key": c.peak.key,
            "lane": c.lane,
            "start_ms": c.observed_from,
            "end_ms": c.stop,
            "at_ms": c.peak.start,
            "onset_ms": c.start,
            "recovery_ms": c.recovery,
            "name": FEATURES[c.peak.key].name,
            "direction": 1 if c.peak.ratio > 0 else -1,
        }
        for c in sorted(direct, key=lambda c: c.observed_from)
    ]
    return {
        "status": status,
        "onset_ms": leader.start if leader else None,
        "changes": changes,
        "available": dict(ref.available) if status == "warming" else {},
        "peak_ms": leader.peak.start if leader else None,
        "recovery_ms": leader.recovery if leader else None,
        "lanes": [r.lane for r in joint],
        "deviations": deviations,
        "series": lines,
    }
