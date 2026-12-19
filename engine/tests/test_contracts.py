import json
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from emotionscope.contracts import SignalEvent, SessionRequest, latest, overlaps, snapshot, Payloads

FIXTURE = Path(__file__).resolve().parents[2] / "tests/fixtures/session.jsonl"


@pytest.fixture
def sample():
    return [SignalEvent.model_validate_json(line) for line in FIXTURE.read_bytes().splitlines()]


def test_revision_and_boundaries(sample):
    result = latest(sample[::-1])
    assert len(sample) == 6 and len(result) == 5
    assert next(x for x in result if x.event_id == "e3").data["text"] == "我想再看一遍。"
    assert {x.topic for x in snapshot(sample, 12400)} == {
        "face.expression",
        "face.action",
        "audio.vad",
        "speech.text",
    }
    assert not any(x.topic == "speech.text" for x in snapshot(sample, 12800))
    assert not any(x.status == "ok" for x in snapshot(sample, 13000))
    assert not overlaps(sample[0], 12000, 12400)
    assert overlaps(sample[0], 12400, 12401)
    assert not overlaps(sample[1], 12540, 15000)
    assert not overlaps(sample[1], 0, 12280)


@pytest.mark.parametrize(
    "change",
    [
        {"quality": -1},
        {"quality": math.nan},
        {"seq": 0},
        {"end_ms": 0},
        {"data": {"scores": {"happy": 0.7}, "top": "happy"}},
        {"data": {"scores": {"happy": 1}, "top": "happy", "arousal": 2}},
        {"start_ms": -1},
        {"v": 2},
        {"status": "gap", "data": {}},
    ],
)
def test_invalid(sample, change):
    with pytest.raises(ValidationError):
        SignalEvent.model_validate({**sample[0].model_dump(), **change})


def test_action_and_wire(sample):
    with pytest.raises(ValidationError):
        SignalEvent.model_validate({**sample[1].model_dump(), "end_ms": 12400})
    for event in sample:
        SignalEvent.model_validate_json(event.model_dump_json())
    with pytest.raises(ValidationError):
        SignalEvent.model_validate({**sample[0].model_dump(), "extra_future": {"value": math.inf}})
    assert {"body.action", "body.motion"} <= Payloads.keys() and len(Payloads) == 16


def test_requests():
    asset = {"kind": "asset", "asset_id": "a_demo"}
    common = {"mode": "batch", "source": asset, "channels": ["audio"], "modules": ["audio.vad"]}
    assert not SessionRequest(**common).retention.transcript
    for change in [
        {"modules": ["face.expression"]},
        {"source": {"kind": "mic", "device_id": "default"}},
        {"modules": []},
        {"sampling": {"vision_hz": 0}},
        {"range": {"from_ms": 10, "to_ms": 9}},
        {"channels": ["visual"]},
        {"source": {"kind": "asset", "asset_id": "a", "audio": {"kind": "mic", "device_id": "abc"}}},
    ]:
        with pytest.raises(ValidationError):
            SessionRequest(**{**common, **change})


def test_example_catalog():
    path = Path(__file__).resolve().parents[1] / "src/emotionscope/modules"
    for topic, model in Payloads.items():
        record = json.loads((path / topic / "manifest.json").read_text("utf8"))
        assert record["id"] == topic
        assert set(model.model_fields) >= set(record["fields"])
        model.model_validate(record["example"])
