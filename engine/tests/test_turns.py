"""A conversation should be intelligible without a remote model or a second inference."""

from __future__ import annotations

import pytest

from emotionscope.contracts import Retention, ServiceError
from emotionscope.core.events import Draft, quality
from emotionscope.storage.store import Store
from emotionscope.views import overview


def line(t, end, text, who="s1", rev=1):
    return Draft(
        "speech.text", t, dict(text=text, speaker_id=who, final=True, language="zh"), end, "a1", rev=rev
    )


def sound(t, end, who="s1", hz=180, db=-24, solo=None):
    yield Draft(
        "audio.expression",
        t,
        dict(
            label="neutral",
            score=None,
            events=[],
            speaker_id=who,
            solo_ms=[[t, end]] if solo is None else solo,
        ),
        end,
        "a1",
    )
    for b in range(t, end, 50):
        u = min(b + 50, end)
        yield Draft("audio.vad", b, dict(speech=True, p_speech=0.97), u, "a1")
        yield Draft(
            "audio.prosody",
            b,
            dict(f0_hz=hz(b) if callable(hz) else hz, rms_dbfs=db, pause_ms=0),
            u,
            "a1",
        )


def add(db, items, segment=0, save=True):
    db.append("talk", items, segment, Retention(signals=True, transcript=save))


def setup(db, save=True):
    db.create(
        dict(
            id="talk",
            created_ms=1,
            duration_ms=95000,
            progress_ms=95000,
            status="completed",
            segment_id=1,
            request={
                "retention": {"signals": True, "transcript": save},
                "range": {"from_ms": 0, "to_ms": None},
            },
        )
    )


@pytest.fixture()
def db(tmp_path):
    db = Store(tmp_path)
    setup(db)
    yield db
    db.close()


def turns(db, end=95000, segment=0):
    return overview(db, "talk", segment=segment, end=end)["turns"]


def test_physical_splits_do_not_cut_a_negation_or_absorb_a_short_reply(db):
    add(
        db,
        [
            line(100, 850, "我没有"),
            line(1000, 1800, "去过那里。"),
            line(1800, 2150, "哦", None),
            line(2150, 2400, "嗯", None),
            line(2400, 3100, "是的。"),
            quality(3200, "audio", "audio_gap"),
            line(3300, 3810, "等等。"),
        ],
    )
    add(db, [line(0, 100, "另一段")], 1)
    result = turns(db)
    assert [r["text"] for r in result] == ["我没有去过那里。", "哦", "嗯", "是的。", "等等。"]
    assert len(result[0]["members"]) == 2 and result[1]["speaker_id"] is None
    assert turns(db, 900)[0]["text"] == "我没有"
    assert turns(db, 900)[0]["end_ms"] == 850
    assert turns(db, segment=1)[0]["text"] == "另一段"
    add(db, [line(1000, 1800, "到过那里。", rev=2), line(1000, 1800, "过期", rev=1)])
    assert turns(db)[0]["text"] == "我没有到过那里。"
    assert turns(db)[0]["members"][1]["rev"] == 2


def test_question_timing_requires_two_voices_and_keeps_overlap_separate(db):
    add(
        db,
        [
            line(10000, 11200, "你什么时候到的？"),
            *sound(10000, 11200),
            line(12400, 13500, "九点。", "s2"),
            *sound(12400, 13500, "s2"),
            line(17000, 18500, "到哪儿？"),
            *sound(17000, 18500),
            line(18150, 19100, "门口。", "s2"),
            *sound(18150, 19100, "s2"),
            line(20000, 21000, "确定吗？"),
            quality(21500, "audio", "audio_gap"),
            line(22000, 23000, "大概。", "s2"),
        ],
    )
    q, a, _, b, _, c = turns(db)
    assert a["question_id"] == q["id"] and a["pair_status"] == "candidate"
    assert a["latency_ms"] == 1200 and a["overlap_ms"] is None
    assert b["latency_ms"] is None and b["overlap_ms"] == 350
    assert not c.get("question_id") and not c.get("latency_ms")
    assert len(turns(db, 12400)) == 1


def test_no_false_response_on_an_interjection_or_same_speaker(db):
    add(
        db,
        [
            line(1000, 2000, "能说说吗？"),
            line(2050, 2300, "哎", None),
            line(2400, 3500, "行。", "s2"),
            line(6000, 7500, "我去吗？"),
            line(8500, 9000, "我去。"),
        ],
    )
    assert all(not t.get("question_id") for t in turns(db))


def test_contour_and_history_use_voiced_solo_samples_only(db):
    for i in range(5):
        t = 6000 * i
        add(db, [line(t, t + 4500, "以前这几句话都很轻。"), *sound(t, t + 4500, hz=175 + i * 2)])
    add(
        db,
        [
            line(30000, 34000, "不同比较对象。", "s2"),
            *sound(30000, 34000, "s2", hz=420),
            line(37000, 41000, "现在我再说一遍。"),
            *sound(
                37000,
                41000,
                hz=lambda t: 450 if t < 38000 else 195 if t < 39500 else 240,
                solo=[[38000, 41000]],
            ),
            line(47000, 52000, "将来不应影响此前。"),
            *sound(47000, 52000, hz=400),
        ],
    )
    result = turns(db)
    a = result[-2]
    p = a["metrics"]["pitch"]
    assert p["n"] == 5 and p["center"] == 179 and p["value"] == 217.5
    assert p["delta"] == 38.5 and p["valid_ms"] == 3000
    assert a["contour"]["from"] == 195 and a["contour"]["to"] == 240
    assert result[4]["metrics"]["pitch"]["status"] == "warming_up"
    assert result[5]["metrics"]["pitch"]["n"] == 0
    assert a == turns(db, 42000)[-1]
    assert result[-1]["metrics"]["energy"]["status"] == "flat_reference"


def test_silence_mixed_or_no_face_has_no_invented_score(db):
    add(
        db,
        [
            line(0, 4000, "这次不清楚。", None),
            *sound(0, 4000, None, hz=None, solo=[]),
            line(5000, 5400, "好。"),
            *sound(5000, 5400, hz=None),
        ],
    )
    a, b = turns(db)
    assert not a.get("contour") and not a.get("metrics")
    assert not b["metrics"].get("pitch") and not b["metrics"].get("rate")
    assert not a.get("face_id") and not b.get("face_id")


def revise(db, t, rev=0, **fields):
    from emotionscope.analysis.review import edit

    return edit(
        db,
        "talk",
        dict(
            turn_id=t["id"],
            stamp=t["stamp"],
            expected_rev=rev,
            segment_id=0,
            speaker_id=t["speaker_id"],
            **fields,
        ),
    )


def test_human_confirmed_baseline_only_counts_the_previous_five_answers(db):
    for i, delay in enumerate((400, 500, 600, 700, 800, 1200)):
        a = i * 2000 if i < 5 else 10200
        b = a + 1000 + delay
        add(
            db,
            [
                line(a, a + 1000, "谁？"),
                *sound(a, a + 1000),
                line(b, b + 200, "我。", "s2"),
                *sound(b, b + 200, "s2"),
            ],
        )
    assert turns(db)[-1]["metrics"]["response"]["n"] == 0
    for i in range(5):
        t = turns(db)[2 * i + 1]
        assert revise(db, t, i, question_id=t["question_id"]) == i + 1
    r = turns(db)[-1]
    assert r["start_ms"] == 12400
    metric = r["metrics"]["response"]
    assert [metric[k] for k in ("value", "center", "mad", "delta", "delta_pct", "n")] == [
        1200,
        600,
        100,
        600,
        100,
        5,
    ]
    assert metric["robust_z"] == pytest.approx(4.046944556859572)
    assert len(metric["sample_ids"]) == 5
    revise(db, turns(db)[3], 5, undo=True)
    assert turns(db)[-1]["metrics"]["response"]["status"] == "warming_up"


def test_edit_undo_reopen_scope_and_hidden_transcript(tmp_path):
    from emotionscope.analysis.review import edit

    for save in (True, False):
        store = Store(tmp_path)
        setup(store, save)
        box = dict(xywh=[0.2, 0.3, 0.15, 0.15], det_score=0.99)
        add(
            store,
            [
                line(1000, 2000, "名字？"),
                line(2100, 3300, "老。", None),
                line(4000, 5200, "有声。", "s2"),
                *[Draft("face.box", t, box, track="f2") for t in range(2100, 2550, 100)],
                quality(2550, "vision", "scene_cut"),
                Draft("face.box", 2850, box, track="f1"),
            ],
            save=save,
        )
        q, a, _ = turns(store)
        changes = dict(
            turn_id=a["id"],
            stamp=a["stamp"],
            expected_rev=0,
            segment_id=0,
            text="小王。",
            speaker_id="s2",
            question_id=q["id"],
            face_id="f2",
            face_range=[2200, 3000],
        )
        assert edit(store, "talk", changes) == 1
        with pytest.raises(ServiceError) as ex:
            edit(store, "talk", changes)
        assert ex.value.status == 409
        fixed = turns(store)[1]
        assert fixed["original"] == "老。" and fixed["text"] == "小王。"
        assert fixed["face_ranges"] == [[2200, 2550]] and fixed["pair_status"] == "confirmed"
        assert not store.reports("talk")
        store.close()
        store = Store(tmp_path)
        if save:
            assert turns(store)[1] == fixed
            revise(store, fixed, 1, undo=True)
            assert turns(store)[1] == a
            edit(store, "talk", {**changes, "expected_rev": 2})
            add(store, [line(2100, 3300, "原话更新。", None, rev=2)])
            assert turns(store)[1]["stale"] and turns(store)[1]["text"] == "原话更新。"
        else:
            assert not turns(store) and not store.turn_edits("talk")["items"]
        store.delete("talk")
        assert not store.turn_edits("talk")["items"]
        store.close()


def test_turns_require_session_permission_and_input_topics(db):
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from emotionscope.api import make_app
    from emotionscope.access import Tokens, TURN_TOPICS
    from emotionscope.commands import Commands

    add(db, [line(0, 1000, "第一句"), line(2500, 3500, "第二句", "s2")])
    tokens = Tokens()
    cli = SimpleNamespace(permissions=["read", "transcript", "turns"], topics=list(TURN_TOPICS))
    service = SimpleNamespace(store=db, settings=SimpleNamespace(cli=cli))
    host = TestClient(make_app(service, tokens), base_url="http://127.0.0.1/api/v1/")
    path = "sessions/talk/turns"

    def grant(perms=cli.permissions, topics=cli.topics):
        host.headers["Authorization"] = "Bearer " + tokens.issue(
            sessions=["talk"], permissions=perms, topics=topics
        )

    for perms, topics in [
        (["read", "transcript"], cli.topics),
        (["read", "turns"], cli.topics),
        (cli.permissions, ["face.action"]),
    ]:
        grant(perms, topics)
        res = host.get(path)
        assert res.status_code == 403 and "第一句" not in res.text
    grant()
    assert host.get("sessions/other/turns").status_code == 403
    assert host.get(path + "?segment_id=3").status_code == 404
    assert host.get(path + "?to_ms=400").json()["data"] == []
    res = host.get(path + "?limit=1").json()
    assert res["data"] == turns(db)[:1]
    cursor = res["meta"]["next_cursor"]
    assert host.get(path, params={"cursor": cursor}).json()["data"] == turns(db)[1:]
    commands = Commands.__new__(Commands)
    commands.svc = service
    assert commands.call("turns", {"id": "talk"}, False) == host.get(path).json()
    with pytest.raises(ServiceError):
        commands.call("edit_turn", {"id": "talk"}, False)
    revise(db, turns(db)[0], text="修订。")
    assert host.get(path, params={"cursor": cursor}).status_code == 410
    tokens.revoke()
    assert host.get(path).status_code == 401


def test_a_missing_block_cannot_make_a_sparse_sample_look_clean(db):
    rows = [
        line(0, 1000, "这一句只有半秒有效。"),
        *[d for d in sound(0, 1000) if d.start < 500],
        line(2000, 3000, "这句话完整。"),
        *sound(2000, 3000),
    ]
    add(db, rows)
    sparse, normal = turns(db)
    assert sparse["metrics"]["pitch"]["coverage"] == 0.5
    assert sparse["metrics"]["pitch"]["status"] == "insufficient_coverage"
    assert normal["metrics"]["pitch"]["n"] == 0
    # Delayed completion invalidates the cached comparison at exactly this boundary.
    add(db, [d for d in sound(0, 1000) if d.start >= 500])
    assert turns(db)[1]["metrics"]["pitch"]["n"] == 1


def test_confirming_a_face_stops_at_cuts_or_missing_track(db):
    box = dict(xywh=[0.2, 0.2, 0.3, 0.4], det_score=0.97)
    add(
        db,
        [
            line(0, 2500, "那是哪天？"),
            quality(2600, "audio", "audio_gap"),
            line(3000, 5200, "就是周一。", "s2"),
            *[
                Draft("face.box", t, box, track="f2")
                for t in (3010, 3110, 3170, 3270, 3370, 3510, 3700, 4600, 4700)
            ],
            quality(3160, "vision", "scene_cut"),
        ],
    )
    q, a = turns(db)
    with pytest.raises(ServiceError, match="音频缺口"):
        revise(db, a, question_id=q["id"])
    revise(db, a, face_id="f2")
    assert turns(db)[1]["face_ranges"] == [[3010, 3160]]
    revise(db, a, 1, face_id="f2", face_range=[3250, 5000])
    assert turns(db)[1]["face_ranges"] == [[3250, 3920]]
    revise(db, a, 2, undo=True)
    assert turns(db)[1]["face_ranges"] == [[3010, 3160]]


@pytest.mark.parametrize(
    "spans", [[[0, 401]], [[0, 200], [150, 250]], [[200, 200]], [[50]], [[250, 300], [10, 29]]]
)
def test_reject_broken_solo_ranges(spans):
    from pydantic import ValidationError

    row = next(sound(0, 400, solo=spans))
    with pytest.raises(ValidationError):
        row.event("talk", 0, 1)


def test_review_uses_the_exact_corrected_sentence_and_invalidates_old_selection(db):
    from emotionscope.research import catalog, prepare

    add(
        db,
        [
            line(0, 1300, "你去过吗？"),
            line(2000, 2600, "我没有", "s2"),
            line(2690, 3500, "去过那里。", "s2"),
        ],
    )
    target = dict(id="talk", segment=0, from_ms=0, to_ms=4600, grouped=True)
    prior, answer = catalog(db, target)
    assert answer["text"] == "我没有去过那里。"
    assert answer["question_ref"] == prior["ref"]
    assert "question_ref" not in catalog(db, {**target, "from_ms": 1400})[0]
    assert catalog(db, {**target, "to_ms": 2650}) == [prior]
    choice = dict(answer=answer["ref"], prior=prior["ref"])
    preview = prepare(db, {**target, "choice": choice})
    assert preview["data"]["records"]["A"]["text"] == answer["text"]
    assert "question_ref" not in preview["data"]["records"]["A"]
    revise(db, turns(db)[1], text="我没有在周一去过那里。")
    with pytest.raises(ServiceError) as err:
        prepare(db, {**target, "choice": choice})
    assert err.value.error["code"] == "STALE"
    assert catalog(db, target)[1]["text"] == "我没有在周一去过那里。"
    assert [r["text"] for r in catalog(db, {**target, "grouped": False})] == [
        "你去过吗？",
        "我没有",
        "去过那里。",
    ]


def test_research_uses_the_same_voice_boundaries_as_playback(db):
    from emotionscope.research import catalog, prepare

    add(
        db,
        [
            line(0, 1000, "你是谁？"),
            *sound(0, 1000, solo=[[40, 950]]),
            line(1300, 2000, "小王。", "s2"),
            *sound(1300, 2000, "s2", solo=[[1360, 1980]]),
        ],
    )
    target = dict(id="talk", segment=0, from_ms=0, to_ms=2100, grouped=True)
    prior, answer = catalog(db, target)
    choice = dict(answer=answer["ref"], prior=prior["ref"])
    preview = prepare(db, {**target, "choice": choice})
    assert preview["data"]["voice_gap_ms"] == turns(db)[1]["latency_ms"] == 410
    assert "interval_ms" not in preview["data"]


def test_cached_seeks_equal_new_projections_and_handle_late_corrections(db):
    rows = [
        line(0, 1300, "你说呢？"),
        *sound(0, 1300),
        line(2000, 2600, "没有", "s2"),
        *sound(2000, 2600, "s2"),
        line(2800, 3600, "没有问题。", "s2"),
        *sound(2800, 3600, "s2"),
        line(5000, 5800, "哦"),
        *sound(5000, 5800),
    ]
    add(db, rows)

    def check():
        for stop in (6000, 5200, 2000, 3100, 3600, 200, 6000, 2601, 3601):
            warm = turns(db, stop)
            db.projection = None
            assert warm == turns(db, stop)

    check()
    r = turns(db)[1]
    revise(db, r, text="我说没有问题。")
    check()
    add(
        db,
        [
            Draft("audio.prosody", t, dict(f0_hz=300, rms_dbfs=-30, pause_ms=0), t + 50, "a1", rev=2)
            for t in range(2000, 3600, 50)
        ],
    )
    assert turns(db)[1]["metrics"]["pitch"]["value"] == 300
    check()
    add(db, [line(2500, 3900, "先等一下。", "s1"), line(3650, 3800, "对。", "s2")])
    assert all(not t["metrics"].get("pitch") for t in turns(db) if 2000 <= t["start_ms"] < 3900)
    check()


def test_late_lines_preserve_edit_boundaries_until_undo(db):
    add(db, [line(1200, 2100, "原文。")])
    initial = turns(db)[0]
    revise(db, initial, text="校订。")
    add(db, [line(0, 1100, "前半句，"), line(2200, 2700, "后半句。")])
    before, edit, after = turns(db)
    assert edit["id"] == initial["id"] and edit["text"] == "校订。"
    assert [before["text"], after["text"]] == ["前半句，", "后半句。"]
    revise(db, edit, 1, undo=True)
    assert [r["text"] for r in turns(db)] == ["前半句，原文。后半句。"]


def test_late_cut_and_changed_assignments_invalidate_the_saved_study(db):
    from emotionscope.research import catalog, prepare

    box = dict(xywh=[0.2, 0.2, 0.3, 0.4], det_score=0.97)
    add(
        db,
        [
            line(0, 850, "去哪儿？"),
            line(1000, 3000, "回家。", "s2"),
            *[Draft("face.box", t, box, track=f) for t in range(1000, 3000, 100) for f in ("f1", "f2")],
        ],
    )
    q, a = turns(db)
    revise(db, a, face_id="f1", question_id=q["id"])
    target = dict(id="talk", segment=0, from_ms=0, to_ms=4000, grouped=True)
    prior, answer = catalog(db, target)
    assert turns(db)[1]["face_ranges"] == [[1000, 3000]]
    choice = dict(answer=answer["ref"], prior=prior["ref"], face="f1", linked=True)
    assert prepare(db, {**target, "choice": choice})["data"]["linked"]
    add(db, [quality(1850, "vision", "scene_cut")])
    clipped = turns(db)[1]
    assert clipped["face_changed"] and clipped["face_ranges"] == [[1000, 1850]]
    with pytest.raises(ServiceError) as exc:
        prepare(db, {**target, "choice": choice})
    assert exc.value.error["code"] == "STALE"
    shortened = catalog(db, target)[1]
    revise(db, clipped, 1, face_id="f2", question_id="")
    assert shortened["ref"] != catalog(db, target)[1]["ref"]
    revised = turns(db)[1]
    assert not revised["question_id"] and revised["face_id"] == "f2"
    revise(db, revised, 2, undo=True)
    assert turns(db)[1] == clipped
