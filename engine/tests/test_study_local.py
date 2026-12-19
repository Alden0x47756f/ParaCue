"""Synthetic journal tests for the local study view and optional statement review."""

import json

import pytest

from emotionscope import research
from emotionscope.analysis import reaction
from emotionscope.contracts import Retention, ServiceError
from emotionscope.core.events import Draft, quality
from emotionscope.storage.store import Store

SID = "study_test"
CLIP = {"id": SID, "segment": 0, "from_ms": 8000, "to_ms": 9000}
MANUAL = {"answer": "manual", "corrected": "  我没说过周一会到。  "}


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path)
    db.create(
        {
            "id": SID,
            "created_ms": 1,
            "kind": "video",
            "status": "completed",
            "progress_ms": 50000,
            "duration_ms": 50000,
            "segment_id": 0,
            "request": {
                "retention": {"signals": True, "transcript": True},
                "range": {"from_ms": 0, "to_ms": None},
            },
        }
    )
    try:
        yield db
    finally:
        db.close()


def put(store, *events, segment=0):
    return store.append(SID, events, segment, Retention(signals=True, transcript=True))


def face(t, track="f1", *, happy=0.1, smile=0.2):
    # Raw Py-Feat always leads with happy. Conv16 and Deep32 can disagree
    # both with it and with each other.
    scores = {"angry": 0, "disgust": 0, "fear": 0, "happy": happy, "neutral": 1 - happy, "sad": 0}
    point = {"from_ms": t - 800, "to_ms": t, "scores": scores}
    data = {
        "top": "happy",
        "scores": {"happy": 1.0},
        "temporal": dict(**point, model="conv16-v1", top=max(scores, key=scores.get)),
    }
    if smile is not None:
        data["dynamics"] = dict(
            **point,
            model="deep32-anchored-v1",
            smile=smile,
            direction=[0.2, 0.6, 0.2],
            adjusted_smile=0.05,
        )
    return Draft("face.expression", t, data, track=track, source="pyfeat-2.8")


def hold(start, end, track="f1", rev=1):
    return Draft(
        "body.action", start, {"kind": "hand_at_chin", "samples": rev + 2}, end, track, rev=rev
    )


def study(store, *, area=CLIP, **choice):
    return research.prepare(store, {**area, "choice": {**MANUAL, **choice}})


def test_personal_reference_excludes_the_last_second_other_faces_and_future(store):
    # 30 seconds of history, including a one-second holdout. A dense, unusual
    # second should have the same weight as any other qualifying second.
    area = {**CLIP, "from_ms": 40000, "to_ms": 41000}
    put(
        store,
        *(face(t, happy=0.96 if t >= 39000 else 0.1) for t in range(9000, 40000, 200)),
        *(face(t, "f2", happy=0.97) for t in range(33000, 40000, 200)),
        *(face(t, happy=0.99) for t in range(18001, 19000, 5)),
        *(face(t, happy=0.6) for t in range(40000, 41000, 200)),
        *(face(t, happy=0.98) for t in range(41000, 44000, 200)),
    )
    result = reaction.observe(store, SID, area)
    ref = result["personal"]
    assert (ref["from_ms"], ref["to_ms"], ref["n"]) == (10000, 39000, 29)
    assert ref["center"]["happy"] == 0.1
    assert ref["current"]["happy"] == 0.6
    assert {r["key"]: r["delta"] for r in ref["changes"]} == {"happy": 0.5, "neutral": -0.5}
    assert [(p["from_ms"], p["to_ms"], p["n"]) for p in result["phases"]] == [
        (37000, 40000, 15),
        (40000, 41000, 5),
        (41000, 44000, 15),
    ]
    assert result["phases"][2]["scores"]["happy"] == 0.98


def test_personal_requires_five_blocks_and_respects_individual_variability(store):
    def block(i, happy):
        return [face(t, happy=happy, smile=None) for t in range(i * 1000, (i + 1) * 1000, 200)]

    for i, happy in enumerate([0.25, 0.4, 0.55, 0.7, 0.9, 0.65], start=3):
        put(store, *block(i, happy))
    early = reaction.observe(store, SID, CLIP)["personal"]
    assert early["n"] == 4 and not early["center"] and not early["changes"]
    put(store, *block(2, 0.1))
    ready = reaction.observe(store, SID, CLIP)["personal"]
    # Delta of .25 clears the fixed .15 threshold but not the threshold
    # computed from five blocks with a median absolute deviation of .15.
    assert ready["n"] == 5 and ready["center"]["happy"] == 0.4
    assert ready["current"]["happy"] == 0.65 and ready["changes"] == []
    assert "smile" not in ready["center"]


@pytest.mark.parametrize(
    "boundary",
    ["lost_before", "cut_during", "gap_during", "new_track_before", "new_track", "new_track_during"],
)
def test_breaks_do_not_turn_a_previous_shot_into_a_personal_baseline(store, boundary):
    store.update(SID, face_aliases={"f7": "f1", "f8": "f1"})
    switch = {"new_track_before": 6100, "new_track": 8000, "new_track_during": 8300}.get(boundary, 9000)

    def raw(t):
        return "f7" if t < switch else "f8"

    put(store, *(face(t, raw(t)) for t in range(1000, 8000, 200)))
    if boundary == "lost_before":
        put(store, Draft("face.box", 6100, track="f7", status="unavailable", reason="face_lost"))
    if boundary == "cut_during":
        put(store, quality(8300, "scene", "scene_cut"))
    put(
        store,
        *(
            face(t, raw(t), happy=0.82)
            for t in range(8000, 9000, 200)
            if not (boundary == "gap_during" and t == 8400)
        ),
    )
    result = reaction.observe(store, SID, {**CLIP, "face": raw(8800)})
    assert result["face"] == "f1"
    ref = result["personal"]
    assert ref["current"]["happy"] == 0.82 and not ref["center"] and not ref["changes"]
    if boundary == "cut_during":
        assert "gap" in result["flags"]


def test_stable_smile_is_visible_even_at_baseline_and_overlap_uses_source_time(store):
    put(store, *(face(t, smile=0.85) for t in range(1000, 9000, 200)))
    steady = reaction.observe(store, SID, CLIP)
    assert not steady["personal"]["changes"]
    assert steady["title"] == "笑容持续出现"
    assert steady["counts"] == {"face": 1}
    assert steady["marks"][0]["kind"] == "smile"
    assert steady["marks"][0]["tip"] and steady["marks"][0]["to_ms"] == 8801
    # Two overlapping voice labels are not two independent lengths of time.
    for t, label, speaker in [(8200, "angry", "s1"), (8400, "sad", "s2")]:
        put(
            store,
            Draft(
                "audio.expression",
                t,
                {"label": label, "score": 0.9, "events": [], "speaker_id": speaker},
                8600,
                "a1",
            ),
        )
    conflict = reaction.observe(store, SID, CLIP)
    assert conflict["speakers"] == ["s1", "s2"]
    assert "笑容" in conflict["title"] and "语气" in conflict["title"]
    assert "0.40 秒" in conflict["meaning"]
    assert conflict["counts"] == {"face": 1, "audio": 2}


def test_smile_spans_do_not_bridge_aliases_shot_boundaries_or_missing_frames(store):
    store.update(SID, face_aliases={"f7": "f1", "f8": "f1"})
    put(
        store,
        face(8000, "f7", smile=0.8),
        face(8100, "f8", smile=0.7),
        face(8360, "f8", smile=0.9),
        quality(8410, "scene", "scene_cut"),
        face(8450, "f8", smile=0.9),
        face(8500, "f8", smile=None),
        face(8600, "f8", smile=0.85),
        face(8861, "f8", smile=0.9),
        face(8910, "f8", smile=0.91),
    )
    result = reaction.observe(store, SID, {**CLIP, "face": "f7"})
    preview = study(store, face="f8")["data"]
    assert result["face"] == preview["face"] == "f1"
    for rows in (result["marks"], preview["cues"]):
        assert [(r["kind"], r["from_ms"], r["to_ms"]) for r in rows] == [
            ("smile", 8100, 8361),
            ("smile", 8861, 8911),
        ]
    assert all("tip" not in cue for cue in preview["cues"])


def test_scene_cut_at_the_same_timestamp_as_a_positive_sample_breaks_the_pair(store):
    # The journal orders equal timestamps by event ID. An expression can
    # therefore be read before a scene marker written at that same instant.
    put(
        store,
        face(8000, smile=0.9),
        quality(8200, "scene", "scene_cut"),
        face(8200, smile=0.9),
        face(8400, smile=0.9),
        face(8600, smile=0.9),
    )
    result = reaction.observe(store, SID, CLIP)
    assert "gap" in result["flags"]
    assert [(m["from_ms"], m["to_ms"]) for m in result["marks"]] == [(8200, 8601)]


def test_missing_selected_person_does_not_turn_a_single_face_into_a_crowd(store):
    put(store, face(8100), hold(8010, 8990))
    absent = reaction.observe(store, SID, {**CLIP, "face": "f9"})
    assert absent["faces"] == ["f1"] and absent["face"] is None
    assert "absent" in absent["flags"] and "multiple" not in absent["flags"]
    assert "未出镜" in absent["title"] and not absent["marks"]


def test_local_observation_separates_visible_people_without_reading_words(store, monkeypatch):
    put(
        store,
        *(face(t, "f1", smile=0.8) for t in range(8000, 9000, 200)),
        *(face(t, "f2") for t in range(8000, 9000, 200)),
        hold(8010, 8890, track="f2"),
        Draft("speech.text", 8100, {"text": "不应读入", "language": "zh", "final": True}, 8700, "a1"),
    )
    original = store.iterate

    def only_signals(sid, query, **options):
        assert query.topics and "speech.text" not in query.topics
        return original(sid, query, **options)

    monkeypatch.setattr(store, "iterate", only_signals)
    auto = reaction.observe(store, SID, CLIP)
    assert auto["face"] is None and "multiple" in auto["flags"] and not auto["marks"]
    assert reaction.observe(store, SID, {**CLIP, "face": "f1"})["counts"] == {"face": 1}
    assert reaction.observe(store, SID, {**CLIP, "face": "f2"})["counts"] == {"body": 1}
    absent = reaction.observe(store, SID, {**CLIP, "face": "f3"})
    assert "absent" in absent["flags"] and not absent["marks"]


def test_holds_use_latest_revision_clip_both_edges_and_keep_alternatives_local(store):
    put(store, face(8100), hold(7200, 8120), hold(7600, 9200, track="f2"))
    before = reaction.observe(store, SID, CLIP)
    assert [m["to_ms"] for m in before["marks"]] == [8120]
    put(
        store,
        hold(7200, 9500, rev=5),
        Draft(
            "face.action",
            8750,
            {"kind": "lip_press", "peak_ms": 9030, "strength": 0.72, "evidence": ["AU24"]},
            9150,
            "f1",
        ),
    )
    result = reaction.observe(store, SID, CLIP)
    assert result["watermark_seq"] > before["watermark_seq"]
    assert result["counts"] == {"body": 1, "face": 1}
    body, lip = result["marks"]
    assert (body["from_ms"], body["to_ms"], body["continued"]) == (8000, 9000, True)
    assert body["highlight"] and "手靠下巴" in result["title"] and "支撑" in result["meaning"]
    assert lip["brief"] and lip["at_ms"] == 8999 and lip["to_ms"] == 9000
    assert "发音" in lip["tip"]
    data = study(store)["data"]
    assert len(data["cues"]) == 2
    assert data["windows"]["during"]["body"] == [
        {"kind": "hand_at_chin", "from_ms": 8000, "to_ms": 9000}
    ]
    assert all("highlight" not in c and "tip" not in c for c in data["cues"])
    put(store, hold(7200, 7900, rev=6))
    assert reaction.observe(store, SID, CLIP)["counts"] == {"face": 1}
    assert "body" not in study(store)["data"]["windows"]["during"]


def test_observation_and_personal_history_share_one_committed_watermark(store, monkeypatch):
    put(store, *(face(t) for t in range(1000, 9000, 200)), hold(7200, 8120))
    stamp = store.session(SID)["watermark_seq"]
    original = store.iterate

    def while_playing(sid, query, **options):
        yield from original(sid, query, **options)
        if store.session(SID)["watermark_seq"] == stamp:
            # Mimic a late cut and a posture revision arriving between reads.
            put(store, quality(6100, "scene", "scene_cut"), hold(7200, 9500, rev=2))

    monkeypatch.setattr(store, "iterate", while_playing)
    first = reaction.observe(store, SID, CLIP)
    assert first["watermark_seq"] == stamp and first["personal"]["center"]
    assert first["marks"][0]["to_ms"] == 8120
    later = reaction.observe(store, SID, CLIP)
    assert later["watermark_seq"] > stamp and not later["personal"]["center"]
    assert later["marks"][0]["to_ms"] == 9000


def test_segment_selection_does_not_borrow_previous_run_or_unplayed_tail(store):
    store.update(
        SID,
        segment_id=1,
        status="paused",
        progress_ms=9000,
        played_segments={"0": [0, 10000], "1": [8000, 9600]},
    )
    put(store, *(face(t, smile=0.94) for t in range(1000, 9000, 200)), hold(7400, 9500))
    put(store, *(face(t) for t in range(8000, 9000, 200)), segment=1)
    area = {**CLIP, "segment": 1}
    observed = reaction.observe(store, SID, area)
    assert observed["personal"]["n"] == 0 and not observed["marks"]
    assert "cues" not in study(store, area=area)["data"]
    for bad in [{"segment": 2}, {"from_ms": 7999}, {"to_ms": 9001}]:
        region = {**area, **bad}
        with pytest.raises(ServiceError) as exc:
            reaction.observe(store, SID, region)
        assert exc.value.error["code"] == "RANGE"
        with pytest.raises(ServiceError):
            study(store, area=region, probes=False)


def test_optional_probe_excerpt_is_bounded_without_truncating_local_history(store):
    area = {**CLIP, "to_ms": 45000}
    put(store, face(8100), *(hold(t, t + 650) for t in range(8000, 45000, 1000)))
    result = reaction.observe(store, SID, area)
    assert len(result["marks"]) == 37
    preview = study(store, area=area)["data"]
    assert len(preview["cues"]) == 32 and preview["cues_total"] == 37
    assert [r["at_ms"] for r in preview["cues"]] == [r["at_ms"] for r in result["marks"][:32]]


def test_manual_text_only_never_fetches_signals_or_an_existing_review(store, monkeypatch):
    put(store, face(8100), hold(8000, 8980))
    store.save_report(
        SID, "review", {"segment": 0, "from_ms": 8100, "to_ms": 8900, "summary": "不应发出"}
    )

    def blocked(*args, **kwargs):
        pytest.fail("A text-only manual review must not load observations, an old review, or captions.")

    monkeypatch.setattr(store, "iterate", blocked)
    monkeypatch.setattr(store, "emotion_review", blocked)
    preview = study(store, probes=False, include_review=True)
    assert preview["faces"] == []
    assert preview["data"] == {
        "records": {
            "A": {
                "manual": True,
                "text": "我没说过周一会到。",
                "speaker": None,
                "from_ms": 8000,
                "to_ms": 9000,
            }
        }
    }
    assert preview["stamp"] == study(store, probes=False)["stamp"]
    assert preview["stamp"] != study(store, probes=False, corrected="我说过周一会到。")["stamp"]
    with pytest.raises(ServiceError) as exc:
        study(store, probes=False, corrected="   ")
    assert exc.value.error["code"] == "STUDY"


def test_review_full_grouped_context_in_time_order(store, monkeypatch):
    from emotionscope.analysis import review

    rows = [
        {
            "id": str(i),
            "stamp": str(i),
            "start_ms": i * 1000,
            "end_ms": i * 1000 + 900,
            "speaker_id": f"s{1 + i % 2}",
            "text": str(i) + "原文" * 500,
        }
        for i in range(16)
    ]
    monkeypatch.setattr(review, "snapshot", lambda *_: (rows, None, None))
    area = {**CLIP, "from_ms": 500, "to_ms": 15500, "grouped": True}
    lines = research.catalog(store, area)
    choice = {"answer": lines[7]["ref"], "prior": lines[1]["ref"], "corrected": "校订", "probes": False}
    args = {**area, "choice": choice}
    preview = research.prepare(store, args)
    wire = research.payload(preview["data"])
    assert len(wire.encode()) > 32768
    records = json.loads(wire)["records"]
    assert [r["text"] for r in records.values()] == [r["text"] for r in rows[1:15]]
    assert records["A"]["corrected"] == "校订"
    assert records["P"]["text"] == rows[2]["text"]
    rows[14]["text"] = "新结尾"
    assert research.prepare(store, args)["stamp"] != preview["stamp"]


def test_optional_emotion_review_requires_overlap_same_segment_and_explicit_choice(store):
    put(
        store,
        Draft(
            "speech.text",
            8200,
            {"text": "我没说过。", "language": "zh", "speaker_id": "s1", "final": True},
            8700,
            "a1",
        ),
    )
    (line,) = research.catalog(store, CLIP)
    args = {**CLIP, "choice": {"answer": line["ref"]}}
    default = research.prepare(store, args)
    args["choice"]["include_review"] = True
    base = {
        "segment": 0,
        "from_ms": 8150,
        "to_ms": 8650,
        "summary": "可能在斟酌措辞。",
        "moments": [],
        "private": "不外发",
    }
    for invalid in (
        None,
        {"segment": 1},
        {"from_ms": 7900},
        {"to_ms": 8200},
        {"from_ms": 8700, "to_ms": 8950},
    ):
        if invalid is not None:
            store.save_report(SID, "review", {**base, **invalid})
        with pytest.raises(ServiceError) as exc:
            research.prepare(store, args)
        assert exc.value.error["code"] == "STALE"
    store.save_report(SID, "review", base)
    preview = research.prepare(store, args)
    assert preview["data"]["emotion_review"] == {
        k: base[k] for k in ("from_ms", "to_ms", "summary", "moments")
    }
    assert preview["stamp"] != default["stamp"]
    store.save_report(SID, "study", {"finding": {"kind": "open"}})
    assert store.emotion_review(SID) == base
    args["choice"]["include_review"] = False
    assert research.prepare(store, args) == default


def reply(decision=None):
    result = {
        "finding": {
            "kind": "open",
            "reason": "缺少日期记录。",
            "reading": "可能在斟酌措辞，也可能是闭唇发音。",
            "evidence": [{"ref": "A", "quote": "没说过"}],
        }
    }
    if decision is not None:
        result["signals"] = {
            "decision": decision,
            "reason": "手部动作与原话重合。" if decision == "use" else "没有足够的可用观测。",
        }
    return result


def test_reading_is_independent_of_signal_use_and_observations_are_not_citations(store):
    put(store, face(8120), hold(8000, 8990))
    observed = study(store)["data"]
    words = study(store, probes=False)["data"]
    for data in [observed, words]:
        for decision in ["ignore", "absent", None]:
            received = research.parse_research(json.dumps(reply(decision)), data)
            assert received["finding"]["reading"] == reply(decision)["finding"]["reading"]
            assert received["finding"]["evidence"][0]["quote"] == "我没说过周一会到。"
            if decision:
                assert received["signals"]["decision"] == decision
    deliberate = reply("use")
    received = research.parse_research(json.dumps(deliberate), observed)
    assert received["finding"]["reading"] == deliberate["finding"]["reading"]
    text_only = research.parse_research(json.dumps(deliberate), words)
    assert "signals" not in text_only
    assert text_only["finding"]["reading"] == deliberate["finding"]["reading"]
    empty_reason = reply("ignore")
    empty_reason["signals"]["reason"] = "  "
    assert research.parse_research(json.dumps(empty_reason), observed)["signals"]["reason"] == ""
    borrowed = reply("use")
    borrowed["finding"].update(kind="support")
    borrowed["finding"]["evidence"].append({"ref": "emotion_review", "quote": "支持"})
    for response, data in [
        (reply("maybe"), observed),
        (borrowed, {**observed, "emotion_review": {"summary": "支持"}}),
    ]:
        with pytest.raises(ServiceError) as exc:
            research.parse_research(json.dumps(response), data)
        assert exc.value.error["code"] == "FORMAT"
