from pathlib import Path
from fractions import Fraction
import subprocess
import sys

import numpy as np
import pytest
from emotionscope.sources.file import decode, inspect_file, locate
from emotionscope.core.clock import pts_us, Sampler
from emotionscope.contracts import ServiceError

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def media():
    subprocess.run([sys.executable, str(ROOT / "tools/samples.py")], check=True)
    return ROOT / ".dev/samples"


def test_time_math():
    assert pts_us(90077, Fraction(1, 90000)) == 1000856
    for rate in (24, 30, 60):
        s = Sampler(rate)
        times = [round(1000 * i / rate) * 1000 for i in range(rate * 100)]
        assert sum(s.due(t) for t in times for _ in range(2)) == len(times)
    assert not Sampler(10, 10000).due(9000)


def test_only_selected_tracks(media):
    silent = media / "silent.mp4"
    assert inspect_file(silent)["channels"] == ["visual"]
    with pytest.raises(ServiceError):
        list(decode(silent, inspect_file(silent), ["audio"]))
    path = media / "two-tracks.mp4"
    details = inspect_file(path)
    assert len(details["audio_tracks"]) == 2
    for channel in ("audio", "visual"):
        samples = list(decode(path, details, [channel], track=1, start=260, end=1100))
        assert {x.kind for x in samples} == {channel}
        assert all(260000 <= s.us < 1100000 for s in samples)
        if channel == "audio":
            pcm = np.concatenate([s.value for s in samples])
            assert abs(np.argmax(np.abs(np.fft.rfft(pcm))) * 16000 / len(pcm) - 320) < 1


def test_track_offset(media):
    f = media / "offset.mkv"
    info = inspect_file(f)
    assert info["audio_tracks"][0]["offset_ms"] == 375
    a = next(decode(f, info, ["audio"]))
    assert a.ms == 375


def test_vfr_locate(media):
    f = media / "vfr-12.mkv"
    info = inspect_file(f)
    all_ms = [x.ms for x in decode(f, info, ["visual"], hz="native")]
    assert len(set(np.diff(all_ms))) >= 3
    for k in [0, 1, 5, 17, 81, len(all_ms) - 2]:
        assert locate(f, info, all_ms[k]).ms == all_ms[k]
        assert locate(f, info, all_ms[k], 1).ms == all_ms[k + 1]
        assert locate(f, info, all_ms[k], -1).ms == all_ms[max(0, k - 1)]
