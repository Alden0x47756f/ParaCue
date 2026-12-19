"""Synthetic traces only. The interview is a development example, not a test set."""

from copy import deepcopy

import pytest

from emotionscope.analysis.brief_gestures import detect

LIFT = "抬眉后回落"
DIP = "低头后抬回"
WAVE = (0, 0, 0.1, 0.6, 0.9, 1, 0.8, 0.4, 0.1, 0, 0)


def trace(kind, values=WAVE, step=100, start=1000, face="f1", track="f9"):
    result = []
    for i, v in enumerate(values):
        if kind == LIFT:
            data = {"au01": 0.08 + 0.84 * v, "au02": 0.05 + 0.59 * v}
        else:
            data = {"pitch": 11 + 7 * v, "yaw": -3 + 4 * v}
        result.append((start + i * step, face, track, data))
    return result


def run(items, lo=0, hi=5000, actions=(), face="f1"):
    return detect(items, face, lo, hi, actions)


@pytest.mark.parametrize("kind", [LIFT, DIP])
def test_complete_short_motion_is_a_local_observation_only(kind):
    rows = trace(kind)
    original = deepcopy(rows)
    [item] = run(rows)
    assert set(item) == {"label", "lane", "start_ms", "at_ms", "end_ms"}
    assert item["label"] == kind and item["lane"] == "face"
    assert 1000 <= item["start_ms"] < item["at_ms"] == 1500 < item["end_ms"] <= 2001
    assert original == rows
    assert not run(rows, face=None)
    assert not run(rows, face="f7")
    assert not run([])


@pytest.mark.parametrize("kind", [LIFT, DIP])
def test_no_future_or_previous_samples_outside_half_open_view(kind):
    rows = trace(kind)
    assert not run(rows, hi=1700)
    assert not run(rows, lo=1400)
    assert not run(rows, lo=1000, hi=1000)
    assert not run(rows, lo=2000, hi=1000)
    [item] = run(rows, lo=1000, hi=2000)
    assert 1000 <= item["start_ms"] < item["end_ms"] <= 2000


@pytest.mark.parametrize("kind", [LIFT, DIP])
@pytest.mark.parametrize("scope", [None, "f1"])
def test_quality_interruptions_at_the_peak_win_independent_of_row_order(kind, scope):
    rows = trace(kind)
    marker = (1500, scope, None, {})
    for position in (5, 6):
        assert not run(rows[:position] + [marker] + rows[position:])
    assert len(run(rows[:5] + [(1500, "f2", None, {})] + rows[5:])) == 1
    # An interruption starts a new segment; a good sample at that same time
    # belongs to the new segment regardless of whether it came before the marker.
    assert len(run([rows[0], (1000, scope, None, {}), *rows[1:]])) == 1


@pytest.mark.parametrize("kind", [LIFT, DIP])
def test_lost_frame_large_gap_track_change_and_ambiguous_frame_break_continuity(kind):
    rows = trace(kind)
    assert not run(rows[:5] + rows[6:])
    assert not run(rows[:5] + [(t + 500, f, k, d) for t, f, k, d in rows[5:]])
    assert not run(rows[:5] + [(t, f, "f88", d) for t, f, _, d in rows[5:]])
    assert not run(rows[:5] + [(1500, "f1", "f10", rows[5][3])] + rows[5:])
    assert not run(rows[:5] + [(1500, "f1", None, {})] + rows[6:])
    other = trace(kind, face="f2", track="f2")
    assert len(run(sorted(rows + other, key=lambda row: row[0]))) == 1


@pytest.mark.parametrize("kind", [LIFT, DIP])
@pytest.mark.parametrize(
    "wave",
    [
        [1.0] * 11,
        [0] * 5 + [1] + [0] * 5,
        [v * 0.3 for v in WAVE],
        [min(i / 6, 1.0) for i in range(11)],
        [1 - v for v in WAVE],
        [0.0, 0.0, 0.5] + [1.0] * 16 + [0.4, 0.0, 0.0],
    ],
)
def test_no_constant_pose_spike_small_drift_unfinished_motion_or_long_hold(kind, wave):
    assert not run(trace(kind, wave))


def test_raising_one_brow_unit_or_a_missing_second_unit_is_not_enough():
    for missing in ("au01", "au02"):
        rows = trace(LIFT)
        for _, _, _, d in rows:
            d.pop(missing)
        assert not run(rows)
        for _, _, _, d in rows:
            d[missing] = 0.8
        assert not run(rows)


def test_pitch_without_raise_afterwards_or_during_strong_rotation_is_not_a_dip():
    assert not run(trace(DIP, [0, 0, 0.2, 0.7, 1, 1, 0.9, 0.85, 0.8, 0.7, 0.7]))
    for angles in ([v * 34 for v in WAVE], [64.0] * 11):
        rows = trace(DIP)
        for row, angle in zip(rows, angles, strict=True):
            row[3]["yaw"] = angle
        assert not run(rows)


@pytest.mark.parametrize("kind,field", [(DIP, "pitch"), (LIFT, "au01"), (LIFT, "au02")])
def test_invalid_values_do_not_join_the_two_halves(kind, field):
    for bad in (float("nan"), float("inf"), None, "bad"):
        rows = trace(kind)
        rows[5][3][field] = bad
        assert not run(rows)


def test_au_and_pose_can_arrive_independently_on_same_frame_with_no_double_count():
    brow = trace(LIFT)
    pose = trace(DIP)
    combined = sorted(brow + pose + brow, key=lambda r: r[0])
    assert {p["label"] for p in run(combined)} == {LIFT, DIP}
    assert len(run(combined)) == 2
    assert run(combined) == run(sorted(pose + brow, key=lambda r: r[0]))


@pytest.mark.parametrize("kind,action", [(LIFT, "brow_raise"), (DIP, "nod")])
def test_existing_same_part_action_takes_precedence_only_for_the_same_face_and_interval(kind, action):
    source = {
        "topic": "face.action",
        "status": "ok",
        "track_id": "f1",
        "start_ms": 1450,
        "end_ms": 1680,
        "data": {"kind": action},
    }
    rows = trace(kind)
    assert not run(rows, actions=[source])
    for edit in (
        {"track_id": "f2"},
        {"topic": "body.action"},
        {"data": {"kind": "turn"}},
        {"status": "gap"},
        {"start_ms": 2100, "end_ms": 2350},
    ):
        assert len(run(rows, actions=[{**source, **edit}])) == 1


@pytest.mark.parametrize("kind", [LIFT, DIP])
def test_separated_cycles_are_not_collapsed_and_nearby_peaks_are_not_duplicated(kind):
    rows = trace(kind, [0, 0, 0.2, 0.85, 1, 0.88, 0.95, 0.75, 0.1, 0, 0])
    assert len(run(rows)) == 1
    assert len(run(rows + trace(kind, start=3000))) == 2


def test_nominal_30_hz_pose_and_10_hz_units_share_clock_without_resampling():
    samples = []
    for i in range(31):
        t = 1000 + round(i * 1000 / 30)
        amount = max(0, 1 - abs(i - 15) / 12)
        samples.append((t, "f1", "f4", {"pitch": 12 + 9 * amount, "yaw": -4 + 3 * amount}))
        if i % 3 == 0:
            samples.append((t, "f1", "f4", {"au01": 0.1 + 0.8 * amount, "au02": 0.01 + 0.7 * amount}))
    assert {p["label"] for p in run(samples)} == {LIFT, DIP}
    without_au = [p for p in samples if p[0] != 1500 or "pitch" in p[3]]
    assert [p["label"] for p in run(without_au)] == [DIP]
    without_pose = [p for p in samples if p[0] != 1500 or "pitch" not in p[3]]
    assert [p["label"] for p in run(without_pose)] == [LIFT]


def test_low_pair_bounded_in_actual_media_time_not_number_of_frames():
    rows = trace(LIFT, [0, 0.05, 0.66, 0.8, 0.86, 0.92, 0.95, 1, 0.93, 0.65, 0.35, 0.08, 0])
    assert len(run(rows)) == 1
    # The first low endpoint is 701 ms before the peak. No interpolation.
    t, face, track, d = rows[0]
    assert not run([(t - 1, face, track, d), *rows[1:]])
