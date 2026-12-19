"""Desktop comparisons over the committed journal, with no original media."""

import pytest

from emotionscope.analysis import alignment, review
from emotionscope.contracts import Retention, ServiceError
from emotionscope.core.events import Draft
from emotionscope.storage.store import Store

SAVE = Retention(signals=True, transcript=True)
RANGE = {"from_ms": 400, "to_ms": 1400, "segment": 0, "face_id": "f2"}


def action(rev, end, track="f2", key="hand"):
    return Draft(
        "body.action",
        100,
        {"kind": "hand_at_chin", "samples": 6},
        end,
        track,
        source="posture-v1",
        key=key,
        rev=rev,
    )


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path)
    store.create(
        {
            "id": "play",
            "kind": "video",
            "created_ms": 1,
            "segment_id": 0,
            "status": "completed",
            "duration_ms": 2000,
            "progress_ms": 2000,
            "modules": ["body.action", "face.box", "speech.text"],
            "request": {
                "subject": "multi",
                "source": {"kind": "asset"},
                "range": {"from_ms": 0, "to_ms": None},
                "channels": ["visual", "audio"],
                "retention": SAVE.model_dump(),
            },
        }
    )
    rows = [
        Draft("face.box", t, {"xywh": [0.1, 0.2, 0.3, 0.4], "det_score": 0.91}, track=f)
        for t in range(0, 2000, 100)
        for f in ("f1", "f2")
    ]
    rows.append(
        Draft(
            "speech.text",
            400,
            {"text": "今天很好", "final": True, "language": "zh", "speaker_id": "s1"},
            1400,
            "a1",
        )
    )
    store.append("play", rows, 0, SAVE)
    try:
        yield store
    finally:
        store.close()


def test_overlap_uses_latest_revision_and_selected_track(db):
    before = alignment.compare(db, "play", RANGE)
    db.append("play", [action(1, 1700), action(2, 1200), action(1, 1300, "f1", "other")], 0, SAVE)
    after = alignment.compare(db, "play", RANGE)
    assert before["branches"] == after["branches"]
    assert after["alignment"]["relation"] == "unknown"
    (event,) = after["alignment"]["actions"]
    assert (event["start_ms"], event["end_ms"], event["rev"]) == (400, 1200, 2)
    assert not event["links"]
    db.append("play", [action(3, 400)], 0, SAVE)
    assert not alignment.compare(db, "play", RANGE)["alignment"]["actions"]


def test_correction_only_applies_to_confirmed_span_and_full_sentence(db):
    db.append("play", [action(1, 1800)], 0, SAVE)
    turn = review.snapshot(db, "play", 0)[0][0]
    ident = {"turn_id": turn["id"], "stamp": turn["stamp"]}
    original = alignment.compare(db, "play", {**RANGE, **ident})
    rev = review.edit(
        db,
        "play",
        {
            **ident,
            "segment_id": 0,
            "expected_rev": 0,
            "text": "非常失望",
            "speaker_id": "s1",
            "face_id": "f2",
            "face_range": [600, 1100],
        },
    )
    current = alignment.compare(db, "play", {**RANGE, **ident})
    assert current["branches"]["T"] != original["branches"]["T"]
    assert "非常失望" not in str(current)
    assert current["alignment"]["relation"] == "partial"
    (link,) = current["alignment"]["actions"][0]["links"]
    assert (link["speaker_id"], link["start_ms"], link["end_ms"]) == ("s1", 600, 1100)
    assert "T" not in alignment.compare(db, "play", {**RANGE, "from_ms": 600})["branches"]
    review.edit(db, "play", {**ident, "segment_id": 0, "expected_rev": rev, "undo": True})
    assert alignment.compare(db, "play", RANGE)["branches"] == original["branches"]
    with pytest.raises(ServiceError, match="台词已更新"):
        alignment.compare(db, "play", {**RANGE, **ident, "stamp": "superseded"})


def test_simultaneous_speech_cannot_assign_one_action_to_two_owners():
    turns = [
        {
            "id": str(i),
            "start_ms": a,
            "end_ms": b,
            "speaker_id": f"s{i}",
            "face_id": "f2",
            "face_ranges": [[a, b]],
            "members": [],
        }
        for i, (a, b) in enumerate(((0, 900), (600, 1400)), 1)
    ]
    relation, links, _ = alignment._bindings([], turns, "f2")
    assert relation == "mixed"
    assert [(r["start_ms"], r["end_ms"]) for r in links] == [(0, 600), (900, 1400)]
