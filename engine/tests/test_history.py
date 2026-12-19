from pathlib import Path
import json

import pytest
from emotionscope.contracts import Query, Retention, ServiceError
from emotionscope.storage.store import Store
from emotionscope.core.events import Draft
from emotionscope.core.fusion import Fusion
from emotionscope.contracts import SessionRequest


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path)
    store.create(
        dict(
            id="s_demo",
            created_ms=0,
            progress_ms=12000,
            segment_id=0,
            request=dict(retention=Retention().model_dump()),
            status="completed",
        )
    )
    yield store
    store.close()


def draft_fixture():
    for line in (
        (Path(__file__).parents[2] / "tests/fixtures/session.jsonl").read_text("utf8").splitlines()
    ):
        e = json.loads(line)
        yield Draft(
            e["topic"],
            e["start_ms"],
            e["data"],
            e["end_ms"],
            e["track_id"],
            e["source"],
            e["quality"],
            e["status"],
            e.get("reason"),
            e["event_id"],
            e["rev"],
        )


def test_stable_page(db):
    rows = list(draft_fixture())
    assert len(db.append("s_demo", rows[:4], 0, Retention())) == 4
    first = db.events("s_demo", Query(limit=1))
    assert first["meta"]["watermark_seq"] == 4
    assert len(db.append("s_demo", rows, 0, Retention())) == 2
    old = first["data"] + list(
        db.iterate("s_demo", Query(cursor=first["meta"]["next_cursor"], limit=1))
    )
    assert len(old) == 4 and max(s["seq"] for s in old) == 4
    assert len(list(db.iterate("s_demo", Query(limit=1)))) == 5
    with pytest.raises(ServiceError):
        db.events("s_demo", Query(topics=["speech.text"], cursor=first["meta"]["next_cursor"]))
    assert [r["seq"] for r in db.stream("s_demo", 4)["data"]] == [5, 6]
    assert len(db.snapshot("s_demo", 12400)["data"]) == 4
    assert db.snapshot("s_demo", 13000)["data"][0]["status"] == "unavailable"
    assert not db.events("s_demo", Query(topics=["speech.text"], from_ms=12800))["data"]


def test_transcript_and_blocks(db):
    block = Draft("face.shape", 5, {"weights": {f"face_{i}": 0.4 for i in range(50)}}, track="f1")
    db.append("s_demo", [*draft_fixture(), block], 0, Retention())
    assert list(db.chunks.root.glob("*.esb"))
    assert len(db.events("s_demo", Query())["data"]) == 6
    db.close()
    for f in db.root.rglob("*"):
        if f.is_file():
            assert "我想".encode() not in f.read_bytes()
    reopened = Store(db.root)
    events = reopened.events("s_demo", Query())["data"]
    assert len(events) == 5 and not any(r["topic"] == "speech.text" for r in events)
    assert events[0]["data"] == block.data
    reopened.delete("s_demo")
    assert not list(db.chunks.root.glob("*.esb"))
    reopened.close()


@pytest.mark.parametrize(
    "attribution,voice,conflict",
    [
        ("unknown", "happy", False),
        ("confirmed_single", "sad", True),
        ("confirmed_single", "happy", False),
    ],
)
def test_fusion(db, attribution, voice, conflict):
    q = SessionRequest(
        source=dict(kind="asset", asset_id="x"),
        channels=["visual", "audio"],
        mode="batch",
        modules=["state.expression"],
        attribution=attribution,
    )
    f = Fusion(q, 0)
    visual = list(draft_fixture())[0]
    point = f.feed(visual)
    assert point[0].data["basis"] == ["e1"]
    audio = Draft("audio.expression", 11500, {"label": voice, "events": [], "score": None}, 12800, "a1")
    revised = f.feed(audio)
    if attribution == "unknown":
        assert revised == []
    else:
        assert revised[0].data["conflict"] == conflict
        assert revised[0].rev == 2 and revised[0].data["scores"] == {}
        assert revised[0].data["top"] == ("happy" if not conflict else None)
        db.append("s_demo", point + revised, 0, Retention())
        assert len(db.snapshot("s_demo", 12400)["data"]) == 1
    f.feed(Draft("system.quality", 12500, reason="scene_cut"))
    assert not f.confirmed and not f.feed(audio)
