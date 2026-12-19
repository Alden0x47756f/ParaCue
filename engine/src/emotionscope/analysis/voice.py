"""Voice measurements are made before display decimation. All durations are source time."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import defaultdict, deque
from statistics import median

VERSION = "voice-1"
LIMITS = {"pitch": 15, "energy": 3, "rate": 0.5, "response": 250}


def weighted_median(points):
    """Even, equally spaced samples give the usual average of the two middle values."""
    items = sorted((v, b - a) for a, b, v in points)
    total = sum(w for _, w in items)
    count = 0
    for i, (v, w) in enumerate(items):
        count += w
        if count * 2 >= total:
            return v if count * 2 > total else (v + items[i + 1][0]) / 2
    raise ValueError("empty measurement")


def contour(points, key):
    # Compare voiced samples near both ends. Isolated spikes, very short words
    # and octave jumps are poor navigation targets.
    if not points:
        return None
    span = points[-1][1] - points[0][0]
    width = min(850, span // 2)
    first = [p for p in points if p[1] <= points[0][0] + width]
    last = [p for p in points if p[0] >= points[-1][1] - width]
    if any(sum(b - a for a, b, _ in window) < 350 for window in (first, last)):
        return None
    v, w = weighted_median(first), weighted_median(last)
    if key == "pitch":
        if abs(w - v) < max(18, v * 0.12) or max(v, w) > min(v, w) * 1.85:
            return None
    elif abs(w - v) < 4:
        return None
    return {"key": key, "from": v, "to": w, "start_ms": first[0][0], "at_ms": last[0][0]}


class Samples:
    """One stream per physical segment. Audio blocks are keyed by their 32 ms source stamps."""

    def __init__(self):
        self.blocks = {}
        self.times = []
        self.unsorted = False

    def put(self, row):
        t = row["start_ms"]
        if t not in self.blocks:
            self.blocks[t] = [None, None]
            if self.times and self.times[-1] > t:
                self.unsorted = True
            self.times.append(t)
        slot = int(row["topic"] == "audio.prosody")
        last = self.blocks[t][slot]
        if last and last[0] >= row["rev"]:
            return
        data = row["data"] if row["status"] == "ok" else {}
        self.blocks[t][slot] = (
            row["rev"],
            row["end_ms"],
            (data.get("f0_hz"), data.get("rms_dbfs")) if slot else data.get("speech"),
        )

    def measure(self, item, spans, solo, mixed):
        """Unsegmented older audio may show a track contour, never a personal baseline."""
        if self.unsorted:
            self.times.sort()
            self.unsorted = False
        pitch, energy, voiced = [], [], []
        target = sum(b - a for a, b in spans)
        for a, b in spans:
            left = max(0, bisect_left(self.times, a) - 1)
            for t in self.times[left : bisect_left(self.times, b)]:
                vad, block = self.blocks[t]
                if not vad or not vad[2]:
                    continue
                lo, hi = max(t, a), min(vad[1], b)
                if hi <= lo:
                    continue
                voiced.append((lo, hi))
                if not block:
                    continue
                hi = min(hi, block[1])
                hz, db = block[2]
                if hi > lo:
                    if hz is not None and hz > 0:
                        pitch.append((lo, hi, hz))
                    if db is not None:
                        energy.append((lo, hi, db))

        metrics = item["metrics"]
        if not voiced or target <= 0:
            return
        item["speech_ms"] = [voiced[0][0], voiced[-1][1]]
        if mixed:
            return
        if motion := contour(pitch, "pitch") or contour(energy, "energy"):
            item["contour"] = motion
        for key, samples in (("pitch", pitch), ("energy", energy)):
            valid = sum(b - a for a, b, _ in samples)
            if valid < 500:
                continue
            metrics[key] = dict(
                value=weighted_median(samples), valid_ms=valid, coverage=valid / target, personal=solo
            )
        text = item["text"]
        count = len(re.findall(r"[\u3400-\u9fff]", text))
        duration = item["end_ms"] - item["start_ms"]
        if (
            count >= 4
            and duration >= 1000
            and not re.search(r"[a-zA-Z\d]", text)
            and not re.search(r"[^\u3400-\u9fff\s，。！？、；：…“”’‘—,.!?：()（）\-]", text)
        ):
            metrics["rate"] = dict(
                value=count * 1000 / duration,
                count=count,
                valid_ms=duration,
                coverage=sum(b - a for a, b in voiced) / duration,
                personal=solo,
            )


class History:
    """Use only completed earlier turns of this speaker within the same segment."""

    def __init__(self):
        self.past = defaultdict(lambda: deque(maxlen=20))

    def compare(self, item):
        who, start = item["speaker_id"], item["start_ms"]
        for key, m in item["metrics"].items():
            m.update(n=0, status="unavailable")
            if not who or not m["personal"]:
                continue
            if m["coverage"] < 0.70:
                m["status"] = "insufficient_coverage"
                continue
            history = self.past[who, key]
            while history and history[0][1] < start - 300_000:
                history.popleft()
            recent = [row for row in history if row[1] <= start]
            m.update(n=len(recent), status="warming_up", sample_ids=[row[0] for row in recent])
            if len(recent) >= 5 and (key == "response" or sum(row[3] for row in recent) >= 20_000):
                values = [row[2] for row in recent]
                center = median(values)
                mad = median(abs(v - center) for v in values)
                delta = m["value"] - center
                z = delta / (1.4826 * mad) if mad > LIMITS[key] / 20 else None
                m.update(
                    status="ok" if z is not None else "flat_reference",
                    center=center,
                    mad=mad,
                    delta=delta,
                    robust_z=z,
                    changed=z is not None and abs(z) >= 2 and abs(delta) >= LIMITS[key],
                )
                if key != "energy" and center >= {"pitch": 30, "response": 100, "rate": 0.5}[key]:
                    m["delta_pct"] = 100 * delta / center
            if (not history or history[-1][1] <= start) and (
                key != "response" or item["pair_status"] == "confirmed"
            ):
                history.append((item["id"], item["end_ms"], m["value"], m["valid_ms"]))
