"""Synthetic AU04 traces only. A short visible cue cannot change the personal reference."""

from collections import defaultdict

import pytest

from emotionscope.analysis import gesture_samples
from emotionscope.analysis.response_features import visual
from emotionscope.analysis.response_story import episode
from emotionscope.analysis.responses import _fragment

HIGH = (0.67, 0.82, 0.93, 0.73)
TAIL = "眉间收紧（未见回落）"
FULL = "眉间收紧后回落"


def row(t, topic, **data):
    return {
        "start_ms": t,
        "topic": topic,
        "track_id": "f1",
        "source_track_id": "f9",
        "status": "ok",
        "data": data,
    }


def trace(before=(0.12,) * 8, high=HIGH, after=(0.18, 0.14), step=100):
    return [
        row(i * step, "face.au", values={"AU04": v}, scale="probability")
        for i, v in enumerate((*before, *high, *after))
    ]


def marks(rows, actions=(), end=5000):
    samples = defaultdict(list)
    assert list(gesture_samples.collect(rows, samples)) == rows
    return [r["data"] for r in gesture_samples.derived(samples, 0, end, actions)]


def test_au_only_requires_observed_return_or_explicit_truncation():
    data = trace()
    [m] = marks(data)
    assert m == {"lane": "face", "label": FULL, "start_ms": 800, "at_ms": 1000, "end_ms": 1301}
    for end in (1101, 1200, 1300):
        assert marks(data, end=end) == [{**m, "label": TAIL, "end_ms": 1101}]
    assert not marks(data, end=1000)
    assert len(marks(trace(before=(0.12,) * 23, high=(0.8,) * 9, step=33))) == 1
    assert not marks(trace(before=(0.12,) * 23, high=(0.8,) * 4, step=33))
    assert not marks(trace(step=250))


@pytest.mark.parametrize("scope", [None, "f1"])
def test_cut_can_end_an_observation_but_cannot_supply_the_baseline_or_recovery(scope):
    rows = trace()
    cut = {**row(1200, "system.quality"), "track_id": scope, "reason": "scene_cut"}
    assert marks(rows + [cut])[0]["label"] == TAIL
    assert not marks(rows + [{**cut, "start_ms": 900}])
    assert marks(rows + [{**cut, "track_id": "f3", "start_ms": 900}])[0]["label"] == FULL


def test_display_face_alias_cannot_erase_raw_boundaries_or_failed_samples():
    for field in ({"quality": 0.1}, {"status": "unavailable"}, {"source_track_id": "f7"}):
        rows = trace()
        rows[9].update(field)
        assert not marks(rows)
    rows = trace()
    assert not marks(rows[:9] + rows[10:])
    assert not marks(rows + [{**rows[9], "source_track_id": "f7"}])
    rows[12]["source_track_id"] = rows[13]["source_track_id"] = "f7"
    assert marks(rows)[0]["label"] == TAIL
    for r in rows:
        r["data"]["scale"] = "intensity_0_5"
    assert not marks(rows)


@pytest.mark.parametrize(
    "changes",
    [
        {"before": (0.1,) * 3},
        {"before": (0.7,) * 8},
        {"before": (0.1, 0.5) * 4},
        {"high": (0.95,)},
        {"high": (0.95, 0.92)},
        {"high": (0.64,) * 4},
        {"high": (0.86,) * 12},
        {"after": (0.44,) * 10},
        {"high": (0.95, float("nan"), 0.95, 0.95)},
    ],
)
def test_no_shortcut_for_unstable_reference_single_spike_or_long_hold(changes):
    assert not marks(trace(**changes))


@pytest.mark.parametrize("key", ["yaw_deg", "pitch_deg"])
def test_pose_between_au_packets_can_veto_the_cue(key):
    rows = trace()
    pose = [
        {**row(i, "face.pose", yaw_deg=-8, pitch_deg=5), "source": "mediapipe-1"}
        for i in range(0, 1400, 50)
    ]
    assert marks(rows + pose)[0]["label"] == FULL
    pose[19]["data"][key] += 15
    assert not [m for m in marks(rows + pose) if "眉间" in m["label"]]


def test_available_shape_must_agree_and_a_large_eye_excursion_vetoes_it():
    rows = trace(before=(0.28,) * 8, high=(0.72,) * 4)
    assert not marks(rows)
    shapes = []
    for i in range(14):
        level = 0.33 if 8 <= i < 12 else 0.13
        shapes.append(
            row(i * 100, "face.shape", weights={"browDownLeft": level, "browDownRight": level})
        )
    assert marks(rows + shapes)[0]["label"] == FULL
    shapes[10]["data"]["weights"]["eyeLookInRight"] = 0.58
    assert not marks(rows + shapes)
    for r in shapes:
        r["data"]["weights"] = {"browDownLeft": 0.19, "browDownRight": 0.19}
    assert not marks(trace() + shapes)


def test_same_face_turn_or_nod_suppresses_au_only_cue_but_other_face_does_not():
    for kind in ("turn", "nod"):
        action = {**row(820, "face.action", kind=kind), "end_ms": 900}
        assert not marks(trace(), [action])
        assert marks(trace(), [{**action, "track_id": "f2"}])[0]["label"] == FULL


def test_visible_in_observations_but_never_counted_as_a_personal_departure():
    samples = defaultdict(list)
    rows = trace(before=(0.12,) * 108, after=(0.12,) * 8)
    series = list(visual(gesture_samples.collect(rows, samples), 0, 12000))
    actions = list(gesture_samples.derived(samples, 0, 12000, []))
    window = _fragment(10000, 12000, series, 0)
    result = episode(window, [], series, [], actions, "f1", 0, 0)
    assert result["status"] == "steady" and result["changes"] == []
    assert result["observations"][0]["label"] == FULL
    assert result["observations"][0]["derived"] is True
