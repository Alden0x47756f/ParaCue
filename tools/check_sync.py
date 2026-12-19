"""Measure source timing without consulting an external clock."""

from pathlib import Path
import json
import numpy as np
from emotionscope.sources.file import inspect_file, decode, locate

base = Path(__file__).resolve().parents[1]
path = base / ".dev/samples/vfr-600.mkv"
meta = inspect_file(path)
visual = []
pings = []
times = []
for item in decode(path, meta, ["audio", "visual"], hz="native", max_edge=0):
    if item.kind == "visual":
        times.append(item.ms)
        if item.value.mean() > 212 and (not visual or item.ms - visual[-1] >= 500):
            visual.append(item.ms)
    else:
        indices = np.flatnonzero(np.abs(item.value) > 0.25)
        if len(indices):
            at = item.us / 1000 + indices[0] / 16
            if not pings or at - pings[-1] > 500:
                pings.append(at)
assert len(visual) == len(pings) == 300, (len(visual), len(pings))
errors = np.abs(np.array(visual) - pings)
seeks = [abs(t - locate(path, meta, t).ms) for t in visual[::7]]
result = dict(
    duration_ms=meta["duration_ms"],
    samples=len(times),
    flashes=len(visual),
    pulses=len(pings),
    intervals_ms=sorted(set(map(int, np.diff(times)))),
    p95_sync_ms=float(np.percentile(errors, 95)),
    max_sync_ms=float(max(errors)),
    seek_tests=len(seeks),
    max_seek_ms=max(seeks),
)
print(result)
assert result["p95_sync_ms"] <= 80 and result["max_seek_ms"] == 0
(base / "benchmarks/pts-vfr.json").write_text(
    json.dumps(result, indent=2) + "\n", encoding="utf8"
)
