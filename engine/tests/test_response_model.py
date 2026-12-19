"""Synthetic, person-specific response tests. All times are source milliseconds."""

from __future__ import annotations

from copy import deepcopy

import pytest

from emotionscope.analysis.response_features import STEP, Sample, acoustic, visual
from emotionscope.analysis.response_model import compare

WINDOW = {
    "from_ms": 16_000,
    "question_ms": 20_000,
    "question_end_ms": 21_500,
    "answer_ms": 22_000,
    "answer_end_ms": 29_000,
    "to_ms": 31_000,
    "speaker_id": "s1",
    "answer_ids": ["reply", "followup"],
    "pair_status": "candidate",
    "gap_ms": None,
}


def samples(a, b, *, who="f1", run="raw", lane="face", mouth=None, view=None, **values):
    return [Sample(t, t + STEP, who, run, lane, values.copy(), mouth, view) for t in range(a, b, STEP)]


def voice(a, b, pitch=120, *, who="s1", run="reply", energy=-24):
    return samples(a, b, who=who, run=run, lane="voice", pitch=pitch, energy=energy)


def evaluate(series=(), *, w=WINDOW, face="f1", earliest=0, actions=(), pairs=()):
    return compare(sorted(series, key=lambda s: s.start), pairs, actions, w, face, earliest)


def reading(result, key):
    (item,) = [r for r in result["deviations"] if r["key"] == key]
    return item


def test_stable_high_smile_is_a_reading_not_an_alarm_and_people_do_not_share_history():
    history = samples(0, 16_000, who="f2", smile=0.04) + samples(8000, 16_000, smile=0.91)
    current = samples(20_000, 27_000, smile=0.91, run="new-track")
    before = deepcopy(history + current)
    out = evaluate(history + current)
    assert out["status"] == "steady" and out["lanes"] == []
    r = reading(out, "smile")
    assert (r["baseline"], r["value"], r["unit"], r["n"], r["changed"]) == (91, 91, "%", 8, False)
    assert all(8000 <= t < 16_000 for t in r["samples"])
    assert before == history + current
    assert evaluate([s for s in history if s.person == "f2"] + current)["status"] == "warming"
    assert evaluate(history + current, face=None)["status"] == "missing"


def test_same_mouth_and_view_take_precedence_over_more_frequent_other_conditions():
    # Eight matching seconds, six with another mouth shape and six with another view.
    history = (
        samples(0, 8000, smile=0.78, mouth=1, view=1)
        + samples(8000, 14_000, smile=0.12, mouth=0, view=1)
        + samples(14_000, 20_000, smile=0.12, mouth=1, view=0)
    )
    current = samples(24_000, 26_000, smile=0.78, mouth=1, view=1)
    w = {
        **WINDOW,
        "from_ms": 20_000,
        "question_ms": 24_000,
        "question_end_ms": 25_000,
        "answer_ms": 25_500,
    }
    result = evaluate(history + current, w=w)
    r = reading(result, "smile")
    assert result["status"] == "steady"
    assert (r["n"], r["baseline"]) == (8, 78)
    assert max(r["samples"]) < 8000


def test_causal_reference_ignores_question_reply_tail_other_people_and_pre_cut_history():
    own = samples(0, 8000, brow=0.9) + samples(8000, 16_000, brow=0.1)
    current = samples(16_000, 20_500, brow=0.1) + samples(20_500, 30_500, brow=0.8)
    future = samples(31_000, 80_000, brow=0.95) + samples(0, 31_000, who="f2", brow=0.99)
    first = evaluate(own + current, earliest=8000)
    later = evaluate(own + current + future, earliest=8000)
    assert first == later
    r = reading(first, "brow")
    assert (r["n"], r["baseline"], r["changed"]) == (8, 10, True)
    assert min(r["samples"]) == 8000 and max(r["samples"]) < WINDOW["from_ms"]
    assert evaluate(own + current + future, earliest=9000)["status"] == "warming"


def test_sustained_change_while_listening_has_a_distinct_start_peak_and_recovery():
    series = (
        samples(0, 20_500, brow=0.1)
        + samples(20_500, 21_000, brow=0.49)
        + samples(21_000, 21_500, brow=0.91)
        + samples(21_500, 22_000, brow=0.58)
        + samples(22_000, 22_500, brow=0.35)
        + samples(22_500, 23_500, brow=0.15)
    )
    result = evaluate(series)
    assert result["status"] == "change" and result["lanes"] == ["face"]
    assert (result["onset_ms"], result["peak_ms"], result["recovery_ms"]) == (20_500, 21_000, 22_500)
    assert reading(result, "brow")["at_ms"] < WINDOW["answer_ms"]
    assert all(0 <= p["ratio"] <= 3 for p in result["series"]["face"])


@pytest.mark.parametrize(
    "tail",
    [
        [],
        samples(21_000, 21_500, smile=0.05),  # one low cell does not show recovery
        samples(21_500, 23_000, smile=0.05),  # missing first cell
        samples(21_000, 23_000, run="new-track", smile=0.05),
        samples(21_000, 21_500, smile=0.05) + samples(21_500, 22_500, run="new-track", smile=0.05),
        samples(21_000, 23_000, who="f2", smile=0.05),
    ],
)
def test_disappearance_missing_followup_and_identity_reentry_are_not_recovery(tail):
    result = evaluate(samples(0, 20_000, smile=0.05) + samples(20_000, 21_000, smile=0.85) + tail)
    assert result["status"] == "change"
    assert result["recovery_ms"] is None


@pytest.mark.parametrize(
    "second",
    [
        [],
        samples(20_500, 21_000, smile=0.1),  # reversal
        samples(21_000, 21_500, smile=0.9),  # hole
        samples(20_500, 21_000, smile=0.9, run="new-track"),
        samples(20_500, 21_000, smile=0.9, who="f2"),
    ],
)
def test_isolated_spike_does_not_become_a_sustained_run(second):
    series = samples(0, 20_000, smile=0.5) + samples(20_000, 20_500, smile=0.9) + second
    result = evaluate(series)
    assert result["status"] == "steady"
    assert result["peak_ms"] is None and not reading(result, "smile")["changed"]


def test_class_redistribution_is_not_independent_corroboration():
    series = samples(0, 20_000, happy=0.04, negative=0.76) + samples(
        20_000, 21_000, happy=0.8, negative=0.05
    )
    result = evaluate(series)
    assert result["status"] == "steady" and result["lanes"] == []
    assert not any(r["changed"] for r in result["deviations"])
    for s in series:
        s.values["smile"] = 0.85 if s.start >= 20_000 else 0.05
    confirmed = evaluate(series)
    assert confirmed["lanes"] == ["face"]
    assert reading(confirmed, "smile")["changed"]


def test_real_voice_cells_have_to_belong_to_the_answer_even_when_speaker_is_right():
    historical = voice(0, 16_000, run="past") + voice(0, 16_000, 240, who="s2", run="other")
    distractors = voice(22_000, 23_000, 250, run="not-in-answer") + voice(22_000, 23_000, 250, who="s2")
    assert evaluate(historical + distractors, face=None)["status"] == "missing"
    blocks = [
        {
            "start_ms": 22_000 + i * STEP,
            "end_ms": 22_000 + (i + 1) * STEP,
            "turn_id": "reply",
            "valid_ms": 450,
            "values": {"pitch": v, "energy": -24},
        }
        for i, v in enumerate([120, 145, 172, 120, 120])
    ]
    out = evaluate(historical + list(acoustic({"s1": blocks})), face=None)
    assert out["lanes"] == ["voice"]
    assert (out["onset_ms"], out["peak_ms"], out["recovery_ms"]) == (22_500, 23_000, 23_500)
    assert reading(out, "pitch")["baseline"] == 120
    assert not reading(out, "energy")["changed"]
    blocks[-1]["turn_id"] = "followup"
    assert evaluate(historical + list(acoustic({"s1": blocks})))["recovery_ms"] is None


def test_only_nearby_changes_in_distinct_lanes_are_grouped():
    series = (
        samples(0, 21_500, smile=0.05)
        + samples(21_500, 22_500, smile=0.85)
        + samples(0, 22_000, lane="body", head=2, arm=0.1)
        + samples(22_000, 23_000, lane="body", head=45, arm=1.4)
        + voice(0, 16_000, run="past")
    )
    close = evaluate(series + voice(22_000, 23_000, 157))
    assert len(close["lanes"]) == 3 and set(close["lanes"]) == {"face", "body", "voice"}
    far = evaluate(series + voice(26_000, 27_000, 157))
    assert set(far["lanes"]) == {"face", "body"}
    assert reading(far, "pitch")["changed"]


def test_a_near_and_a_stronger_distant_pitch_peak_produce_one_summary_for_pitch():
    series = (
        samples(0, 21_000, smile=0.1)
        + samples(21_000, 22_000, smile=0.9)
        + voice(0, 16_000, run="past")
        + voice(22_000, 23_000, 150)
        + voice(24_500, 25_500, 170)
    )
    result = evaluate(series)
    assert result["status"] == "change"
    assert reading(result, "pitch")["changed"]
    assert len(result["series"]["voice"]) == 4
    assert len([r for r in result["changes"] if r["key"] == "pitch"]) == 2


def action(t, duration=800, kind="hand_near_face", who="f1"):
    return {
        "topic": "body.action",
        "track_id": who,
        "status": "ok",
        "event_id": f"{who}:{t}",
        "start_ms": t,
        "end_ms": t + duration,
        "rev": 1,
        "data": {"kind": kind},
    }


def test_action_history_is_local_to_owner_and_family_and_uses_completed_events():
    history = [action(t) for t in range(0, 10_000, 2000)]
    noise = [
        action(10_000, 3100, "arms_folded"),
        action(11_000, 3300, who="f2"),
        {**action(13_000), "status": "unavailable", "data": {}},
        action(15_500, 1000),
        action(16_500, 3000),
        action(29_000, 3000),
    ]
    # The only visible hold in the padded interval ended before the question.
    assert evaluate(actions=history + noise)["status"] != "change"
    reply = {**action(22_000, 4000, "hand_at_chin"), "rev": 13}
    # Upstream has resolved all revisions into one final positive observation.
    rows = sorted(history + noise + [reply], key=lambda r: r["start_ms"])
    result = evaluate(actions=rows)
    assert result["lanes"] == ["body"] and result["peak_ms"] == 22_000
    r = reading(result, "hold")
    assert (r["n"], r["value"], r["baseline"]) == (5, 4, 0.8)
    assert len(result["series"]["body"]) == 1
    assert result["recovery_ms"] is None
    assert evaluate(actions=rows, earliest=1000)["status"] != "change"
    assert evaluate(actions=rows, face="f2")["status"] != "change"


@pytest.mark.parametrize("kind", ["confirmed", "candidate", "exchange"])
def test_joint_delay_compares_same_person_and_pair_type_without_borrowing_overlap(kind):
    def previous(t, delay=300):
        return {
            "question_ms": t,
            "question_end_ms": t + 400,
            "answer_end_ms": t + 1400,
            "gap_ms": delay,
            "speaker_id": "s1",
            "pair_status": kind,
        }

    previous_pairs = [previous(t) for t in range(0, 10_000, 2000)]
    other = "confirmed" if kind != "confirmed" else "candidate"
    noise = [
        {**previous(10_000, 500), "speaker_id": "s2"},
        {**previous(12_000, 500), "pair_status": other},
        previous(14_000, -200),
        previous(15_500),
        previous(20_000),
        previous(32_000),
    ]
    w = {**WINDOW, "pair_status": kind, "gap_ms": 1700, "answer_ms": 23_200}
    pairs = previous_pairs + noise
    result = evaluate(w=w, pairs=pairs)
    r = reading(result, "response")
    assert (r["baseline"], r["value"], r["n"]) == (300, 1700, 5)
    assert result["lanes"] == ["voice"]
    assert (r["start_ms"], r["end_ms"]) == (21_500, 23_200)
    assert evaluate(w=w, pairs=pairs[1:])["status"] != "change"
    for gap in [None, -200]:
        overlap = {**w, "gap_ms": gap, "answer_ms": 21_300}
        out = evaluate(w=overlap, pairs=pairs)
        assert "response" not in {r["key"] for r in out["deviations"]}


def test_robust_reference_and_relative_pitch_floor_resist_outliers():
    history = voice(0, 15_000, pitch=200, run="past") + voice(15_000, 16_000, pitch=500, run="past")
    # 25 Hz is above the absolute floor but below the personal 16% floor.
    mild = evaluate(history + voice(22_000, 24_000, 225))
    assert mild["status"] == "steady" and reading(mild, "pitch")["baseline"] == 200
    fall = evaluate(history + voice(22_000, 24_000, 160))
    assert fall["status"] == "change"
    assert reading(fall, "pitch")["value"] == 160
    assert fall["changes"][0]["direction"] == -1


def test_motion_lower_than_habit_is_not_reported_as_a_new_movement():
    history = samples(0, 16_000, lane="body", head=42, arm=1.2)
    quiet = samples(22_000, 23_000, lane="body", head=2, arm=0.05)
    result = evaluate(history + quiet)
    assert result["status"] == "steady"
    assert all(cell["ratio"] == 0 for cell in result["series"]["body"])


def row(t, topic, **data):
    return {
        "topic": topic,
        "status": "ok",
        "track_id": "f1",
        "source_track_id": "raw-7",
        "start_ms": t,
        "end_ms": t,
        "data": data,
    }


def visual_cell(t):
    for i in range(3):
        when = t + 100 * i
        yield row(when, "face.au", values={"AU04": 0.1 + 0.1 * i, "AU24": 0.12, "AU25": 0.48})
        yield row(when, "face.pose", yaw_deg=22 + i * 2, pitch_deg=0)
        yield row(
            when,
            "face.expression",
            scores={"happy": 0.01},
            temporal={
                "scores": {"happy": 0.33, "sad": 0.1, "angry": 0.07, "fear": 0.05, "disgust": 0.08}
            },
            dynamics={"smile": 0.8},
        )
        yield row(when, "body.motion", arm_speed=0.5 + i / 10, joints=2)


def test_visual_measurements_use_median_au_temporal_scores_pose_and_motion():
    face, body = visual(visual_cell(0), 0, 500)
    assert (face.lane, face.person, face.run, face.mouth, face.view) == ("face", "f1", "raw-7", 1, 1)
    assert face.values == pytest.approx(
        {"brow": 0.2, "press": 0.12, "happy": 0.33, "negative": 0.3, "smile": 0.8}
    )
    assert body.lane == "body" and body.values == pytest.approx({"head": 20, "arm": 0.6})
    single = [row(t, "face.expression", scores={"happy": 0.99}) for t in (0, 100, 200)]
    absent = [row(300, "body.motion", arm_speed=9, joints=0)]
    assert not list(visual(single + absent, 0, 500))


def test_visual_rejects_partial_cells_low_quality_switches_and_relevant_breaks():
    good = list(visual_cell(0))
    assert not list(visual(good, 1, 500))
    assert not list(visual(good, 0, 499))
    assert not list(visual([{**r, "quality": 0.44} for r in good], 0, 500))
    changed = [{**r, "source_track_id": "new"} if r["start_ms"] == 200 else r for r in good]
    assert not list(visual(changed, 0, 500))
    cut = {**row(300, "system.quality"), "status": "gap", "reason": "scene_cut"}
    assert len(list(visual(good + [{**cut, "track_id": "f2"}], 0, 500))) == 2
    for signal in [cut, {**cut, "track_id": None}, {**cut, "topic": "face.box", "reason": "face_lost"}]:
        observed = list(visual(good + [signal] + list(visual_cell(500)), 0, 1000))
        assert [(s.start, s.lane) for s in observed] == [(500, "face"), (500, "body")]


def test_playback_tail_does_not_borrow_a_future_peak_or_future_recovery():
    series = (
        samples(0, 20_500, smile=0.12)
        + samples(20_500, 21_000, smile=0.55)
        + samples(21_000, 21_500, smile=0.96)
        + samples(21_500, 23_000, smile=0.13)
    )

    # A free review window can end during the change, before any answer.
    def inspect(until):
        w = {**WINDOW, "to_ms": until, "pair_status": "window", "speaker_id": None, "answer_ids": []}
        return evaluate(series, w=w)

    early = inspect(21_230)
    assert early["status"] == "steady" and reading(early, "smile")["value"] == 55
    one_stable = inspect(22_499)
    assert one_stable["peak_ms"] == 21_000 and one_stable["recovery_ms"] is None
    complete = inspect(22_500)
    assert complete["recovery_ms"] == 21_500
    assert reading(one_stable, "smile")["samples"] == reading(complete, "smile")["samples"]
    assert inspect(21_230) == early


def test_five_minute_history_is_hard_bounded_and_high_sample_density_is_not_extra_time():
    w = {**WINDOW, **{k: v + 300_000 for k, v in WINDOW.items() if k.endswith("_ms") and v is not None}}
    # 16 s are too old. Exactly 8 s remain after removing them.
    series = samples(0, 16_000, brow=0.85) + samples(16_000, 24_000, brow=0.18)
    current = samples(320_000, 322_000, brow=0.18)
    r = reading(evaluate(series + current, w=w), "brow")
    assert (r["n"], r["baseline"], min(r["samples"])) == (8, 18, 16_000)
    assert evaluate(series[:-1] + current, w=w, earliest=17_000)["status"] == "warming"


def test_large_habitual_variation_is_wider_than_the_fixed_effect_floor():
    history = samples(0, 8000, smile=0.35) + samples(8000, 16_000, smile=0.65)
    out = evaluate(history + samples(20_000, 23_000, smile=0.9))
    assert out["status"] == "steady"
    r = reading(out, "smile")
    assert (r["baseline"], r["value"], r["changed"]) == (50, 90, False)
    assert max(p["ratio"] for p in out["series"]["face"]) == pytest.approx(
        0.4 / (2.5 * 1.4826 * 0.15), abs=0.001
    )


def test_distinct_physical_tracks_share_context_but_do_not_bridge_a_cut():
    rows = []
    for t in range(0, 22_000, STEP):
        for i in (0, 150):
            r = row(t + i, "face.expression", dynamics={"smile": 0.91 if t >= 20_000 else 0.1})
            r["source_track_id"] = "before" if t < 20_500 else "after"
            rows.append(r)
    # The first high cell belongs to the old camera run. Only the two consecutive
    # cells after the cut qualify, and the new run's actual onset is unobserved.
    rows.append({**row(20_500, "system.quality"), "status": "gap", "reason": "scene_cut"})
    timeline = list(visual(sorted(rows, key=lambda r: r["start_ms"]), 0, 22_000))
    out = evaluate(timeline)
    assert out["status"] == "change"
    assert out["onset_ms"] is None and out["peak_ms"] == 21_000
    assert reading(out, "smile")["baseline"] == 10
    assert len(out["changes"]) == 1
