"""Regression tests for correcting a split question, using invented captions only."""

from __future__ import annotations

from copy import deepcopy
from threading import RLock

import pytest

from emotionscope.analysis import exchanges, responses, review, turns
from emotionscope.contracts import ServiceError
from emotionscope.views import Projection

SID = "paper-box"
LEAD = "这个纸盒还能合上吗？"
TAIL = "把这本图册也放进去以后。"


class Dialogue:
    """Real turn projection, edit logic and response navigation, entirely in memory."""

    def __init__(self, offset=0, middle="s2"):
        self.lock = RLock()
        self.view_lock = RLock()
        self.edits = {"rev": 0, "items": {}}
        self.projection = Projection(SID, 0, None)
        self.duration = offset + 16_000
        # The preceding comment creates a weak, competing handoff. The opening
        # question mark splits the next speaker's request into two captions.
        lines = (
            ("comment", 100, 1200, "s1", "书都在架子上。"),
            ("lead", 2000, 3500, "s2", LEAD),
            ("tail", 3850, 5300, middle, TAIL),
            ("reply", 5560, 6800, "s1", "我试过了。"),
            ("filler", 7300, 7800, None, "嗯。"),
            ("rest", 8300, 10400, "s1", "盖子还是能合上的。"),
        )
        for key, a, b, who, text in lines:
            self.add("speech.text", key, a + offset, b + offset, text=text, speaker_id=who, final=True)
            # Source speech excludes caption padding at both ends.
            self.add("audio.vad", "vad-" + key, a + offset + 40, b + offset - 40, speech=True)

    def add(self, topic, key, start, end, **data):
        self.projection.conversation.append(
            {
                "topic": topic,
                "event_id": key,
                "segment_id": 0,
                "track_id": "a1",
                "status": "ok",
                "rev": 1,
                "start_ms": start,
                "end_ms": end,
                "data": data,
            }
        )
        self.projection.seq += 1

    def session(self, sid):
        assert sid == SID
        return {
            "id": sid,
            "segment_id": 0,
            "status": "completed",
            "duration_ms": self.duration,
            "progress_ms": self.duration,
            "watermark_seq": self.projection.seq,
            "request": {
                "range": {"from_ms": 0, "to_ms": None},
                "modules": ["speech.text", "audio.vad"],
                "retention": {"signals": False},
            },
        }

    def turn_edits(self, sid):
        assert sid == SID
        return deepcopy(self.edits)

    def save_report(self, sid, kind, data):
        assert sid == SID and kind == "turn_edits"
        self.edits = deepcopy(data)

    def iterate(self, sid, query, *, watermark):
        assert sid == SID and watermark == self.projection.seq
        # No extra action or signal series in this synthetic dialogue.
        return iter(())

    def turns(self):
        rows, _, _ = review.snapshot(self, SID, 0)
        return {r["id"]: r for r in rows}

    def edit(self, key, **fields):
        line = self.turns()[key]
        return review.edit(
            self,
            SID,
            {
                "turn_id": key,
                "segment_id": 0,
                "stamp": line["stamp"],
                "expected_rev": self.edits["rev"],
                "speaker_id": line["speaker_id"],
                **fields,
            },
        )

    def window(self):
        rows = list(self.turns().values())
        pairs = exchanges.build(rows, [], 0, self.duration)
        (selected,) = [r for r in pairs if r["id"] == "reply"]
        return selected

    def navigate(self, key):
        # Use an unrelated playhead so selection must come from the caption.
        return responses.read(self, SID, {"segment": 0, "at_ms": 100, "turn_id": key})


def test_two_corrections_preserve_prompt_and_answer_and_undo_each_independently():
    dialog = Dialogue()
    initial = dialog.window()
    assert initial["pair_status"] == "exchange" and initial["answer_ids"] == ["reply"]
    assert dialog.edit("filler", speaker_id="s1", question_id=None) == 1
    joined = dialog.window()
    assert joined["answer_ids"] == ["reply", "filler", "rest"]
    assert joined["pair_status"] == "exchange"
    assert dialog.edit("reply", question_id="tail") == 2
    fixed = dialog.window()
    assert fixed["pair_status"] == "confirmed" and fixed["question_id"] == "tail"
    assert fixed["question_text"] == LEAD + TAIL
    assert (fixed["question_ms"], fixed["question_end_ms"]) == (2000, 5260)
    assert (fixed["answer_ms"], fixed["answer_end_ms"]) == (5600, 10360)
    assert fixed["answer_ids"] == joined["answer_ids"]
    assert fixed["gap_ms"] == 340
    row = dialog.turns()["reply"]
    assert row["latency_ms"] == row["metrics"]["response"]["value"] == 340
    assert row["overlap_ms"] is None
    assert dialog.edit("reply", undo=True) == 3
    assert dialog.window() == joined
    assert dialog.edit("filler", undo=True) == 4
    assert dialog.window() == initial


@pytest.mark.parametrize("offset", [0, 596_000])
def test_both_question_parts_and_all_three_answer_parts_navigate_to_one_confirmed_item(offset):
    dialog = Dialogue(offset)
    dialog.edit("filler", speaker_id="s1")
    dialog.edit("reply", question_id="tail")
    for key in ("lead", "tail", "reply", "filler", "rest"):
        page = dialog.navigate(key)
        assert page["selected"] == "reply", key
        assert page["from_ms"] == (600_000 if offset else 0)
        (chosen,) = [row for row in page["items"] if row["id"] == page["selected"]]
        assert chosen["pair_status"] == "confirmed"
        assert chosen["question_text"] == LEAD + TAIL
        assert chosen["answer_ids"] == ["reply", "filler", "rest"]
        assert chosen["gap_ms"] == 340


@pytest.mark.parametrize("middle", ["s2", "s3"])
def test_explicit_link_over_a_continuation_or_another_speaker_has_no_personal_delay(middle):
    dialog = Dialogue(middle=middle)
    dialog.edit("reply", question_id="lead")
    row = dialog.turns()["reply"]
    assert row["pair_status"] == "confirmed" and row["question_id"] == "lead"
    assert row["latency_ms"] is None and row["overlap_ms"] is None
    assert "response" not in row["metrics"]
    window = dialog.window()
    assert window["question_text"] == LEAD and window["gap_ms"] is None
    page = dialog.navigate("reply")
    (entry,) = [item for item in page["items"] if item["id"] == "reply"]
    assert entry["gap_ms"] is None
    assert all(d["key"] != "response" for d in entry["deviations"])
    # There is intervening speech between 3460 and 5600. Displaying 2.14 s
    # as a wait would undo the protection at both lower layers.
    assert not any("2.14 秒" in phase["summary"] for phase in entry["phases"])


def test_explicit_unpair_is_a_boundary_even_if_the_speaker_does_not_change():
    dialog = Dialogue()
    dialog.edit("reply", question_id="tail")
    dialog.edit("filler", speaker_id="s1", question_id="")
    assert dialog.window()["answer_ids"] == ["reply"]
    dialog.edit("filler", speaker_id="s1", question_id=None)
    assert dialog.window()["answer_ids"] == ["reply", "filler", "rest"]
    dialog.edit("filler", undo=True)
    assert dialog.window()["answer_ids"] == ["reply"]


def test_a_prior_explicit_answer_retains_its_own_sentence_before_a_counterquestion():
    dialog = Dialogue()
    dialog.edit("comment", text="图册还在架子上吗？")
    dialog.edit("lead", text="已经拿下来了。", question_id="comment")
    dialog.edit("tail", text="还要放进盒子吗？")
    dialog.edit("reply", question_id="tail")
    # The weak-handoff exception must not swallow an independently confirmed answer.
    assert dialog.window()["question_text"] == "还要放进盒子吗？"
    assert dialog.navigate("lead")["selected"] == "lead"
    assert dialog.navigate("tail")["selected"] == "reply"


@pytest.mark.parametrize("delta", [-120, 0, 340, None])
def test_adjacent_manual_link_preserves_real_overlap_zero_delay_or_missing_voice(delta):
    rows = Dialogue().turns()
    prompt, answer = rows["tail"], rows["reply"]
    answer["start_ms"] = 5100
    if delta is None:
        answer.pop("speech_ms")
    else:
        answer["speech_ms"] = [prompt["speech_ms"][1] + delta, 6760]
    edit = {
        "question_id": prompt["id"],
        "question_stamp": prompt["stamp"],
        "question_text": prompt["text"],
        "question_speaker": prompt["speaker_id"],
    }
    turns.link(answer, prompt, edit, rows, lambda a, b: False)
    assert answer["pair_status"] == "confirmed"
    assert answer["latency_ms"] == (delta if delta is not None and delta >= 0 else None)
    assert answer["overlap_ms"] == (-delta if delta is not None and delta < 0 else None)
    assert ("response" in answer["metrics"]) == (delta is not None and delta >= 0)
    (window,) = exchanges.build([prompt, answer], [], 0, 12_000)
    assert window["gap_ms"] == delta


def test_an_edited_question_invalidates_the_old_answer_link_until_it_is_restored():
    dialog = Dialogue()
    dialog.edit("reply", question_id="tail")
    before = dialog.window()
    dialog.edit("tail", text="拿走图册以后。")
    row = dialog.turns()["reply"]
    assert row["stale"] and row["pair_status"] is None and row["latency_ms"] is None
    assert not any(
        r["id"] == "reply" and r["pair_status"] == "confirmed"
        for r in dialog.navigate("reply")["items"]
    )
    dialog.edit("tail", undo=True)
    assert dialog.window() == before


def test_audio_discontinuity_rejects_the_link_without_changing_the_edit_history():
    dialog = Dialogue()
    dialog.projection.conversation.append(
        {
            "topic": "system.quality",
            "segment_id": 0,
            "status": "gap",
            "reason": "audio_gap",
            "start_ms": 5400,
            "end_ms": 5400,
            "data": {"module": "audio"},
        }
    )
    dialog.projection.seq += 1
    with pytest.raises(ServiceError) as stopped:
        dialog.edit("reply", question_id="tail")
    assert stopped.value.error["code"] == "QUESTION" and dialog.edits["rev"] == 0
