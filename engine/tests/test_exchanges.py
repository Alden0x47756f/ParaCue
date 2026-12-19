"""Synthetic, corrected transcript snapshots, no database, model or media."""

from __future__ import annotations

from copy import deepcopy

import pytest

from emotionscope.analysis.exchanges import build


def line(key, start, end, who, text, speech=None, **kw):
    row = {
        "id": key,
        "segment_id": 0,
        "start_ms": start,
        "end_ms": end,
        "speaker_id": who,
        "text": text,
        "question_id": None,
        "pair_status": None,
    }
    if speech is not None:
        row["speech_ms"] = speech
    row.update(kw)
    return row


def talk(*rows, cuts=(), left=0, right=30000):
    return build(rows, cuts, left, right)


def broken_reply():
    return [
        line("q1", 0, 1600, "s1", "Is there a book?"),
        line("q2", 2000, 3600, "s1", "That you would recommend.", [2010, 3500]),
        line("a", 3800, 5100, "s2", "The best ones.", [3900, 5050]),
        line("u", 5600, 6200, None, "A.", [5700, 6200], stamp="stamp1"),
        line("b", 6600, 12000, "s2", "Two short novels.", [6600, 11800]),
    ]


def test_interrupted_reply_retains_qualifier_without_assigning_unknown_words():
    rows = broken_reply()
    before = deepcopy(rows)
    (out,) = talk(*rows)
    assert rows == before
    assert out["pair_status"] == "candidate"
    assert out["question_text"] == "Is there a book? That you would recommend."
    assert out["answer_ids"] == ["a", "b"] and out["gap_ms"] == 400
    assert out["answer_end_ms"] == 11800
    assert out["answer_text"] == "The best ones.〔发言人未明〕Two short novels."
    assert out["unattributed"] == [dict(id="u", start_ms=5600, end_ms=6200, stamp="stamp1")]


@pytest.mark.parametrize(
    "patch",
    [
        {"speaker_id": "s3"},
        {"text": "Yes."},
        {"text": "为什么？"},
        {"text": "嗯。"},
        {"stale": True},
        {"text": "..."},
        {"manual_pair": True},
        {"edited": True},
        {"speech_ms": None},
        {"end_ms": 6520},
        {"start_ms": 5050},
    ],
)
def test_interjection_or_unreliable_fragment_cannot_extend_a_response(patch):
    rows = broken_reply()
    rows[3].update(patch)
    first = next(r for r in talk(*rows) if r["id"] == "a")
    assert first["answer_ids"] == ["a"] and not first.get("unattributed")


@pytest.mark.parametrize(
    "patch",
    [
        {"speaker_id": "s1"},
        {"start_ms": 7200},
        {"manual_pair": True},
        {"stale": True},
        {"segment_id": 1},
        {"pair_status": "confirmed", "question_id": "q1"},
    ],
)
def test_not_a_known_continuation(patch):
    rows = broken_reply()
    rows[4].update(patch)
    first = next(r for r in talk(*rows) if r["id"] == "a")
    assert first["answer_ids"] == ["a"]


def test_fragment_does_not_span_audio_break_playhead_or_new_question():
    rows = broken_reply()
    assert talk(*rows, cuts=[5850])[0]["answer_ids"] == ["a"]
    assert talk(*rows, right=11999)[0]["answer_ids"] == ["a"]
    rows[1]["text"] = "That is a very nice book."
    assert talk(*rows)[0]["pair_status"] == "exchange"


def test_corrected_turns_are_not_changed_and_the_contract_uses_media_ms():
    rows = [
        line("q1", 6000, 7400, "s1", "You left.", [6200, 7200]),
        line("q2", 8100, 9300, "s1", "Why?", [8300, 9050]),
        line(
            "a1",
            9400,
            11200,
            "s2",
            "Two reasons.",
            [9950, 11100],
            original="One.",
            edited=True,
            original_speaker="s1",
            question_id="q2",
            pair_status="confirmed",
            manual_pair=True,
        ),
        line("a2", 12200, 14300, "s2", "I wanted time.", [12300, 14200]),
    ]
    rows.reverse()
    original = deepcopy(rows)
    assert build(rows, [22000, 400], 0, 25000) == [
        {
            "id": "a1",
            "question_id": "q2",
            "answer_ids": ["a1", "a2"],
            "pair_status": "confirmed",
            "speaker_id": "s2",
            "question_speaker": "s1",
            "question_text": "You left. Why?",
            "answer_text": "Two reasons. I wanted time.",
            "from_ms": 2000,
            "question_ms": 6000,
            "question_end_ms": 9050,
            "answer_ms": 9950,
            "answer_end_ms": 14200,
            "to_ms": 19200,
            "gap_ms": 900,
            "clipped": False,
        }
    ]
    assert rows == original


@pytest.mark.parametrize(
    "text",
    [
        "你当时为什么选择离开",
        "那么，你怎么看",
        "请问您能否解释一下",
        "你们会回去吗",
        "怎么回事",
        "你还有别的选择？",
        "这曾经是个很大的决定那你当时是怎么想的",
        "当时大家都建议等等，请问这个决定还有别的理由",
        "Why did you do it",
        "One of the choices that you made it was a big choice why did you do that",
        "And so, what happened next",
        "How many people were there",
        "Can you tell us more",
        "Do you remember",
        "Tell me about the decision",
        "Talk for a minute about your plans. There are several choices.",
        "Talk to us about the project",
        "Please walk us through the decision.",
        "Give me an example",
        "Help us understand what happened",
        "Make the case against it.",
        "Prove them wrong.",
        "接下来请您谈谈这件事",
        "给我们讲讲那次经历",
        "不妨说一说你的看法",
        "请反驳一下这种说法",
        "请你解释一下这个决定",
        "what's the point",
        "Is that what you meant",
        "Really?",
    ],
)
def test_question_forms_without_punctuation(text):
    [pair] = talk(line("q", 100, 1300, "s1", text), line("a", 2400, 3100, "s2", "回答。"))
    assert pair["pair_status"] == "candidate"
    assert pair["gap_ms"] is None


@pytest.mark.parametrize(
    "statement",
    [
        "When we started things looked different",
        "I know why he did it",
        "I remember the decision and why you did it",
        "我也不知道你为什么会那么想",
        "What I meant was quite simple",
        "我不清楚为什么会这样",
        "说实话，天气挺好",
        "我不是那么想的",
        "They asked us to talk for a minute about the project.",
        "I wanted to prove him wrong.",
        "So we can make the case for it.",
        "他让我给大家讲讲那次经历。",
        "我想请你先听完我的解释。",
    ],
)
def test_an_unmarked_handoff_is_not_a_question(statement):
    [entry] = talk(line("p", 100, 1300, "s1", statement), line("r", 1400, 2900, "s2", "I agree."))
    assert entry["pair_status"] == "exchange" and entry["question_id"] == "p"
    assert entry["question_text"] == statement


def test_consecutive_questions_and_multi_sentence_answers_do_not_double_count():
    rows = [
        line("q1", 1500, 3500, "s1", "你当时是怎么想的"),
        line("a1", 3600, 5000, "s2", "我想"),
        line("a2", 5700, 6000, "s2", "再试一次"),
        line("q2", 6500, 8000, "s1", "换个角度，"),
        line("q3", 9000, 11000, "s1", "为什么是这个时间"),
        line("a3", 12000, 13000, "s2", "因为时机合适"),
        line("a4", 14000, 17000, "s2", "还有朋友支持"),
    ]
    result = talk(*rows)
    assert [r["id"] for r in result] == ["a1", "a3"]
    assert [r["answer_ids"] for r in result] == [["a1", "a2"], ["a3", "a4"]]
    assert [r["pair_status"] for r in result] == ["candidate", "candidate"]
    assert result[0]["to_ms"] == 6500 and result[0]["answer_text"] == "我想再试一次"
    assert result[1]["question_text"] == "换个角度，为什么是这个时间"
    assert result[1]["question_ms"] == 6500


def test_a_counterquestion_by_the_respondent_begins_the_next_round():
    pairs = talk(
        line("q1", 2000, 2800, "s1", "Ready?"),
        line("a", 3000, 4000, "s2", "Yes."),
        line("q2", 4600, 5000, "s2", "How about you"),
        line("b", 5100, 6000, "s1", "Yes."),
    )
    assert [p["answer_ids"] for p in pairs] == [["a"], ["b"]]
    assert pairs[0]["to_ms"] == 4600
    assert pairs[1]["question_text"] == "How about you"
    assert pairs[1]["question_ms"] == 4600


def test_interview_self_questions_keep_all_nine_answer_turns_until_unknown_speech():
    # Holdout timings, synthetic text. An isolated ASR '?' occurs twice before
    # the respondent finishes, with no other speaker taking the floor.
    rows = [
        line("p", 943584, 947104, "s1", "About the project."),
        line("q", 948032, 953216, "s1", "What were the goals?", [948064, 952832]),
        line(
            "a1",
            953216,
            954912,
            "s2",
            "Several.",
            [953600, 954912],
            question_id="q",
            pair_status="candidate",
        ),
        line("a2", 955872, 959840, "s2", "The most important was this."),
        line("a3", 960576, 965088, "s2", "We always think about it. How can we contribute?"),
        line("a4", 965600, 974464, "s2", "To society, for example."),
        line("a5", 975168, 994144, "s2", "There were other goals too."),
        line("a6", 994944, 999008, "s2", "From the start."),
        line("a7", 999968, 1005600, "s2", "One duty was to balance?"),
        line("a8", 1006208, 1008480, "s2", "Different priorities."),
        line("a9", 1009312, 1044256, "s2", "That took some time.", [1009344, 1044256]),
        line("ambiguous", 1044256, 1044544, None, "."),
        line("more", 1045216, 1063168, "s2", "Further remarks."),
    ]
    [entry] = talk(*rows, left=940000, right=1070000)
    assert entry["pair_status"] == "candidate"
    assert entry["question_id"] == "q" and entry["question_ms"] == 943584
    assert entry["answer_ids"] == [f"a{i}" for i in range(1, 10)]
    assert entry["answer_ms"] == 953600 and entry["gap_ms"] == 768
    assert entry["to_ms"] == entry["answer_end_ms"] == 1044256 and not entry["clipped"]
    assert "balance?" in entry["answer_text"] and entry["answer_text"].endswith("some time.")


def test_imperative_and_rebuttal_invitation_share_one_prompt():
    [entry] = talk(
        line("p", 1118944, 1177504, "s1", "Talk for a minute about the plan. One criticism."),
        line("q", 1178336, 1179008, "s1", "Prove him wrong."),
        line("a", 1179648, 1183872, "s2", "I will.", [1179680, 1183872]),
        left=1118000,
        right=1184000,
    )
    assert entry["pair_status"] == "candidate" and entry["question_id"] == "q"
    assert entry["question_ms"] == 1118944 and entry["question_end_ms"] == 1179008
    assert entry["question_text"].startswith("Talk") and entry["question_text"].endswith("wrong.")
    assert entry["answer_ms"] == 1179680 and entry["gap_ms"] is None


def test_only_the_question_answered_by_another_speaker_splits_a_continuous_response():
    pairs = talk(
        line("q1", 1000, 1600, "s1", "准备好了吗"),
        line("a", 1700, 2700, "s2", "准备好了。"),
        line("self", 3000, 3500, "s2", "为什么要准备？"),
        line("more", 4300, 5800, "s2", "因为我也想试试。"),
        line("q2", 6000, 7000, "s2", "你怎么看"),
        line("b", 7800, 8900, "s1", "我同意。"),
    )
    assert [p["answer_ids"] for p in pairs] == [["a", "self", "more"], ["b"]]
    assert pairs[0]["to_ms"] == 6000 and pairs[1]["question_text"] == "你怎么看"


def test_unanswered_or_unpaired_final_question_does_not_cut_the_reply():
    rows = [
        line("q", 1000, 1600, "s1", "Why?"),
        line("a", 1700, 2700, "s2", "I thought"),
        line("self", 3000, 3500, "s2", "why not?"),
    ]
    for suffix in (
        [],
        [line("later", 12000, 12500, "s1", "Later.")],
        [line("unknown", 3700, 3900, None, "Yes.")],
        [line("removed", 3800, 4200, "s1", "Yes.", manual_pair=True, question_id="")],
        [line("stale", 3800, 4200, "s1", "Yes.", question_id="self", stale=True)],
    ):
        [entry] = talk(*rows, *suffix)
        assert entry["answer_ids"] == ["a", "self"]
        assert entry["answer_end_ms"] == 3500


def test_a_buried_question_does_not_convert_an_ordinary_handoff_to_a_question():
    rows = [
        line("q", 1000, 1600, "s1", "Why?"),
        line("a", 1700, 2700, "s2", "I thought"),
        line("self", 3000, 3500, "s2", "why not?"),
        line("more", 3900, 4400, "s2", "So I tried."),
    ]
    a, b = talk(*rows, line("other", 4800, 5400, "s1", "I did too."))
    assert a["answer_ids"] == ["a", "self", "more"]
    assert b["question_id"] == "more" and b["pair_status"] == "exchange"
    a, b = talk(
        *rows,
        line("q2", 4800, 5400, "s1", "What happened next"),
        line("b", 5600, 6300, "s2", "It worked."),
    )
    assert a["answer_ids"] == ["a", "self", "more"]
    assert b["question_id"] == "q2" and b["answer_ids"] == ["b"]


def test_confirmed_link_can_select_an_earlier_counterquestion_inside_a_reply():
    rows = [
        line("q", 1000, 1600, "s1", "Why?"),
        line("a", 1700, 2700, "s2", "I was ready."),
        line("chosen", 3000, 3500, "s2", "Your opinion."),
        line("more", 3800, 4500, "s2", "On this subject."),
    ]
    reply = line("b", 4700, 5200, "s1", "I agree.", question_id="chosen", pair_status="confirmed")
    a, b = talk(*rows, reply)
    assert a["answer_ids"] == ["a"] and a["to_ms"] == 3000
    assert b["pair_status"] == "confirmed" and b["question_id"] == "chosen"
    assert b["question_text"] == "Your opinion."
    [a] = talk(*rows, {**reply, "pair_status": "candidate"})
    assert a["answer_ids"] == ["a", "chosen", "more"]


def test_direct_question_can_span_unpunctuated_fragments():
    [entry] = talk(
        line("lead", 1000, 1300, "s1", "Can"),
        line("q", 2000, 2900, "s1", "you explain the change"),
        line("a", 3000, 3900, "s2", "Of course."),
    )
    assert entry["pair_status"] == "candidate" and entry["question_text"].startswith("Can you")


def test_pair_precedence_and_unpairing():
    q = line("q", 1000, 3000, "s1", "A statement.")
    a = line("a", 3600, 5900, "s2", "Yes", question_id="q", pair_status="candidate")
    assert talk(q, a)[0]["pair_status"] == "candidate"
    manual = {**a, "pair_status": "confirmed", "manual_pair": True}
    assert talk(q, manual)[0]["pair_status"] == "confirmed"
    for key in (None, ""):
        cleared = {**manual, "question_id": key, "pair_status": None, "edited": True}
        assert not talk({**q, "text": "Is this true?"}, cleared)
    assert not talk(q, {**a, "question_id": "outside"})
    assert not talk(q, {**manual, "question_id": "outside"})
    assert not talk(q, {**manual, "stale": True})
    assert not talk({**q, "stale": True}, manual)
    assert not talk(q, {**manual, "speaker_id": "s1"})
    assert not talk(a, {**q, "start_ms": 6500, "end_ms": 7400})


def test_cancelled_or_manually_linked_replies_are_never_swallowed_as_followups():
    q = line("q", 1000, 2000, "s1", "Do you agree")
    a = line("a", 2500, 4000, "s2", "First.")
    b = line("b", 4400, 5000, "s2", "Separate.", edited=True, manual_pair=True)
    [first] = talk(q, a, b)
    assert first["answer_ids"] == ["a"] and first["to_ms"] == 4400
    again = talk(q, a, {**b, "question_id": "q", "pair_status": "confirmed"})
    assert again[-1]["answer_ids"] == ["b"] and again[-1]["pair_status"] == "confirmed"
    ids = [t for p in again for t in p["answer_ids"]]
    assert len(ids) == len(set(ids))


def test_manual_link_can_identify_a_nonadjacent_question_but_never_through_a_gap():
    q = line("q", 1000, 2000, "s1", "Earlier question?")
    aside = line("aside", 2600, 3000, "s3", "A comment.")
    a = line(
        "a",
        12400,
        15000,
        "s2",
        "A later reply.",
        question_id="q",
        pair_status="confirmed",
        manual_pair=True,
    )
    [answer] = [p for p in talk(q, aside, a) if p["id"] == "a"]
    assert answer["question_text"] == q["text"] and answer["pair_status"] == "confirmed"
    assert not any(p["id"] == "a" for p in talk(q, aside, a, cuts=[5000]))
    assert not talk(q, {**aside, "speaker_id": None}, a)
    assert not talk(q, {**aside, "stale": True}, a)
    assert not talk(q, {**aside, "segment_id": 2}, a)


@pytest.mark.parametrize("who", [None, "", "unknown", "?", "s0"])
def test_unknown_speaker_is_a_barrier_for_all_types(who):
    q = line("q", 1000, 2000, "s1", "Why?")
    a = line("a", 3000, 4500, "s2", "Because")
    unk = line("u", 2050, 2400, who, "A short interjection.")
    assert not talk(q, unk, a)
    assert not talk(q, {**a, "speaker_id": who})
    assert not talk({**q, "speaker_id": who}, a)


def test_continuity_conditions_and_wait_horizons():
    q = line("q", 1000, 2000, "s1", "Why?")
    a = line("a", 3000, 4500, "s2", "Because")
    assert not talk(q, {**a, "segment_id": 1})
    assert not talk(q, {**a, "speaker_id": "s1"})
    assert not talk(q, {**a, "text": ""})
    assert not talk(q, {**a, "start_ms": 1000})
    assert not talk(q, {**a, "start_ms": 10001, "end_ms": 10600})
    assert talk(q, {**a, "start_ms": 10000, "end_ms": 10600})
    assert not talk({**q, "text": "This is a statement."}, {**a, "start_ms": 5001, "end_ms": 5600})
    assert not talk(q, a, left=1500)
    assert not talk(q, a, right=4400)
    assert not talk(q, a, right=0)
    [entry] = talk(q, a, line("another", 7800, 8100, "s2", "After a pause."))
    assert entry["answer_ids"] == ["a"] and entry["to_ms"] == 7800
    assert not talk(q, line("x", 2350, 2600, "s3", ""), a)


def test_audio_interruptions_split_both_context_and_core():
    q = line("q", 8000, 10000, "s1", "Why?")
    a = line("a", 11000, 14300, "s2", "Because")
    for cut in (8300, 10000, 10500, 11000, 13000):
        assert not talk(q, a, cuts=[cut])
    [pair] = talk(q, a, cuts=[16000, 6100, 6100])
    assert (pair["from_ms"], pair["to_ms"]) == (6100, 16000)
    [pair] = talk(q, a, cuts=[8000, 14300])
    assert (pair["from_ms"], pair["to_ms"]) == (8000, 14300)
    [pair] = talk(q, a, left=7500, right=15500)
    assert (pair["from_ms"], pair["to_ms"]) == (7500, 15500)
    assert not pair["clipped"]


def test_invalid_link_and_duplicate_do_not_consume_the_next_valid_round():
    invalid = line("old", 1000, 1200, "s2", "Wrong.", question_id="future", pair_status="candidate")
    prompt = line("future", 2000, 2600, "s1", "What did you do")
    response = line("reply", 2850, 3600, "s2", "I left.")
    [pair] = talk(invalid, prompt, response, deepcopy(response))
    assert pair["answer_ids"] == ["reply"] and pair["answer_text"] == "I left."
    assert pair["question_id"] == "future" and pair["from_ms"] == 1200


def test_fallback_edges_and_real_overlap():
    q = line("q", 1000, 2900, "s1", "Which?", [1100, 2800])
    a = line("a", 2000, 4200, "s2", "This.", [2300, 4000])
    [reply] = talk(q, a)
    assert reply["gap_ms"] == -500
    assert reply["answer_ms"] == 2300 and reply["answer_end_ms"] == 4000
    assert reply["question_end_ms"] == 2800
    for missing in (None, [900, 1250], [2050, 2050], [3000, 2100], [2500], [2200, "3500"]):
        [reply] = talk(q, {**a, "speech_ms": missing, "latency_ms": 5})
        assert reply["gap_ms"] is None and reply["answer_ms"] == 2000
    [reply] = talk({**q, "speech_ms": None}, a)
    assert reply["gap_ms"] is None and reply["question_end_ms"] == 2900
    [reply] = talk(q, {**a, "speech_ms": [2800, 3900]})
    assert reply["gap_ms"] == 0
    [reply] = talk(q, a, line("late", 4250, 5050, "s2", "Also.", [4350, 4990]))
    assert reply["gap_ms"] == -500 and reply["answer_end_ms"] == 4990


def test_long_answers_are_bounded_and_not_repeated():
    q = line("q", 4000, 6000, "s1", "Why?")
    pieces = [line(f"a{i}", 7000 + i * 10000, 16000 + i * 10000, "s2", f"Part {i}.") for i in range(25)]
    [entry] = talk(q, *pieces, right=300000)
    assert entry["clipped"] and entry["to_ms"] - entry["from_ms"] <= 180000
    assert entry["answer_end_ms"] <= entry["to_ms"] <= pieces[len(entry["answer_ids"])]["start_ms"]
    assert entry["answer_ids"] == [r["id"] for r in pieces[: len(entry["answer_ids"])]]
    assert str(len(entry["answer_ids"])) + "." not in entry["answer_text"]
    [entry] = talk(q, line("long", 7000, 240000, "s2", "One unsegmented answer."), right=300000)
    assert entry["clipped"] and entry["answer_end_ms"] == entry["to_ms"] == 184000
