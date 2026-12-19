"""Synthetic observations only. Do not instantiate a visual pipeline."""

import pytest

from emotionscope.views import Expressions, Projection, Trend


def sample(t, happy=None, track="f1", seg=0, temporal=True, reason="face_lost", quality=1):
    scores = {"happy": happy, "neutral": 1 - happy} if happy is not None else None
    data = {"scores": scores}
    if temporal and scores:
        data["temporal"] = {"scores": scores}
    return {
        "topic": "face.expression",
        "start_ms": t,
        "end_ms": t + 1,
        "track_id": track,
        "segment_id": seg,
        "status": "ok" if scores else "unavailable",
        "data": data,
        "reason": None if scores else reason,
        "quality": quality,
        "event_id": str(t),
        "rev": 0,
    }


def test_lost_for_66_ms_only_fills_when_same_face_is_back():
    c = Expressions()
    c.sample(sample(22222, 0.721))
    c.sample(sample(22256))
    assert c.trend.distribution(22000, 22300, 99)[-1][2] is None
    c.sample(sample(22322, 0.092, temporal=False))
    c.sample(sample(22422, 0.248, temporal=False))
    c.sample(sample(22522, 0.062))
    rows = c.trend.distribution(22000, 23000, 99)
    assert [row[6] for row in rows] == [False, True, False, False, False]
    assert rows[0][2][1] > rows[1][2][1] > rows[2][2][1] > 0.5
    assert len({row[5] for row in rows}) == 1
    assert all(sum(row[2]) == pytest.approx(1.0, abs=1e-5) for row in rows)
    assert c.distribution(22000, 23000, 99)[1][2] is None
    assert c.distribution(22000, 23000, 99)[-1][2][1] == 0.062
    assert c.trend.distribution(22322, 23000, 99) == rows[2:]
    assert Trend.curve(rows, "happy") == [[row[0], row[2][1]] for row in rows]


@pytest.mark.parametrize(
    "reason,track,seg,at",
    [
        ("scene_cut", "f1", 0, 100),
        ("select_face", "f1", 0, 100),
        ("face_lost", "f2", 0, 100),
        ("face_lost", "f1", 1, 100),
        ("face_lost", "f1", 0, 520),
    ],
)
def test_definite_break_does_not_transfer_a_state(reason, track, seg, at):
    c = Expressions()
    for row in [sample(0, 1), sample(34, reason=reason), sample(at, 0, track, seg)]:
        c.sample(row)
    rows = c.trend.distribution(0, 1000, 1)
    assert [r[2][1] if r[2] else None for r in rows] == [1, None, 0]
    assert rows[0][5] != rows[-1][5]


def test_medium_gap_retains_context_without_drawing_missing_samples():
    c = Expressions()
    for row in [sample(0, 1), sample(50), sample(350, 0)]:
        c.sample(row)
    rows = c.trend.distribution(0, 400, 99)
    assert rows[1][2] is None
    assert rows[0][5] != rows[2][5]
    assert 0.7 < rows[2][2][1] < 1


def test_same_time_constant_across_sampling_rates_and_lower_weight_at_poor_quality():
    def score(dt, quality=1):
        c = Expressions()
        c.sample(sample(0, 0))
        for t in range(dt, 401, dt):
            c.sample(sample(t, 1, quality=quality))
        return c.trend.distribution(0, 500, 999)[-1][2][1]

    assert score(50) == pytest.approx(score(100))
    assert score(100, 0.3) < score(100)


def test_voice_damping_requires_same_segment_and_explicit_attribution():
    def score(confirmed, segment):
        p = Projection("s", None, None, confirmed=confirmed)
        p.append(dict(sample(0, 0, seg=segment), topic="audio.vad", data={"speech": True}, end_ms=150))
        p.append(sample(0, 0))
        p.append(sample(100, 1))
        return p.view(0, 200, 200, "AU12", "happy", True)["trend"][-1][2][1]

    assert score(True, 0) < score(False, 0) == score(True, 1)


def test_clustered_shots_keep_their_own_runs():
    p = Projection("s", None, None, multi=True)
    p.append(sample(0, 1))
    p.append(sample(100, 0, "f2"))
    p.group_faces({"f2": "f1"})
    view = p.view(0, 200, 10, "AU12", "happy", True, "f1")
    a, b = view["trend"]
    assert a[3] == b[3] == "f1" and a[5] != b[5]
    assert view["series"]["expression"] == [[0, 1], [100, None], [100, 0]]


def test_seek_back_then_refresh_cannot_fill_another_segment():
    c = Expressions()
    c.sample(sample(9000, 1))
    c.sample(sample(0, 0, seg=1))
    c.sample(sample(50, seg=1))
    c.trend.distribution(0, 10000, 20)
    c.sample(sample(100, 0.1, seg=1))
    assert c.trend.distribution(9000, 9100, 20)[0][2][1] == 1
    assert c.trend.distribution(50, 100, 20)[0][6]


@pytest.mark.parametrize("reason", ["scene_cut", "late_frame", "frames_dropped", "face_uncertain"])
def test_quality_cut_alone_cancels_interpolation(reason):
    p = Projection("s", None, None, multi=True)
    p.append(sample(0, 1))
    p.append(sample(33))
    p.append(dict(sample(50, reason=reason), topic="system.quality", status="gap", track_id=None))
    p.append(sample(100, 0))
    rows = p.view(0, 200, 10, "AU12", "happy", True, "f1")["trend"]
    assert rows[-1][2][1] == 0
    assert rows[1][2] is None
    assert rows[0][5] != rows[-1][5]


def test_reacquisition_at_a_different_position_interrupts_only_that_person():
    p = Projection("s", None, None, multi=True)
    for face in ("f1", "f2"):
        p.append(sample(0, 1, face))
    p.append(dict(sample(100, reason="track_changed"), topic="system.quality", status="gap"))
    for face in ("f1", "f2"):
        p.append(sample(100, 0, face))
    a, b = (p.view(0, 200, 10, "AU12", "happy", True, f)["trend"] for f in ("f1", "f2"))
    assert a[-1][2][1] == 0 and a[0][5] != a[-1][5]
    assert b[-1][2][1] > 0.7 and b[0][5] == b[-1][5]
