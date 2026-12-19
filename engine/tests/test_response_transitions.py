"""Independent local turns must never become a second personal alert."""

from dataclasses import replace

import pytest

from emotionscope.analysis.response_features import Sample
from emotionscope.analysis.response_model import compare
from emotionscope.analysis.response_story import episode
from emotionscope.analysis.transitions import within


def samples(values, lane="face", person="f1", run="raw"):
    return [Sample(500 * i, 500 * (i + 1), person, run, lane, v) for i, v in enumerate(values)]


def turn(**extra):
    return dict(
        {
            "from_ms": 0,
            "to_ms": 2000,
            "question_ms": 0,
            "question_end_ms": 0,
            "answer_ms": 0,
            "answer_end_ms": 2000,
            "answer_ids": ["raw"],
            "speaker_id": "s1",
            "pair_status": "candidate",
            "segment_id": 1,
            "gap_ms": None,
        },
        **extra,
    )


def smile_drop():
    on = {"smile": 0.90, "corner": 0.85, "brow": 0.05, "shape_brow": 0.05, "shape_corner": 0.8}
    off = {"smile": 0.15, "corner": 0.10, "brow": 0.76, "shape_brow": 0.61, "shape_corner": 0.15}
    return samples([on, on, off, off])


def test_visible_reaction_without_history_is_not_a_personal_anomaly():
    data = episode(turn(), [], smile_drop(), [], [], "f1", 0, 1)
    assert data["status"] == "warming" and data["peak_ms"] is None
    assert sorted((m["label"], m["at_ms"]) for m in data["transitions"]) == [
        ("压眉加深", 1000),
        ("笑容减弱", 1000),
    ]
    assert data["changes"] == []


@pytest.mark.parametrize("change", ["raw", "time", "person", "tail", "lead", "answer", "newturn"])
def test_lookback_cannot_span_a_real_boundary_or_use_a_future_cell(change):
    stream = smile_drop()
    extra = {}
    if change == "raw":
        stream[0].run = "first"
    if change == "time":
        stream[0].end -= 1
    if change == "person":
        stream[2].person = "f2"
    if change == "tail":
        extra["to_ms"] = 1999
    if change == "lead":
        extra["from_ms"] = 1
    if change == "answer":
        extra["question_ms"] = 1001
    if change == "newturn":
        stream[2].run = stream[3].run = "other"
    assert not within(stream, turn(**extra), "f1")


@pytest.mark.parametrize(
    "v",
    [
        [100, 100, 185, 100],
        [125, 95, 120, 125],
        [100, 100, 250, 261],
    ],
)
def test_one_bad_pitch_frame_or_large_octave_jump_is_not_a_new_intonation(v):
    voice = samples([{"pitch": n} for n in v], "voice", "s1")
    assert not within(voice, turn(), "f1")


def test_voice_and_arm_have_separate_units_and_ownership():
    voice = samples([{"pitch": v} for v in (120, 125, 156, 164)], "voice", "s1")
    arm = samples([{"arm": v} for v in (0.19, 0.18, 1.5, 1.8)], "body", "f1")
    both = within(voice + arm, turn(), "f1")
    assert {m["key"]: m["unit"] for m in both} == {"pitch": "Hz", "arm": "肩宽/秒"}
    assert not within(voice + arm, turn(speaker_id="s2"), "f2")
    assert not within(voice, turn(answer_ids=["another"]), "f1")
    assert within(voice, turn(pair_status="window", answer_ids=[]), None)[0]["at_ms"] == 1000


def test_flat_mouth_does_not_convert_eye_or_voice_movement_to_a_smile():
    data = samples(
        [{"smile": v, "corner": 0.10, "shape_corner": 0.11} for v in [0.15, 0.1, 0.89, 0.97]]
    )
    assert not within(data, turn(), "f1")
    history = [replace(data[0], start=i * 500, end=(i + 1) * 500) for i in range(-32, 0)]
    out = compare(history + data, [], [], turn(), "f1", -16000)
    assert out["status"] == "steady"
    assert next(r for r in out["deviations"] if r["key"] == "smile")["supported"] is False


def test_short_clear_smile_is_visible_without_borrowing_the_next_shot():
    data = samples([{"smile": 0.94, "corner": 0.8, "shape_corner": 0.82}])
    out = episode(turn(to_ms=850), [], data, [], [], "f1", 0, 1)
    assert out["changes"] == []
    assert [o["label"] for o in out["observations"]] == ["短时笑容 0.5 秒"]


def test_nearby_gesture_and_smile_can_support_a_reading_but_never_count_twice():
    stream = smile_drop()
    history = [replace(stream[-1], start=i * 500, end=(i + 1) * 500) for i in range(-30, 0)]
    out = episode(turn(), [], history + stream, [], [], "f1", -15000, 1)
    assert out["lanes"] == ["face"]
    assert "眉间" in out["meaning"]
    assert "回到" in out["meaning"]
