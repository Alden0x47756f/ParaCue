"""Synthetic pose samples exercise both 4 Hz routes without running a network."""

from copy import deepcopy
from math import cos, sin
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import numpy as np
import pytest
from pydantic import ValidationError

from emotionscope.access import Access
from emotionscope.contracts import ServiceError, SessionRequest, manifests, snapshot
from emotionscope.core.events import Draft
from emotionscope.vision.body import ArmMotion, Body, Landmarks, associate
from emotionscope.vision.models import Face
from emotionscope.vision.pipeline import Visual
from emotionscope.vision.posture import TemporalBody

BOX = (0.4, 0.15, 0.2, 0.25)
BOXES = {"f1": BOX}
RGB = np.zeros((480, 480, 3), np.uint8)


def pose(joints=(13, 14, 15, 16)):
    items = [Obj(x=0.5, y=0.3, presence=1.0, visibility=1.0) for _ in range(33)]
    for i, (x, y) in enumerate(
        ((0.7, 0.45), (0.3, 0.45), (0.71, 0.78), (0.29, 0.78), (0.37, 0.66), (0.63, 0.66)), 11
    ):
        items[i].x, items[i].y = x, y
        if i >= 13 and i not in joints:
            items[i].visibility = 0.1
    return items


def detector():
    # Reuse the production scaling, geometry and confirmation logic.
    det = Landmarks.__new__(Landmarks)
    det.pose = Obj(detect=Mock(return_value=Obj(pose_landmarks=[pose()])))
    det.hands = Obj(detect=Mock(return_value=Obj(hand_landmarks=[])))
    det.image = lambda rgb: rgb
    return det


def request(modules, model="classic"):
    return SessionRequest(
        source={"kind": "asset", "asset_id": "synthetic"},
        mode="live",
        channels=["visual"],
        vision="mediapipe",
        body_model=model,
        modules=modules,
        backend="cpu",
    )


def observe(motion, ms, poses, boxes=BOXES, w=480, h=480):
    return motion.measure(ms, poses, associate(poses, boxes), boxes, w, h)


def test_velocity_in_shoulder_widths_with_partial_visibility_and_non_square_frame():
    m = ArmMotion()
    p = pose((15,))
    assert not observe(m, 0, [p], w=600, h=360)
    # 36 px in 250 ms divided by the 240 px shoulder span.
    p[15].y -= 0.1
    [sample] = observe(m, 250, [p], w=600, h=360)
    assert sample.data == {"from_ms": 0, "arm_speed": 0.6, "joints": 1}
    assert sample.topic == "body.motion" and sample.track == "f1"
    event = sample.event("s", 0, 1)
    assert event.start_ms == event.end_ms == 250
    assert snapshot([event], 600) == [event] and not snapshot([event], 601)
    # The still joint was observed. A missing joint must never be assigned its zero.
    [still] = observe(m, 500, [p], w=600, h=360)
    assert still.data == {"from_ms": 250, "arm_speed": 0.0, "joints": 1}
    assert not observe(m, 750, [pose((16,))], w=600, h=360)
    assert not observe(m, 1000, [pose((14,))], w=600, h=360)


def test_common_joint_mean_excludes_disappeared_and_newly_visible_points():
    m = ArmMotion()
    assert not observe(m, 0, [pose((13, 14, 15))])
    p = pose((13, 15, 16))
    p[15].x += 0.1
    [event] = observe(m, 250, [p])
    assert event.data == {"from_ms": 0, "joints": 2, "arm_speed": 0.5}


def test_camera_translation_rotation_and_modest_scaling_are_removed():
    m = ArmMotion()
    p = pose()
    observe(m, 0, [p])
    for pt in p:
        x, y = pt.x - 0.5, pt.y - 0.45
        pt.x = 0.52 + 1.08 * (x * cos(0.12) - y * sin(0.12))
        pt.y = 0.46 + 1.08 * (x * sin(0.12) + y * cos(0.12))
    [sample] = observe(m, 250, [p])
    assert sample.data["arm_speed"] == 0 and sample.data["joints"] == 4
    # Abrupt rescaling, then a stable pair at the new scale.
    zoom = pose()
    for pt in zoom:
        pt.x = 0.5 + 0.60 * (pt.x - 0.5)
        pt.y = 0.45 + 0.60 * (pt.y - 0.45)
    assert not observe(m, 500, [zoom])
    assert observe(m, 750, [zoom])
    zoom[11], zoom[12] = zoom[12], zoom[11]
    assert not observe(m, 1000, [zoom])


@pytest.mark.parametrize(
    "case",
    [
        "occluded",
        "missing",
        "duplicate",
        "overlap",
        "pseudo",
        "tiny",
        "bystander",
        "flipped",
        "offscreen",
        "nan",
        "hidden_shoulder",
    ],
)
def test_uncertain_geometry_breaks_the_chain_even_if_next_detection_is_close(case):
    m = ArmMotion()
    p = pose()
    poses = [p]
    boxes = BOXES
    observe(m, 0, [pose()])
    if case == "occluded":
        poses = [pose(())]
    elif case == "missing":
        poses = []
    elif case == "duplicate":
        poses.append(deepcopy(p))
    elif case == "overlap":
        boxes = {**BOXES, "f2": BOX}
    elif case == "pseudo":
        for point in p[13:17]:
            point.x, point.y = 0.5, 0.3
    elif case == "tiny":
        p[11].x, p[12].x = 0.52, 0.48
    elif case == "bystander":
        other = deepcopy(p)
        other[0].x = 0.9
        poses.append(other)
    elif case == "flipped":
        p[11].y, p[12].y = 0.65, 0.20
    elif case == "offscreen":
        p[11].x = 1.2
    elif case == "nan":
        p[0].x = float("nan")
    elif case == "hidden_shoulder":
        p[12].presence = 0.5
    assert not observe(m, 250, poses, boxes)
    assert not observe(m, 500, [pose()])


@pytest.mark.parametrize("cls", [Body, TemporalBody])
def test_motion_reuses_pose_clock_and_does_not_modify_action_revisions(cls):
    frame = Obj(track="f1", face=Face(list(BOX)), detected=None)

    def run(enabled):
        det = detector()
        args = (det, 0, {}) if cls is TemporalBody else (det, 0)
        body = cls(*args, motion=enabled)
        out = []
        for ms in (0, 30, 100, 250, 350, 500, 750):
            out.extend(body.step(ms, RGB, BOXES, frames=[frame]))
        assert det.pose.detect.call_count == 4
        det.hands.detect.assert_not_called()
        return body, out

    basic, actions = run(False)
    assert basic.arm_motion is None
    body, mixed = run(True)
    assert actions == [v for v in mixed if v.topic == "body.action"]
    assert [v.rev for v in actions] == [1, 2]
    assert [v.start for v in mixed if v.topic == "body.motion"] == [250, 500, 750]
    # A lost track and a scene cut may happen between scheduled samples.
    for ms, boxes, reset in (
        (800, {}, False),
        (1000, BOXES, False),
        (1080, BOXES, True),
        (1250, BOXES, False),
    ):
        assert not body.step(ms, RGB, boxes, reset, [frame])
    body.forget("f1")
    assert not body.step(1500, RGB, BOXES, frames=[frame])
    assert not body.step(2010, RGB, BOXES, frames=[frame])
    assert [v.topic for v in body.step(2250, RGB, BOXES, frames=[frame])] == ["body.motion"]


def test_separate_tracks_have_independent_history_and_shared_clock():
    m = ArmMotion()
    boxes = {"f1": (0.19, 0.15, 0.12, 0.2), "f2": (0.69, 0.15, 0.12, 0.2)}
    poses = [pose(), pose()]
    for person, cx in zip(poses, (0.25, 0.75)):
        for p in person:
            p.x = cx + 0.5 * (p.x - 0.5)
            p.y = 0.35 + 0.5 * (p.y - 0.45)
    assert not observe(m, 0, poses, boxes)
    m.retain({"f1": boxes["f1"]}, False)
    [one] = observe(m, 250, list(reversed(poses)), boxes)
    assert one.track == "f1" and one.data["from_ms"] == 0
    both = observe(m, 500, poses, boxes)
    assert {r.track for r in both} == set(boxes)
    assert not observe(m, 750, poses, {"f3": boxes["f1"], "f4": boxes["f2"]})


@pytest.mark.parametrize("model", ["classic", "temporal", "temporal_filtered"])
def test_motion_pipeline_opt_in_counts_and_cut_are_independent_of_actions(model, monkeypatch):
    det = detector()
    mp = Obj(device="cpu", detect=lambda _: [Face(list(BOX))])
    pool = Obj(mp=mp, landmarker=lambda: mp, body_landmarker=lambda: det, held_objects=lambda: object())
    monkeypatch.setattr("emotionscope.vision.posture_model.weights", dict)
    enabled = ["face.box", "body.action", "body.motion"]
    visual = Visual(pool, request(enabled, model), 0)
    times = [0, 250, 500, 620, 750, 1000]
    samples = [Obj(ms=t, us=t * 1000, value=RGB if t < 620 else RGB + 180) for t in times]
    outputs = visual.analyze(samples)
    rows = [event for part in outputs for event in part]
    assert det.pose.detect.call_count == 5
    assert [(e.start, e.data["from_ms"]) for e in rows if e.topic == "body.motion"] == [
        (250, 0),
        (500, 250),
        (1000, 750),
    ]
    assert sum(e.topic == "body.action" for e in rows) == visual.counts["body_actions"] == 1
    assert Visual(pool, request(enabled, model), 0, still=True).body is None
    without = Visual(pool, request(enabled[:-1], model), 0)
    assert not any(e.topic == "body.motion" for part in without.analyze(samples) for e in part)


@pytest.mark.parametrize(
    "payload",
    [
        {"joints": 0},
        {"joints": 5},
        {"arm_speed": -0.5},
        {"arm_speed": float("inf")},
        {"from_ms": 500},
        {"from_ms": 0},
        {"skeleton": [[0, 0]]},
    ],
)
def test_wire_rejects_invalid_values_and_raw_landmarks(payload):
    data = {"arm_speed": 0.1, "joints": 2, "from_ms": 250, **payload}
    with pytest.raises(ValidationError):
        Draft("body.motion", 500, data, track="f1").event("x", 0, 1)


def test_subscription_contract_keeps_previous_cli_grants_unchanged():
    enabled = ["face.box", "body.action", "body.motion"]
    with pytest.raises(ValidationError):
        request(["face.box", "body.motion"])
    with pytest.raises(ValidationError):
        request(["body.action", "body.motion"])
    req = request(enabled)
    assert manifests()["body.motion"]["dependencies"] == ["face.box", "body.action"]
    cmd = Access(topics=set(enabled[:-1]))
    session = {"modules": req.modules, "backend": {"body": {"backend": "cpu", "version": "posture-v1"}}}
    assert cmd.present(session)["modules"] == enabled[:-1]
    assert "body.motion" not in Access().allowed()
    with pytest.raises(ServiceError):
        cmd.select(["body.motion"])
    assert "body.motion" in Access(topics={"body.motion"}).allowed()
    assert Access(topics={"body.motion"}).present(session)["backend"] == session["backend"]
    data = {"arm_speed": 0.2, "joints": 2, "from_ms": 0}
    with pytest.raises(ValidationError):
        Draft("body.motion", 250, data).event("x", 0, 1)
    with pytest.raises(ValidationError):
        Draft("body.motion", 250, data, track="f1", end=251).event("x", 0, 1)


@pytest.mark.parametrize("available", [True, False])
def test_capabilities_follow_pose_readiness_without_granting_a_new_topic(available):
    from emotionscope.service import SessionService

    svc = Obj(
        startup_notice=None,
        settings=Obj(network="local_only", cache_limit_mb=1024),
        cache_size=lambda: 0,
        registry=Obj(
            check=lambda: {
                "pose_landmarker_full.task": {"module": "pose", "ready": available},
                "hand_landmarker.task": {"module": "hands", "ready": True},
            }
        ),
    )
    modules = {m["id"]: m for m in SessionService.capabilities(svc)["modules"]}
    for name in ("body.action", "body.motion"):
        assert modules[name]["available"] == available
        assert modules[name]["recommended_hz"] == 4
        assert modules[name]["backends"] == ["cpu"]


def test_temporal_fallback_retains_motion_without_an_action_or_a_second_inference(monkeypatch):
    det = detector()
    p = pose((13,))
    det.pose.detect.return_value.pose_landmarks = [p]
    mp = Obj(device="cpu", detect=lambda _: [Face(list(BOX))])
    pool = Obj(mp=mp, landmarker=lambda: mp, body_landmarker=lambda: det)
    monkeypatch.setattr("emotionscope.vision.posture_model.weights", Mock(side_effect=ValueError))
    req = request(["face.box", "body.action", "body.motion"], "temporal")
    visual = Visual(pool, req, 0)
    assert visual.runtime["body"]["reason"] == "body_temporal_unavailable"
    first = visual.step(Obj(ms=0, us=0, value=RGB))
    assert not any(e.topic.startswith("body.") for e in first)
    p[13].x += 0.05
    second = visual.step(Obj(ms=250, us=250000, value=RGB))
    [speed] = [e for e in second if e.topic.startswith("body.")]
    assert speed.topic == "body.motion" and speed.data["arm_speed"] == 0.5
    assert det.pose.detect.call_count == 2 and visual.counts["body_actions"] == 0
