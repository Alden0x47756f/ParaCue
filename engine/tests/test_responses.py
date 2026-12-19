"""Integration tests against an isolated synthetic journal. No media, models or network."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from emotionscope import research
from emotionscope.analysis import responses, review
from emotionscope.contracts import Retention, ServiceError
from emotionscope.core.events import Draft, quality
from emotionscope.storage.store import Store

SID = "synthetic_responses"
Q = "问题文本只用于本地定位？"
A = "这就是所选的完整回答。"
HIDDEN = "此前个人参照中的原话不能随摘要发出"
MODULES = [
    "speech.text",
    "audio.expression",
    "audio.prosody",
    "audio.vad",
    "face.au",
    "face.shape",
    "face.expression",
    "face.action",
    "body.action",
]


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path)
    store.create(
        {
            "id": SID,
            "created_ms": 1,
            "status": "completed",
            "kind": "video",
            "segment_id": 0,
            "progress_ms": 40_000,
            "duration_ms": 40_000,
            "request": {
                "subject": "multi",
                "modules": MODULES,
                "range": {"from_ms": 0, "to_ms": None},
                "retention": {"signals": True, "transcript": True},
            },
        }
    )
    try:
        yield store
    finally:
        store.close()


def put(db, *drafts, segment=0):
    policy = Retention(**db.session(SID)["request"]["retention"])
    return db.append(SID, drafts, segment, policy)


def line(a, b, text, speaker="s1", rev=1):
    return Draft(
        "speech.text",
        a,
        {"text": text, "speaker_id": speaker, "final": True, "language": "zh"},
        b,
        "a1",
        rev=rev,
    )


def dialogue(q=20_000):
    return [line(q, q + 2000, Q, "s2"), line(q + 3000, q + 9000, A)]


def hold(t, u, rev=1, face="f1"):
    return Draft("body.action", t, {"kind": "hand_at_chin", "samples": rev + 2}, u, face, rev=rev)


def au(t, v, face="f1", key="AU04"):
    return Draft("face.au", t, {"values": {key: v}, "scale": "probability"}, track=face)


def shape(t, v, face="f1", key="browDown"):
    return Draft("face.shape", t, {"weights": {key + "Left": v, key + "Right": v}}, track=face)


def curve(factory, lo=0, hi=34_000, *, face="f1", base=0.1, peak=0.9, start=23_500, stop=24_500):
    for t in range(lo, hi, 250):
        yield factory(t, peak if start <= t < stop else base, face)


def page(db, segment=0, **kwargs):
    return responses.read(db, SID, {"id": SID, "segment": segment, **kwargs})


def answer(db, **query):
    (item,) = [x for x in page(db, **query)["items"] if x["pair_status"] != "window"]
    return item


def test_perspectives_do_not_assign_the_voice_or_merge_two_peoples_history(db):
    put(
        db,
        *dialogue(),
        *curve(au, peak=0.1),
        *curve(au, lo=23000, hi=25500, face="f2", peak=0.1),
        *curve(au, lo=23000, hi=23500, face="f3"),
        hold(23300, 25700, face="f2"),
    )
    assert "others" not in answer(db)
    main = answer(db, perspectives=True)
    (other,) = main["others"]
    assert main["face"] == "f1" and other["face"] == "f2"
    assert other["title"] == "手靠下巴" and not other["changed"]
    assert not main["linked"] and not other["episode"]["linked"]
    assert other["episode"]["observations"][0]["at_ms"] == 23300
    assert not main["observations"] and not other["episode"]["deviations"]
    assert "others" not in answer(db, perspectives=True, face="f2")
    assert answer(db, perspectives=True, face="f2") == other["episode"]


def test_unpaired_voice_and_arm_turning_points_can_be_opened_without_an_outlier(db, monkeypatch):
    from emotionscope.analysis.response_features import Sample

    data = []
    for i, start in enumerate((0, 10_000, 20_000)):
        for j in range(4):
            t = start + j * 500
            if i == 0:
                data.append(Sample(t, t + 500, "s1", "v", "voice", {"pitch": 120 if j < 2 else 160}))
            elif i == 1:
                data.append(Sample(t, t + 500, "f2", "f2", "body", {"arm": 0.1 if j < 2 else 1.7}))
            else:
                data.append(Sample(t, t + 500, "f2", "f2", "body", {"arm": 0.1}))
    monkeypatch.setattr(responses, "_load", lambda *args: (data, []))
    items = page(db, perspectives=True)["items"]
    assert [r["title"] for r in items] == ["音高上移", "手臂移动加快"]
    assert all(r["status"] != "change" for r in items)
    assert items[0]["face"] is None and items[1]["speaker_id"] == ""


def test_auto_continuation_visits_the_unknown_line_without_changing_it(db):
    put(
        db,
        line(1000, 3000, "有这样的商品吗？", "s2"),
        line(3400, 5300, "我指的是本地生产的。", "s2"),
        line(5900, 7800, "我觉得"),
        line(8300, 8800, "一个。", None),
        line(9300, 14300, "可能性是去城里。"),
        *(
            Draft("audio.vad", a, {"speech": True, "p_speech": 0.98}, b, "a1")
            for a, b in [(1010, 2990), (3450, 5250), (5960, 7750), (8310, 8790), (9350, 14200)]
        ),
    )
    rows = review.snapshot(db, SID, 0)[0]
    unknown = rows[-2]
    assert unknown["speaker_id"] is None
    shot = page(db, turn_id=unknown["id"], perspectives=True)
    item = next(r for r in shot["items"] if r["id"] == shot["selected"])
    assert item["pair_status"] == "candidate" and item["answer_end_ms"] == 14200
    assert item["unattributed"][0]["stamp"] == unknown["stamp"]
    assert unknown["id"] not in item["answer_ids"] and not item["linked"]
    assert review.snapshot(db, SID, 0)[0] == rows


def selected(item):
    return {
        "id": SID,
        "segment": item["segment_id"],
        "from_ms": item["from_ms"],
        "to_ms": item["to_ms"],
        "grouped": True,
    }


def preview_args(db, item, **options):
    area = selected(item)
    rows = research.catalog(db, area)
    quote = next(line for line in rows if line["text"] == A)
    return {**area, "choice": {"answer": quote["ref"], "response_id": item["id"], **options}}


def test_highest_action_revision_is_read_at_one_frozen_watermark(db, monkeypatch):
    put(db, *dialogue(), *curve(au), hold(23_100, 23_700))
    before = db.session(SID)["watermark_seq"]
    iterate = db.iterate
    late = False

    def raced(*args, **kwargs):
        nonlocal late
        if not late:
            late = True
            put(db, hold(23_100, 26_500, rev=7), hold(23_100, 25_500, rev=4))
        yield from iterate(*args, **kwargs)

    monkeypatch.setattr(db, "iterate", raced)
    initial = page(db)
    assert late and initial["watermark_seq"] == before
    new = page(db)
    assert new["watermark_seq"] == before + 1
    for response, end in ((initial, 23_700), (new, 26_500)):
        (item,) = [i for i in response["items"] if i["pair_status"] == "candidate"]
        (mark,) = [m for m in item["observations"] if m["lane"] == "body"]
        assert (mark["start_ms"], mark["end_ms"]) == (23_100, end)
    assert page(db) == new


def test_watermark_and_playback_change_independently_without_reading_a_future_answer(db):
    put(db, *dialogue(), *curve(au), line(35_000, 38_000, "未来内容", "s3"))
    db.update(SID, status="running", progress_ms=28_999)
    incomplete = page(db)
    assert incomplete["right"] == 28_999
    assert all(item["pair_status"] == "window" for item in incomplete["items"])
    assert A not in json.dumps(incomplete, ensure_ascii=False)
    db.update(SID, progress_ms=30_000)
    ready = page(db)
    assert ready["watermark_seq"] == incomplete["watermark_seq"]
    item = answer(db)
    assert item["to_ms"] == 30_000 and item["answer_text"] == A
    assert "未来内容" not in json.dumps(ready, ensure_ascii=False)
    db.update(SID, progress_ms=31_500)
    assert answer(db)["to_ms"] == 31_500


def test_equal_timestamps_in_two_segments_remain_separate_and_bounded_by_played_ranges(db):
    db.update(SID, segment_id=1, played_segments={"0": [0, 40_000], "1": [14_000, 31_000]})
    put(db, *dialogue(), *curve(au), segment=0)
    put(
        db,
        line(20_000, 22_000, "第二段提问？", "s2"),
        line(23_000, 29_000, "第二段回答"),
        *curve(au, peak=0.12),
        segment=1,
    )
    first = answer(db, segment=0)
    second = answer(db, segment=1)
    assert first["segment_id"] == 0 and first["status"] == "change"
    assert (second["segment_id"], second["answer_text"], second["status"]) == (
        1,
        "第二段回答",
        "warming",
    )
    assert (second["from_ms"], second["to_ms"]) == (16_000, 31_000)
    assert first["id"] != second["id"] and answer(db, segment=0) == first
    with pytest.raises(ServiceError) as bad:
        page(db, segment=2)
    assert bad.value.error["code"] == "NO_SEGMENT"
    db.update(SID, played_segments={"1": [14_000, 31_000]})
    with pytest.raises(ServiceError) as unseen:
        page(db, segment=0)
    assert unseen.value.error["code"] == "RANGE"


def test_cache_is_reused_but_refreshes_for_aliases_and_turn_edits_without_new_events(db, monkeypatch):
    put(
        db,
        *dialogue(),
        line(0, 500, HIDDEN),
        *curve(au, hi=16_000, face="f7"),
        *curve(au, lo=16_000, face="f8"),
        hold(25_000, 26_000, face="f8"),
    )
    loads = []
    real = responses._load

    def count(*args, **kwargs):
        loads.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(responses, "_load", count)
    before = answer(db)
    assert (before["face"], before["status"]) == ("f8", "warming")
    assert answer(db, face="f8") == before and len(loads) == 1
    mark = db.session(SID)["watermark_seq"]
    db.update(SID, face_aliases={"f7": "f1", "f8": "f1"})
    merged = answer(db, face="f8")
    assert (merged["face"], merged["status"]) == ("f1", "change")
    assert any(m["lane"] == "body" for m in merged["observations"])
    assert len(loads) == 2
    cache = db.projection.response_cache
    assert {s.run for s in cache[1]} == {"f7", "f8"}
    assert all(secret not in repr(cache) for secret in (A, Q, HIDDEN))
    turns, _, _ = review.snapshot(db, SID, 0)
    current = next(t for t in turns if t["id"] == merged["id"])
    review.edit(
        db,
        SID,
        {
            "turn_id": current["id"],
            "segment_id": 0,
            "expected_rev": 0,
            "stamp": current["stamp"],
            "speaker_id": "s1",
            "text": "校订后的回答。",
        },
    )
    updated = page(db, turn_id=merged["id"])
    assert (updated["edit_rev"], updated["watermark_seq"]) == (1, mark)
    assert answer(db)["answer_text"] == "校订后的回答。" and len(loads) == 3
    assert "校订后的回答" not in repr(db.projection.response_cache)


def test_opt_in_forecasts_are_separate_from_response_and_do_not_link_people(db):
    put(db, *dialogue(), *curve(au), *curve(au, face="f2", peak=0.1))
    legacy = page(db, perspectives=True)
    mark = legacy["watermark_seq"]
    new = page(db, perspectives=True, forecast=True)
    moments = new.pop("moments")
    assert new == legacy and "moments" not in legacy
    assert {x["owner"] for x in moments} == {"f1"}
    assert {x["label"] for x in moments} == {"眉头收紧"}
    assert set(moments[0]) == {
        "owner",
        "lane",
        "key",
        "direction",
        "at_ms",
        "start_ms",
        "end_ms",
        "label",
    }
    assert page(db, face="f2", forecast=True)["moments"] == []
    assert not answer(db, forecast=True)["linked"]
    assert db.session(SID)["watermark_seq"] == mark
    assert legacy == page(db, perspectives=True)


def test_forecast_for_final_half_second_of_page_does_not_disappear(db, monkeypatch):
    monkeypatch.setattr(responses, "PAGE", 24_000)
    put(db, *curve(au))
    prior = page(db, at_ms=23000, forecast=True)
    after = page(db, at_ms=25000, forecast=True)
    before = prior.pop("moments")
    assert before[-1]["at_ms"] == 23500
    assert prior == page(db, at_ms=23000)
    assert after["from_ms"] == 24_000
    observed = before + [p for p in after["moments"] if p["at_ms"] >= 24000]
    monkeypatch.setattr(responses, "PAGE", 600_000)
    assert observed == page(db, forecast=True)["moments"]


def test_hint_is_read_only_revision_checked_and_respects_rejection(db):
    put(db, line(0, 1400, "is everything ready"), line(1500, 2250, "yes", "s2"))
    rows, edits, _ = review.snapshot(db, SID, 0)
    q, a = rows
    query = {"turn_id": a["id"], "segment_id": 0, "expected_rev": 0, "stamp": a["stamp"]}
    initial = page(db)
    assert review.question_hint(db, SID, query) == {
        "answer_id": a["id"],
        "question_id": q["id"],
        "question_stamp": q["stamp"],
    }
    assert not review.question_hint(db, SID, {**query, "expected_rev": 1})
    assert not review.question_hint(db, SID, {**query, "stamp": "wrong"})
    assert review.snapshot(db, SID, 0)[:2] == (rows, edits) and page(db) == initial
    revision = review.edit(db, SID, {**query, "speaker_id": "s2", "question_id": ""})
    a = review.snapshot(db, SID, 0)[0][-1]
    assert not review.question_hint(db, SID, {**query, "stamp": a["stamp"], "expected_rev": revision})


def test_answer_unchanged_but_prompt_revised_after_selection_is_stale(db):
    put(db, line(0, 1400, "is everything ready"), line(1500, 2250, "yes", "s2"))
    q, a = review.snapshot(db, SID, 0)[0]
    query = {"turn_id": a["id"], "segment_id": 0, "expected_rev": 0, "stamp": a["stamp"]}
    proposed = review.question_hint(db, SID, query)
    put(db, line(0, 1400, "I sold the house.", rev=2))
    q2, a2 = review.snapshot(db, SID, 0)[0]
    assert q["id"] == q2["id"] and q["stamp"] != q2["stamp"] and a["stamp"] == a2["stamp"]
    edit = dict(
        **query,
        speaker_id="s2",
        question_id=proposed["question_id"],
        question_stamp=proposed["question_stamp"],
    )
    with pytest.raises(ServiceError, match="提问已更新"):
        review.edit(db, SID, edit)
    assert db.turn_edits(SID)["rev"] == 0
    assert review.edit(db, SID, {**edit, "question_stamp": q2["stamp"]}) == 1


def test_hint_will_not_replace_existing_candidate(db):
    put(db, line(0, 1400, "Is everything ready?"), line(1500, 2250, "yes", "s2"))
    a = review.snapshot(db, SID, 0)[0][-1]
    assert answer(db)["pair_status"] == "candidate"
    query = {"turn_id": a["id"], "segment_id": 0, "expected_rev": 0, "stamp": a["stamp"]}
    assert review.question_hint(db, SID, query) is None


def test_ephemeral_signals_are_not_retained_in_the_response_cache(db):
    req = db.session(SID)["request"]
    req["retention"]["signals"] = False
    db.update(SID, request=req)
    put(db, *dialogue(), *curve(au))
    assert answer(db)["status"] == "change"
    assert db.projection.response_cache is None


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"segment": -1},
        {"segment": False},
        {"segment": 0, "at_ms": -1},
        {"segment": 0, "at_ms": 1.5},
        {"segment": 0, "turn_id": "not a valid id"},
        {"segment": 0, "face": "s1"},
        {"segment": 0, "face": "f0"},
        {"segment": 0, "unsupported": 1},
    ],
)
def test_invalid_page_parameters_fail_before_opening_the_projection(db, args):
    with pytest.raises(ValidationError):
        responses.read(db, SID, args)
    assert db.projection is None


def test_silent_short_clip_stays_reviewable_without_a_transcript(db):
    db.update(SID, duration_ms=3500, progress_ms=3500)
    put(db, *curve(au, hi=3500, peak=0.1))
    (item,) = page(db)["items"]
    assert (item["pair_status"], item["from_ms"], item["to_ms"]) == ("window", 0, 3500)
    assert item["status"] == "warming" and not item["linked"]
    assert item["answer_text"] == item["question_text"] == ""


def test_manual_preview_can_reselect_a_padded_window_by_id_not_by_its_two_second_prefix(db):
    put(db, *curve(au, hi=40_000, peak=0.1))
    (item,) = page(db, at_ms=24_000)["items"]
    assert (item["id"], item["from_ms"], item["to_ms"]) == ("w20000", 18_000, 40_000)
    assert page(db, at_ms=18_000, turn_id="w20000")["selected"] == "w20000"
    assert page(db, turn_id="w0")["selected"] == "w0"
    assert page(db, turn_id="unknown")["selected"] is None
    args = {**selected(item), "choice": {"answer": "manual", "corrected": A, "response_id": item["id"]}}
    data = research.prepare(db, args)["data"]
    assert data["response"]["pair_status"] == "window"
    assert data["records"]["A"]["text"] == A
    with pytest.raises(ServiceError) as stale:
        research.prepare(db, {**args, "from_ms": 18_001})
    assert stale.value.error["code"] == "STALE"


def test_page_boundary_uses_answer_time_and_preserves_the_leading_question(db):
    db.update(SID, duration_ms=1_260_000, progress_ms=1_260_000)
    for q in (50_000, 598_000, 1_202_000):
        put(db, *dialogue(q))
    pages = [page(db, at_ms=t) for t in (599_999, 600_000, 1_200_000)]
    assert [(p["from_ms"], p["to_ms"]) for p in pages] == [
        (0, 600_000),
        (600_000, 1_200_000),
        (1_200_000, 1_260_000),
    ]
    assert [[w["question_ms"] for w in p["items"]] for p in pages] == [[50_000], [598_000], [1_202_000]]
    (item,) = pages[1]["items"]
    assert item["from_ms"] == 594_000
    for picked in [item["question_id"], item["id"]]:
        target = page(db, turn_id=picked, at_ms=0)
        assert target["from_ms"] == 600_000 and target["selected"] == item["id"]


def test_audio_gap_blocks_comparison_with_the_previous_continuous_run(db):
    put(db, *dialogue(), *curve(au), quality(15_000, "audio", "audio_gap"))
    item = answer(db)
    assert item["status"] == "warming" and not item["changes"]
    assert not item["deviations"]


def test_preview_includes_selected_dialogue_but_no_earlier_transcript_or_sample_times(db):
    put(db, line(0, 500, HIDDEN), *dialogue(), *curve(au), *curve(shape))
    item = answer(db)
    assert item["deviations"][0]["samples"] and item["deviations"][0]["n"] == 16
    args = preview_args(db, item)
    preview = research.prepare(db, args)
    data = preview["data"]
    assert list(data["records"]) == ["C1", "A"]
    assert [r["text"] for r in data["records"].values()] == [Q, A]
    response = data["response"]
    assert response["face"] == "f1" and not response["linked"]
    assert (response["peak_ms"], response["recovery_ms"]) == (23_500, 24_500)
    (measurement,) = response["measurements"]
    assert (measurement["value"], measurement["baseline"], measurement["supported"]) == (90, 10, True)
    assert not {"samples", "n", "key"} & measurement.keys()
    assert (
        not {"question_text", "answer_text", "series", "observations", "changes", "answer_ids"}
        & response.keys()
    )
    payload = json.dumps(data, ensure_ascii=False)
    assert HIDDEN not in payload and item["id"] not in payload
    narrow = research.prepare(db, {**args, "choice": {**args["choice"], "context": False}})
    assert list(narrow["data"]["records"]) == ["A"]
    assert narrow["stamp"] != preview["stamp"]
    assert research.prepare(db, args)["stamp"] == preview["stamp"]
    no_link = research.prepare(db, {**args, "choice": {"answer": args["choice"]["answer"]}})
    assert "response" not in no_link["data"] and no_link["stamp"] != preview["stamp"]


@pytest.mark.parametrize(
    ("delta_from", "delta_to", "change", "error"),
    [
        (1, 0, {}, "STALE"),
        (0, -1, {}, "STALE"),
        (0, 0, {"response_id": "wrong"}, "STALE"),
        (0, 0, {"speaker": "s2"}, "STALE"),
        (0, 0, {"response_id": "***"}, "STUDY"),
        (0, 0, {"response_id": "a" * 129}, "STUDY"),
    ],
)
def test_preview_rejects_even_one_ms_of_range_drift_bad_id_or_wrong_speaker(
    db, delta_from, delta_to, change, error
):
    put(db, *dialogue(), *curve(au))
    item = answer(db)
    args = preview_args(db, item, **change)
    args["from_ms"] += delta_from
    args["to_ms"] += delta_to
    with pytest.raises(ServiceError) as stale:
        research.prepare(db, args)
    assert stale.value.error["code"] == error


def test_preview_rejects_question_as_the_subject_of_the_response(db):
    put(db, *dialogue())
    item = answer(db)
    args = preview_args(db, item)
    question = next(q for q in research.catalog(db, args) if q["text"] == Q)
    args["choice"]["answer"] = question["ref"]
    with pytest.raises(ServiceError) as stale:
        research.prepare(db, args)
    assert stale.value.error["code"] == "STALE"


def test_text_only_preview_skips_optional_response_and_probe_queries(db, monkeypatch):
    put(db, *dialogue(), *curve(au))
    args = preview_args(db, answer(db), probes=False)
    # Grouping can rebuild the local transcript projection. No separate
    # study signal query, response extraction or outgoing measurements.
    db.projection = None

    def deny(*args, **kwargs):
        pytest.fail("text-only preview attempted to load optional probe data")

    monkeypatch.setattr(responses, "read", deny)
    monkeypatch.setattr(db, "iterate", deny)
    assert set(research.prepare(db, args)["data"]) == {"records"}
    args["choice"].update(answer="manual", corrected=A)
    assert set(research.prepare(db, args)["data"]) == {"records"}
    args["choice"]["question"] = "这句话遗漏了什么？"
    data = research.prepare(db, args)["data"]
    assert data["question"] == args["choice"]["question"] and data["records"]["A"]["text"] == A


@pytest.mark.parametrize(
    ("other", "supported", "changed"),
    [
        ("same", True, True),
        ("opposite", False, False),
        ("absent", None, True),
        ("other-only", None, True),
        ("other-history", None, True),
        ("other-present", None, True),
    ],
)
def test_shape_confirmation_is_specific_to_one_person_and_does_not_add_a_lane(
    db, other, supported, changed
):
    put(db, *dialogue(), *curve(au))
    if other == "same":
        put(db, *curve(shape))
    elif other == "opposite":
        # A different person moves in exactly the predicted direction.
        put(db, *curve(shape, base=0.7, peak=0.1), *curve(shape, face="f2"))
    elif other == "other-only":
        put(db, *curve(shape, face="f2", peak=0.1))
    elif other == "other-history":
        put(db, *curve(shape, hi=16_000, face="f2"), *curve(shape, lo=16_000, peak=0.1))
    elif other == "other-present":
        put(db, *curve(shape, hi=16_000), *curve(shape, lo=16_000, face="f2", peak=0.1))
    item = answer(db, face="f1")
    (r,) = item["deviations"]
    assert (r["key"], r["value"], r["baseline"]) == ("brow", 90, 10)
    assert r["supported"] is supported and r["changed"] is changed
    assert item["lanes"] == (["face"] if changed else [])
    assert item["status"] == ("change" if changed else "steady")


def test_shape_without_au_is_a_distinct_measurement_not_a_second_source(db):
    put(db, *dialogue(), *curve(shape))
    result = answer(db)
    (r,) = result["deviations"]
    assert r["key"] == "geom_brow" and r["changed"] and r["supported"] is None
    assert result["lanes"] == ["face"]


def sound(a, b, solo=True, energy=None):
    voice = {"speaker_id": "s1", "label": "neutral", "score": None, "events": []}
    if solo:
        voice["solo_ms"] = [[a, b]]
    yield Draft("audio.expression", a, voice, b, "a1")
    for t in range(a, b, 100):
        hz = 177 if 23_500 <= t < 24_500 else 120
        yield Draft("audio.vad", t, {"speech": True, "p_speech": 0.98}, t + 100, "a1")
        db = -22 if energy is None else energy(t)
        yield Draft("audio.prosody", t, {"f0_hz": hz, "rms_dbfs": db, "pause_ms": 0}, t + 100, "a1")


def test_completed_solo_turn_across_page_keeps_a_single_voice_movement(db, monkeypatch):
    put(db, line(0, 15000, HIDDEN), *sound(0, 15000, energy=lambda t: -10 if 8000 <= t < 9500 else -34))
    normal = page(db, forecast=True)
    assert any(
        x["at_ms"] == 8000 and x["owner"] == "s1" and x["label"] == "音量增大"
        for x in normal["moments"]
    )
    monkeypatch.setattr(responses, "PAGE", 8500)
    first = page(db, at_ms=4000, forecast=True)
    after = page(db, at_ms=9000, forecast=True)
    before = first.pop("moments")
    assert first == page(db, at_ms=4000)
    assert before and before + [m for m in after["moments"] if m["at_ms"] >= 8500] == normal["moments"]


@pytest.mark.parametrize(
    ("past", "current", "status"),
    [(True, True, "change"), (False, True, "warming"), (True, False, "missing")],
)
def test_speaker_specific_preview_requires_solo_support_in_both_periods(db, past, current, status):
    put(
        db,
        line(0, 12_000, HIDDEN),
        *dialogue(),
        *sound(0, 12_000, past),
        *sound(23_000, 29_000, current),
    )
    response = answer(db)
    assert response["status"] == status
    assert response["face"] is None and not response["linked"]
    data = research.prepare(db, preview_args(db, response))["data"]
    assert HIDDEN not in json.dumps(data, ensure_ascii=False)
    measures = data["response"]["measurements"]
    if status == "change":
        (pitch,) = measures
        assert (pitch["unit"], pitch["baseline"], pitch["value"]) == ("Hz", 120, 177)
        assert pitch["lane"] == "voice" and "samples" not in pitch
        assert response["recovery_ms"] == 24_500
    else:
        assert not measures


@pytest.mark.parametrize(
    ("unit", "geometry", "metric"), [("AU12", "mouthSmile", "corner"), ("AU24", "mouthPress", "press")]
)
def test_personal_shape_checks_use_the_correct_geometry_and_direction(db, unit, geometry, metric):
    # A decrease is corroborated by a smaller decrease on the second scale.
    events = dialogue()
    for t in range(0, 34_000, 250):
        lower = 23_500 <= t < 24_500
        events.append(au(t, 0.15 if lower else 0.8, key=unit))
        events.append(shape(t, 0.35 if lower else 0.5, key=geometry))
    put(db, *events)
    item = answer(db)
    (measured,) = item["deviations"]
    assert (measured["key"], measured["value"], measured["baseline"]) == (metric, 15, 80)
    assert measured["supported"] and measured["changed"]
    assert item["changes"][0]["direction"] == -1
    assert item["lanes"] == ["face"]


def test_live_review_keeps_combined_timeline_cache(db):
    from emotionscope.views import overview

    put(db, line(0, 500, HIDDEN), *dialogue(), *curve(au))
    area = selected(answer(db))
    expected = research.catalog(db, area)
    overview(db, SID, segment=None)
    cached = db.projection
    assert cached.segment is None
    assert research.catalog(db, area) == expected
    assert db.projection is cached
