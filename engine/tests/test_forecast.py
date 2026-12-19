"""Check the shipped weights, time boundaries and visible per-person predictions."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from emotionscope.analysis import forecast
from emotionscope.analysis.response_features import Sample, visual


def stream(count=240, event=8000, *, face="f1", run="r1"):
    for i in range(count):
        t = i * 500
        value = 0.9 if event <= t < event + 1000 else 0.1
        yield Sample(t, t + 500, face, run, "face", {"corner": value})


def read(series, lo=0, hi=120000, **kwargs):
    page = forecast.compare(series, kwargs.pop("cuts", []), lo, hi, **kwargs)
    return page["faces"].get("f1", {}).get("corner", [])


def test_weight_checks_timestamp_and_actual_are_not_features():
    assert forecast.weights() is not None
    assert not read(stream(17))
    first = read(stream(18))
    assert len(first) == 1
    assert first[0][:2] == [8000, 8]
    assert first[0][5:] == [90, True]
    assert read(stream(20), hi=8999) == []
    assert read(stream(20), hi=9000) == first
    # Replace both future measurements and later history. Only y and the highlight change.
    control = read(stream(240, event=83000))
    assert first[0][:5] == control[0][:5]
    assert control[0][5:] == [10, False]
    assert all(0 <= p[2] <= p[3] <= p[4] <= 100 for p in control)
    assert control[-1][1] == 90
    assert read(stream())[: len(read(stream(40)))] == read(stream(40))


def test_prediction_lanes_are_separate_and_no_support_is_borrowed():
    rows = list(stream(18))
    other = list(stream(18, event=0, face="f2"))
    rows[12] = replace(rows[12], lane="body")
    assert not read(rows + other)
    data = forecast.compare(rows + other, [], 0, 9000)
    assert list(data["faces"]) == ["f2"]
    assert not forecast.compare(rows + other, [], 0, 9000, "f1")["faces"]
    assert not read([replace(v, lane="voice") for v in other])
    assert not read([replace(v, person="") for v in stream(18)])


def test_cuts_raw_track_changes_gaps_and_ambiguous_cells():
    rows = list(stream(40))
    for stamp in (8000, 8225, 8500):
        after = read(rows, cuts=[stamp])
        assert min(p[0] for p in after) == ((stamp + 499) // 500) * 500 + 8000
    switched = [replace(s, run="r2") if s.start >= 8000 else s for s in rows]
    # A recognized returning face has personal history, but must first settle in.
    assert read(switched)[0][:2] == [9000, 9]
    assert read(rows[:16] + rows[17:])[0][:2] == [9500, 9]
    assert not read([*rows[:18], replace(rows[16], run="r2")])
    assert not read([*stream(16), *stream(2, run="r2")])
    assert not read(
        [
            replace(s, start=s.start + 100000, end=s.end + 100000) if s.start >= 7000 else s
            for s in rows[:18]
        ]
    )


def test_two_halves_must_agree_and_geometry_can_veto():
    rows = list(stream(18))
    original = read(rows)[0]
    rows[17] = replace(rows[17], values={"corner": 0.0})
    assert not read(rows)[0][6]
    opposed = [
        replace(s, values={**s.values, "shape_corner": 1 - s.values["corner"]}) for s in stream(18)
    ]
    assert read(opposed)[0] == [*original[:6], False]


def test_cooldown_on_any_trigger_is_independent_of_page_start(monkeypatch):
    # Construct consecutive raw triggers around a page boundary. Suppressing
    # an intermediate candidate must still extend this burst on either page.
    def predict(x, last, floor, w):
        return np.tile([0.0, 0.05, 0.11], (len(x), 1))

    monkeypatch.setattr(forecast, "_predict", predict)
    rows = [replace(s, values={"corner": 0.8 if 95000 <= s.start < 110000 else 0.05}) for s in stream()]
    whole = read(rows)
    assert [p[0] for p in whole if p[6]] == [95000]
    for boundary in (95000, 97200, 97500, 98000, 100000, 114000):
        assert read(rows, lo=boundary) == [p for p in whole if p[0] >= boundary]


def test_observations_need_a_visible_change_in_the_same_direction():
    from emotionscope.analysis.response_moments import confirmed

    assert confirmed([0.2, 0.2, 0.6, 0.8], 0.27, 1)
    assert confirmed([0.6, 0.8, 0.2, 0.2], 0.27, -1)
    assert not confirmed([0.7, 0.7, 0.7, 0.7], 0.27, 1)
    assert not confirmed([0.2, 0.2, 0.9, 0.1], 0.27, 1)
    assert not confirmed([0.2, 0.2, 0.6, 0.8], 0.27, -1)
    assert not confirmed([0.2, None, 0.6, 0.8], 0.27, 1)


def test_real_clock_and_scale_govern_only_the_learned_comparison():
    def make(offsets=(0, 250), scale="probability"):
        for t in range(0, 9000, 500):
            for offset in offsets if t == 8000 else (0, 250):
                yield {
                    "topic": "face.au",
                    "start_ms": t + offset,
                    "status": "ok",
                    "track_id": "f1",
                    "data": {"scale": scale, "values": {"AU12": 0.1}},
                }

    assert read(visual(make(), 0, 9000))
    for bad in (make((15, 265)), make((0, 270)), make((0, 0)), make(scale="intensity_0_5")):
        old = list(visual(bad, 0, 9000))
        assert len(old) == 18 and all(s.values.get("corner") == 0.1 for s in old)
        assert not read(old)


def test_solo_clock_history_and_gain_invariance():
    def voice(offset=0, hot=True):
        for t in range(0, 9000, 500):
            db = (-10 if t >= 8000 and hot else -34) + offset
            yield Sample(t, t + 500, "s1", "t1", "voice", {"energy": -28}, solo=(0, 9000, db))

    def results(samples, cuts=()):
        return [p for _, p, _ in forecast.solo_comparison(samples, cuts, 0, 9000)]

    (p,) = results(voice())
    (q,) = results(voice(3))
    assert p[:2] == [8000, 8] and p[-2:] == [-10, True]
    np.testing.assert_allclose(np.subtract(q[2:6], p[2:6]), 3, atol=0.0001)
    assert results(voice(hot=False))[0][:5] == p[:5]
    assert not results(voice(), [8000])
    first = list(voice())
    for patch in ({"person": "s2"}, {"run": "t2"}, {"solo": None}, {"solo": (8000, 9000, -10)}):
        assert not results([*first[:-1], replace(first[-1], **patch)])
    assert not results([*first, first[-1]])


def test_missing_voice_weights_do_not_suppress_visual_predictions(tmp_path, monkeypatch):
    monkeypatch.setattr(forecast, "VOICE_CHECKPOINT", tmp_path / "bad.safetensors")
    forecast.weights.cache_clear()
    try:
        assert forecast.weights(voice=True) is None
        assert read(stream(18))[0][6]
    finally:
        forecast.weights.cache_clear()


@pytest.mark.parametrize("missing", [True, False])
def test_damaged_or_missing_checkpoint_disables_prediction_only(tmp_path, monkeypatch, missing):
    file = tmp_path / "bad.safetensors"
    if not missing:
        file.write_bytes(b"corrupt")
    monkeypatch.setattr(forecast, "CHECKPOINT", file)
    forecast.weights.cache_clear()
    try:
        assert forecast.compare(stream(), [], 0, 10000) == {
            "model": forecast.MODEL,
            "status": "unavailable",
            "faces": {},
        }
    finally:
        forecast.weights.cache_clear()
