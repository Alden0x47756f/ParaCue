"""Optional posture detection, track boundaries and downstream evidence."""

from threading import Event
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import numpy as np
import pytest
from pydantic import ValidationError

from emotionscope import behavior, intervals, research, review
from emotionscope.contracts import Query, Retention, SessionRequest
from emotionscope.core.events import Draft
from emotionscope.storage.store import Store
from emotionscope.views import overview
from emotionscope.vision.body import Body, associate, folded, hand_position, recognize
from emotionscope.vision.pipeline import Visual

BOX = (0.4, 0.15, 0.2, 0.25)
BOXES = {"f1": BOX}


def pose():
    points = [Obj(x=0.5, y=0.3, visibility=1, presence=1) for _ in range(33)]
    for index, xy in enumerate(
        ((0.7, 0.45), (0.3, 0.45), (0.71, 0.78), (0.29, 0.78), (0.37, 0.66), (0.63, 0.66)), 11
    ):
        points[index].x, points[index].y = xy
    return points


def test_folded_arms_require_both_shoulders_elbows_and_wrists():
    p = pose()
    assert folded(p, 720, 900)
    assert folded(p, 900, 900)
    assert recognize([p], BOXES, 900, 900, None) == {"f1": "arms_folded"}
    for i in range(11, 17):
        p[i].visibility = 0.3
        assert not folded(p, 900, 900)
        p[i].visibility = 1
    p[15].x, p[16].x = 0.7, 0.3
    assert not folded(p, 900, 900)


def test_one_to_one_assignment_rejects_overlaps_another_person_and_hidden_landmarks():
    p = pose()
    assert associate([p], BOXES) == {"f1": p}
    assert not associate([p, p], BOXES)
    assert not associate([p], {**BOXES, "f2": BOX})
    p[0].presence = 0.2
    assert not associate([p], BOXES)
    p[0].presence = 1
    p[15].x, p[15].y = 0.57, 0.44
    hand = [(570, 440)] + [(500, 395)] * 20

    def hands(center, size):
        return [hand]

    assert recognize([p], BOXES, 1000, 1000, hands) == {"f1": "hand_at_chin"}
    other = pose()
    other[0].x = 0.8
    other[15].x, other[15].y = 0.56, 0.43
    assert not recognize([p, other], BOXES, 1000, 1000, hands)
    p[15].presence = 0.3
    assert not recognize([p], BOXES, 1000, 1000, hands)


def test_fist_by_mouth_uses_knuckles_not_only_fingertips():
    box = (0, 0, 100, 100)
    hand = [(40, 105)] * 21
    assert hand_position(hand, box) == "hand_at_chin"
    hand[6] = (48, 78)
    assert hand_position(hand, box) == "hand_at_mouth"
    assert hand_position([(93, 52)] * 21, box) == "hand_at_cheek"
    assert hand_position([(175, 78)] * 21, box) is None
    assert hand_position([(78, 70)] * 21, box, (72, 72)) == "hand_at_mouth"


def test_posture_needs_continuity_extends_one_event_and_resets_only_its_track():
    det = Mock()
    det.detect.side_effect = lambda _, boxes, mouths: dict.fromkeys(boxes, "arms_folded")
    detector = Body(det, 0)
    both = {**BOXES, "f2": (0.1, 0.1, 0.1, 0.1)}
    for ms in [0, 70, 200, 250, 300]:
        assert not detector.step(ms, None, both)
    assert det.detect.call_count == 2
    detector.forget("f2")
    (first,) = detector.step(500, None, both)
    assert (first.start, first.end, first.rev, first.track) == (0, 501, 1, "f1")
    (extended,) = detector.step(750, None, both)
    assert extended.id(0) == first.id(0) and extended.rev == 2 and extended.data["samples"] == 4
    assert not detector.step(810, None, both, reset=True)
    assert not detector.step(1000, None, both)
    assert not detector.step(1250, None, both)
    assert not detector.step(1280, None, {})
    assert not detector.step(1500, None, both)
    assert not detector.step(1750, None, both)
    assert not detector.step(2450, None, both)
    assert not detector.step(2500, None, both)
    det.detect.side_effect = lambda *_: {}
    assert not detector.step(2750, None, both)
    assert not detector.holds


def request(modules, channels=("visual",)):
    return SessionRequest(
        source={"kind": "asset", "asset_id": "a"},
        mode="batch",
        vision="mediapipe",
        channels=list(channels),
        modules=modules,
        backend="cpu",
    )


def test_opt_in_failures_do_not_stop_face_analysis():
    with pytest.raises(ValidationError):
        request(["body.action"])
    with pytest.raises(ValidationError):
        request(["body.action"], ["audio"])
    for track, end in ((None, 500), ("f1", 0)):
        with pytest.raises(ValidationError):
            Draft("body.action", 0, {"kind": "arms_folded", "samples": 3}, end=end, track=track).event(
                "x", 0, 1
            )
    pool = Obj(
        landmarker=lambda: Obj(device="cpu"), body_landmarker=Mock(side_effect=FileNotFoundError)
    )
    assert Visual(pool, request(["face.box"]), 0).body is None
    enabled = request(["face.box", "body.action"])
    assert Visual(pool, enabled, 0, still=True).body is None
    pool.body_landmarker.assert_not_called()
    v = Visual(pool, enabled, 0)
    pool.body_landmarker.assert_called_once()
    assert v.body is None and v.runtime["body"]["backend"] == "off"
    assert v.failures["body"] == "body_unavailable" and v.runtime["mediapipe"]["backend"] == "cpu"


def test_model_failure_after_loading_stops_only_the_optional_detector():
    from emotionscope.vision.models import Face

    pool = Obj(landmarker=lambda: Obj(device="cpu"), mp=Obj(detect=lambda _: [Face(list(BOX))]))
    det = Mock()
    det.detect.side_effect = RuntimeError("lost pose model")
    pool.body_landmarker = lambda: det
    v = Visual(pool, request(["face.box", "body.action"]), 0)
    samples = [Obj(value=np.zeros((80, 80, 3), np.uint8), ms=ms, us=ms * 1000) for ms in (0, 250)]
    rows = v.analyze(samples)
    assert det.detect.call_count == 1
    assert all(any(e.topic == "face.box" and e.status == "ok" for e in group) for group in rows)
    assert sum(e.reason == "body_unavailable" for g in rows for e in g) == 1


def test_extended_posture_survives_reopen_and_is_clipped_per_face_and_window(tmp_path):
    store = Store(tmp_path)
    req = request(["face.box", "body.action"]).model_dump()
    req["subject"] = "multi"
    store.create({"id": "s", "created_ms": 0, "progress_ms": 14000, "segment_id": 0, "request": req})

    def action(stop, rev, track="f1"):
        return Draft(
            "body.action",
            100,
            {"kind": "arms_folded", "samples": 5 + rev},
            end=stop,
            rev=rev,
            track=track,
        )

    def box(track):
        return Draft("face.box", 1200, {"xywh": list(BOX), "det_score": 0.95}, track=track)

    policy = Retention()
    store.append("s", [action(1500, 1), box("f1"), box("f2")], 0, policy)
    assert overview(store, "s", track="f1")["events"][0]["end_ms"] == 1500
    store.append("s", [action(12500, 2)], 0, policy)
    assert overview(store, "s", track="f1")["events"][0]["end_ms"] == 12500
    store.close()
    store = Store(tmp_path)
    try:
        (single,) = store.iterate("s", Query(topics=["body.action"], from_ms=1000, to_ms=1250))
        assert single["rev"] == 2
        assert not overview(store, "s", track="f2")["events"]
        assert len(overview(store, "s", track="f1")["events"]) == 1
        assert "body" not in research.summarize([single], 1000, 1250, "f2")
        assert "body" not in research.summarize([single], 12500, 13000, "f1")
        result = behavior.analyze(
            store, {"id": "s", "segment": 0, "from_ms": 1000, "to_ms": 1250, "face": "f1"}
        )
        assert result["marks"] == [{"kind": "arms_folded", "at_ms": 1000, "duration_ms": 250}]
        assert all("短动作" not in note for note in result["notes"])
        expected = {"kind": "arms_folded", "from_ms": 1000, "to_ms": 1250}
        assert result["windows"][1]["body"] == [expected]
        assert intervals.window(store, "s", 1000, 14000, 1000, 1250)["faces"]["f1"]["body"] == [
            expected
        ]
        data, _ = review.evidence(store, "s", 0, 1000, 11900, Event())
        assert [p["faces"]["f1"]["body"] for p in data] == [
            [{"kind": "arms_folded", "from_ms": start, "to_ms": end}]
            for start, end in [(1000, 6000), (6000, 11000), (11000, 11900)]
        ]
    finally:
        store.close()
