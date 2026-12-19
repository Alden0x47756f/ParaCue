"""Offline synthetic acceptance cases for what the viewer can actually review."""

from __future__ import annotations

from copy import deepcopy
from itertools import pairwise

import pytest

from emotionscope.analysis.response_features import STEP, Sample
from emotionscope.analysis.response_story import episode

PAIR = {
    "id": "reply",
    "question_id": "q",
    "answer_ids": ["reply"],
    "speaker_id": "s1",
    "question_speaker": "s2",
    "pair_status": "candidate",
    "from_ms": 16_000,
    "question_ms": 20_000,
    "question_end_ms": 22_000,
    "answer_ms": 23_000,
    "answer_end_ms": 29_000,
    "to_ms": 34_000,
    "gap_ms": 1000,
    "question_text": "为什么？",
    "answer_text": "我记得这件事。",
    "clipped": False,
}


def stream(a, b, who="f1", run="raw1", lane="face", **values):
    return [Sample(t, t + STEP, who, run, lane, values.copy()) for t in range(a, b, STEP)]


def story(series=(), *, pair=PAIR, turns=(), requested=None, actions=(), pairs=()):
    result = episode(
        pair, turns, sorted(series, key=lambda r: r.start), pairs, actions, requested, 0, 7
    )
    # Every marker and comparable measurement must point back into the selected
    # source segment. Half-open intervals are also used by the seek controls.
    assert result["segment_id"] == 7
    for key in ("observations", "deviations", "changes"):
        for point in result[key]:
            assert (
                pair["from_ms"]
                <= point["start_ms"]
                <= point["at_ms"]
                < point["end_ms"]
                <= pair["to_ms"]
            )
    for r in result["deviations"]:
        assert all(0 <= t < pair["from_ms"] for t in r["samples"])
    assert [o["at_ms"] for o in result["observations"]] == sorted(
        o["at_ms"] for o in result["observations"]
    )
    return result


def phases(result):
    return {p["key"]: p for p in result["phases"]}


def smiles(result):
    return [m for m in result["observations"] if m["label"].startswith("持续笑容")]


def binding(a=23_000, b=29_000, who="f1", key="reply"):
    return {
        "id": key,
        "speaker_id": "s1",
        "start_ms": a,
        "end_ms": b,
        "face_id": who,
        "face_ranges": [[a, b]],
    }


def action(a, b, kind, *, topic="body.action", peak=None, who="f1"):
    data = {"kind": kind}
    if peak is not None:
        data["peak_ms"] = peak
    return {
        "topic": topic,
        "status": "ok",
        "track_id": who,
        "start_ms": a,
        "end_ms": b,
        "event_id": str(a),
        "rev": 1,
        "data": data,
    }


def test_cold_start_sustained_smile_survives_without_reference_or_alleged_change():
    pair = {
        **PAIR,
        **{
            k: PAIR[k] - 16_000
            for k in (
                "from_ms",
                "question_ms",
                "question_end_ms",
                "answer_ms",
                "answer_end_ms",
                "to_ms",
            )
        },
    }
    series = stream(0, 18_000, smile=0.9)
    result = story(series, pair=pair)
    assert result["status"] == "warming" and not result["linked"]
    assert result["changes"] == [] and result["gaps"] == []
    (mark,) = smiles(result)
    assert (mark["start_ms"], mark["end_ms"], mark["at_ms"]) == (0, 18_000, 0)
    assert "持续笑容" in result["meaning"]
    assert all("持续笑容" in p["summary"] for p in result["phases"])


def test_steady_absolute_smile_is_clipped_to_current_episode_and_all_phases():
    series = stream(0, 48_000, smile=0.82)
    series[48].values["smile"] = 0.99
    before = deepcopy((series, PAIR))
    result = story(series)
    assert (series, PAIR) == before
    assert result["status"] == "steady" and result["face"] == "f1"
    assert result["smile_share"] == {
        "percent": 100,
        "visible_ms": 6000,
        "prior_percent": 100,
        "prior_ms": 16000,
    }
    assert not result["linked"] and not result["changes"]
    (mark,) = smiles(result)
    assert (mark["start_ms"], mark["end_ms"], mark["at_ms"]) == (16_000, 34_000, 24_000)
    assert [(p["key"], p["start_ms"], p["end_ms"]) for p in result["phases"]] == [
        ("before", 16_000, 20_000),
        ("question", 20_000, 22_000),
        ("gap", 22_000, 23_000),
        ("answer", 23_000, 29_000),
        ("after", 29_000, 34_000),
    ]
    assert story([s for s in series if s.end <= 34_000]) == result


def test_smile_share_uses_only_observed_seconds_of_one_face_without_question_or_tail():
    series = (
        stream(0, 8000, smile=0.1)
        + stream(8000, 16000, who="f2", smile=0.9)
        + stream(16000, 23000, smile=0.98)
        + stream(23000, 25000, smile=0.78)
        + stream(25000, 27000, brow=0.4)
        + stream(28000, 29000, smile=0.2)
        + stream(29000, 34000, smile=0.92)
    )
    r = story(series, requested="f1")
    assert r["smile_share"] == {
        "percent": 67,
        "visible_ms": 3000,
        "prior_percent": 0,
        "prior_ms": 8000,
    }
    assert story(series[1:], requested="f1")["smile_share"]["prior_percent"] is None


def test_ongoing_smile_cannot_bridge_trajectory_switch_missing_data_or_a_different_person():
    data = (
        stream(20_000, 20_500, smile=0.9)
        + stream(20_500, 21_000, run="new", smile=0.9)
        + stream(21_000, 21_500, who="f2", smile=0.9)
        + stream(22_000, 23_500, run="new", smile=0.9)
        + stream(24_000, 25_000, run="new", smile=0.85)
    )
    out = story(data, requested="f1")
    assert [(m["start_ms"], m["end_ms"]) for m in smiles(out)] == [(22_000, 23_500), (24_000, 25_000)]
    assert {"start_ms": 23_500, "end_ms": 24_000} in out["gaps"]
    assert "持续笑容" not in phases(out)["question"]["summary"]


@pytest.mark.parametrize(
    ("first", "last", "gap", "expected"),
    [
        (21_000, 29_000, -1000, ["before", "question", "overlap", "answer", "after"]),
        (20_500, 21_500, -1500, ["before", "question", "overlap", "question", "after"]),
        (22_000, 29_000, 0, ["before", "question", "answer", "after"]),
        (23_000, 29_000, None, ["before", "question", "gap", "answer", "after"]),
    ],
)
def test_overlap_interruptions_zero_delay_and_missing_vad_do_not_make_extra_silence(
    first, last, gap, expected
):
    pair = {**PAIR, "answer_ms": first, "answer_end_ms": last, "gap_ms": gap}
    out = story(pair=pair)
    timeline = out["phases"]
    assert [p["key"] for p in timeline] == expected
    assert all(p["start_ms"] < p["end_ms"] for p in timeline)
    assert all(a["end_ms"] == b["start_ms"] for a, b in pairwise(timeline))
    if gap is None:
        assert phases(out)["gap"]["label"] == "交接"
    assert not out["changes"] and not out["linked"]


def test_speaker_handoff_is_not_promoted_to_a_question_and_free_review_has_one_phase():
    result = story(pair={**PAIR, "pair_status": "exchange"})
    assert (phases(result)["question"]["label"], phases(result)["answer"]["label"]) == ("前句", "后句")
    segment = story(pair={**PAIR, "pair_status": "window", "gap_ms": None})
    (phase,) = segment["phases"]
    assert (phase["label"], phase["start_ms"], phase["end_ms"]) == ("片段", 16_000, 34_000)


def test_face_selection_uses_occupied_time_and_does_not_count_body_as_a_second_vote():
    data = (
        stream(23_000, 29_000, smile=0.3)
        + stream(23_000, 29_000, lane="body", arm=0.5)
        + stream(23_000, 26_000, who="f2", run="other", smile=0.95)
    )
    result = story(data)
    assert result["face"] is None and not result["linked"] and result["flags"]
    assert not result["observations"]
    selected = story(data, requested="f2")
    assert selected["face"] == "f2" and not selected["linked"]
    assert len(smiles(selected)) == 1


def test_listener_cutaway_preserves_the_gap_and_never_contributes_to_the_subject():
    data = (
        stream(16_000, 24_500, smile=0.12)
        + stream(24_500, 25_000, who="f2", run="listener", smile=0.99)
        + stream(25_000, 34_000, run="return", smile=0.12)
    )
    result = story(data, actions=[action(24_500, 25_000, "arms_folded", who="f2")])
    assert result["face"] == "f1" and not result["linked"]
    assert result["gaps"] == [{"start_ms": 24_500, "end_ms": 25_000}]
    assert result["observations"] == []


def test_short_sole_listener_shot_does_not_silently_define_the_answering_subject():
    series = (
        stream(16_000, 23_000, smile=0.82)
        + stream(25_000, 25_500, who="f2", run="listener", smile=0.8)
        + stream(29_000, 34_000, smile=0.9)
    )
    out = story(series)
    assert not out["linked"]
    assert out["face"] != "f2" or out["flags"]
    selected = story(series, requested="f1")
    assert len(smiles(selected)) == 2 and selected["flags"]


def test_only_current_speaker_identity_and_full_manual_coverage_link_voice_and_face():
    data = stream(23_000, 29_000, smile=0.6)
    assert not story(data)["linked"]
    assert not story(data, turns=[{**binding(), "stale": True}])["linked"]
    assert not story(data, turns=[{**binding(), "speaker_id": "s2"}])["linked"]
    assert not story(data, turns=[binding(key="earlier")])["linked"]
    partial = story(data, turns=[binding(23_000, 28_999)])
    assert not partial["linked"] and partial["flags"]
    assert story(data, turns=[binding()])["linked"]
    other = story(data, turns=[binding()], requested="f2")
    assert other["face"] == "f2" and not other["linked"] and other["flags"]


def test_adjacent_manual_answer_ranges_cover_the_whole_answer_but_a_hole_or_new_face_does_not():
    pair = {**PAIR, "answer_ids": ["reply", "next"]}
    data = stream(23_000, 29_000, smile=0.6)
    first = binding(23_000, 26_000)

    def review(second):
        return story(data, pair=pair, turns=[first, second])

    assert review(binding(26_000, 29_000, key="next"))["linked"]
    assert not review(binding(26_001, 29_000, key="next"))["linked"]
    mixed = review(binding(26_000, 29_000, key="next", who="f2"))
    assert mixed["face"] is None and not mixed["linked"]


def pitch_episode():
    prior = stream(0, 16_000, "s1", "earlier", "voice", pitch=120)
    voice = stream(23_000, 29_000, "s1", "reply", "voice", pitch=120)
    voice[1].values["pitch"] = 153
    voice[2].values["pitch"] = 173
    return prior + voice


def test_voice_alone_can_show_a_source_local_peak_and_observed_recovery():
    series = pitch_episode()
    result = story(series)
    assert result["face"] is None and not result["linked"]
    assert result["lanes"] == ["voice"] and not result["gaps"]
    assert (result["onset_ms"], result["peak_ms"], result["recovery_ms"]) == (23_500, 24_000, 24_500)
    assert "音高升高" in result["title"] and "回到" in result["meaning"]
    assert "音高升高" in phases(result)["answer"]["summary"]
    (mark,) = result["observations"]
    assert (mark["lane"], mark["start_ms"], mark["at_ms"], mark["end_ms"]) == (
        "voice",
        23_500,
        24_000,
        24_500,
    )
    cropped = story([r for r in series if r.end <= 25_000])
    assert cropped["recovery_ms"] is None and "回到" not in cropped["meaning"]


def test_synchronous_voice_expression_and_motion_are_timed_together_without_assuming_identity():
    facial = stream(0, 34_000, brow=0.05)
    head = stream(0, 34_000, lane="body", head=2)
    for t, level in ((23_500, 0.65), (24_000, 0.99)):
        facial[t // STEP].values["brow"] = level
        head[t // STEP].values["head"] = 41
    series = facial + head + pitch_episode()
    ambient = story(series)
    assert ambient["face"] == "f1" and not ambient["linked"]
    assert set(ambient["lanes"]) == {"face", "body", "voice"}
    assert ambient["peak_ms"] == 24_000 and "同一时段" in ambient["meaning"]
    assert {r["key"] for r in ambient["changes"]} == {"brow", "head", "pitch"}
    assert {(r["lane"], r["at_ms"]) for r in ambient["observations"]} == {
        (r["lane"], r["at_ms"]) for r in ambient["changes"]
    }
    linked = story(series, turns=[binding()])
    assert linked["linked"] and linked["changes"] == ambient["changes"]
    unrelated = story(
        series + stream(0, 34_000, who="f2", smile=0.1), requested="f2", turns=[binding()]
    )
    assert unrelated["face"] == "f2" and not unrelated["linked"]
    assert unrelated["lanes"] == ["voice"] and unrelated["flags"]


@pytest.mark.parametrize(
    ("start", "key", "label"),
    [
        (20_000, "question", "提问中"),
        (22_000, "gap", "间隔"),
        (23_000, "answer", "回答中"),
        (29_000, "after", "答后"),
    ],
)
def test_source_peak_at_phase_boundary_is_labelled_in_the_right_phase(start, key, label):
    series = stream(0, 34_000, press=0.03)
    for t in (start, start + STEP):
        series[t // STEP].values["press"] = 0.8
    result = story(series)
    assert result["title"].startswith(label + " ")
    assert "抿唇增强" in phases(result)[key]["summary"]
    assert result["peak_ms"] == start
    assert [p["key"] for p in result["phases"] if "抿唇增强" in p["summary"]] == [key]


def test_pre_question_evidence_is_clickable_without_becoming_an_answer_peak():
    data = stream(0, 34_000, smile=0.12)
    actions = [
        action(15_500, 16_500, "hand_at_chin"),
        action(18_800, 19_400, "blink", topic="face.action", peak=19_000),
        action(20_200, 20_650, "brow_raise", topic="face.action", peak=20_350),
        action(23_200, 23_200, "nod", topic="face.action", peak=23_200),
        action(24_000, 25_000, "hand_at_cheek", who="f2"),
        {**action(25_100, 25_600, "hand_at_mouth"), "status": "gap"},
        action(33_999, 36_000, "arms_folded"),
        action(34_000, 38_000, "hand_at_mouth"),
    ]
    result = story(data, actions=actions)
    assert result["status"] == "steady" and result["peak_ms"] is None
    obs = result["observations"]
    assert [o["at_ms"] for o in obs] == [16_000, 19_000, 20_350, 23_200, 33_999]
    assert "延续" in obs[0]["label"] and obs[0]["start_ms"] == 16_000
    assert "截尾" in obs[-1]["label"] and "0.0 秒" not in obs[-1]["label"]
    assert "眨眼" in phases(result)["before"]["summary"]
    assert "抬眉" in phases(result)["question"]["summary"]
    assert "点头" in phases(result)["answer"]["summary"]


def test_one_long_gap_is_an_interval_with_its_own_anchor_and_no_claim_of_recovery():
    pairs = [
        {
            "question_ms": t,
            "question_end_ms": t + 500,
            "answer_end_ms": t + 1500,
            "gap_ms": 200,
            "speaker_id": "s1",
            "pair_status": "candidate",
        }
        for t in range(0, 10_000, 2000)
    ]
    result = story(pairs=pairs)
    assert result["lanes"] == ["voice"] and result["recovery_ms"] is None
    (r,) = result["deviations"]
    assert (r["key"], r["n"], r["unit"], r["baseline"], r["value"]) == ("response", 5, "ms", 200, 1000)
    (point,) = result["observations"]
    assert (point["start_ms"], point["at_ms"], point["end_ms"]) == (22_000, 22_000, 23_000)
    assert "应答间隔变长" in phases(result)["gap"]["summary"]


def test_no_usable_data_produces_no_clickable_or_implicit_evidence():
    result = story()
    assert result["status"] == "missing" and result["face"] is None
    assert result["observations"] == result["changes"] == result["deviations"] == []
    assert all(not samples for samples in result["series"].values())
    assert not result["linked"]
