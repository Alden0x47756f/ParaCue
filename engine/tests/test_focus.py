"""Selection is session-local and follows a face rather than a position in the image."""

import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from emotionscope.contracts import ServiceError, SessionRequest
from emotionscope.core.events import Draft
from emotionscope.core.fusion import Fusion
from emotionscope.core.jobs import Job, Runner
from emotionscope.settings import ModelRegistry
from emotionscope.sources.file import Sample
from emotionscope.vision import focus
from emotionscope.vision.models import Face
from emotionscope.vision.pipeline import Visual

LEFT = [0.05, 0.1, 0.4, 0.8]
RIGHT = [0.55, 0.1, 0.4, 0.8]


def frame(ms, left=0, right=0):
    # Different textures, with a small code in each half to drive the fake detector.
    y, x = np.indices((96, 96))

    def image(code):
        result = (((x if code == 1 else y) % 20) * 8 + 30).astype(np.uint8)
        result[0, 0] = code
        return result

    return Sample(
        "visual", ms * 1000, cv2.cvtColor(np.hstack((image(left), image(right))), cv2.COLOR_GRAY2RGB)
    )


def detect(rgb):
    return [
        Face(box, score=code / 10)
        for box, code in ((LEFT, int(rgb[0, 0, 0])), (RIGHT, int(rgb[0, 96, 0])))
        if code
    ]


@pytest.fixture()
def pool(monkeypatch):
    calls = []

    class Model:
        def __init__(self, pool):
            calls.append("load")

        def embeddings(self, rgb, faces):
            calls.append(len(faces))
            for f in faces:
                yield np.array({0.1: [1.0, 0.0], 0.2: [0.0, 1.0], 0.3: [0.96, 0.28]}[f.score])

    monkeypatch.setattr(focus, "SFace", Model)
    return SimpleNamespace(mp=SimpleNamespace(detect=detect), landmarker=lambda: None, calls=calls)


def request(point=None, mode="batch"):
    return SessionRequest(
        source={"kind": "asset", "asset_id": "x"},
        mode=mode,
        vision="mediapipe",
        channels=["visual"],
        modules=["face.box"],
        selected_point=point,
    )


def boxes(rows):
    return [r.data["xywh"] for r in rows if r.topic == "face.box" and r.status == "ok"]


def test_batch_reacquire_after_gap_and_refuse_ambiguous_match(pool):
    v = Visual(pool, request([0.25, 0.5]), 0)
    rows = v.analyze(
        [
            frame(0, 1, 2),
            frame(33, 1, 2),
            frame(66),
            frame(567, 2),
            frame(600, 2, 1),  # new candidate even inside cooldown
            frame(633),
            frame(700, 3, 1),  # both candidates score highly
            frame(733, 1, 2),
            frame(766, 2, 1),  # swap within stationary boxes
        ]
    )
    assert [boxes(row) for row in rows] == [[LEFT], [LEFT], [], [], [RIGHT], [], [], [LEFT], [RIGHT]]
    assert not any(r.reason == "select_face" for row in rows for r in row)
    # The initial click is the only enrollment. No feature vectors are serialised.
    assert pool.calls[:2] == ["load", 1] and pool.calls.count("load") == 1
    assert pool.calls.count(2) == 4
    for row in rows:
        for d in row:
            if d.topic == "face.box":
                assert set(d.data) <= {"xywh", "det_score", "duplicate"}
    assert set(v.runtime["sface"]) == {"backend", "version", "reason"}
    json.dumps(v.runtime)
    assert v.anchor_for(100_000) is None


def test_live_switch_cancel_and_seek(pool):
    v = Visual(pool, request(mode="live"), 0)
    assert boxes(v.step(frame(0, 1, 2))) == [RIGHT]
    assert not pool.calls
    v.select([0.25, 0.5], frame(0, 1, 2))
    assert boxes(v.step(frame(33, 2, 1))) == [RIGHT]
    v.select([0.25, 0.5])
    assert boxes(v.step(frame(66, 2, 1))) == [LEFT]
    seek = Visual(pool, v.request, 5000)
    seek.resume_focus(v.focus)
    assert not boxes(seek.step(frame(5000, 1)))
    assert boxes(seek.step(frame(5033, 1, 2))) == [RIGHT]
    seek.select(None)
    assert seek.focus is None and "sface" not in seek.runtime
    assert boxes(seek.step(frame(5066, 1, 2))) == [RIGHT]


def test_automatic_keeps_visible_face_and_restarts_only_on_switch(pool):
    v = Visual(pool, request(mode="live"), 0)
    # Codes 2/3 share the same background so this is motion, not a shot cut.
    rows = v.analyze([frame(0, 2), frame(33, 2, 3), frame(66, 0, 3), frame(99, 2, 3)])
    assert [boxes(item) for item in rows] == [[LEFT], [LEFT], [RIGHT], [RIGHT]]
    assert [d.track for item in rows for d in item if d.topic == "face.box" and d.status == "ok"] == [
        "f1",
        "f1",
        "f2",
        "f2",
    ]
    assert any(d.reason == "multiple_faces" for d in rows[1])
    assert any(d.reason == "track_changed" for d in rows[2])
    assert not any(d.reason == "select_face" for item in rows for d in item)
    v.select([0.5, 0.99])
    assert not boxes(v.step(frame(132, 1, 2)))  # an explicit miss must not pick a bystander
    v.select(None)
    assert boxes(v.step(frame(165, 1, 2))) == [RIGHT]


def test_voice_hint_cannot_use_future_audio_or_override_continuity(pool):
    req = request(mode="live").model_copy(
        update={"channels": ["visual", "audio"], "modules": ["face.box", "audio.vad"]}
    )
    runner = Runner(SimpleNamespace(store=None, pool=pool), Job("synthetic", req))
    runner.v = v = Visual(pool, req, 0)
    runner.fusion = Fusion(req, 0)
    runner.emit(
        [
            Draft("audio.vad", 100, {"speech": True}, 132),
            Draft("audio.vad", 132, {"speech": False}, 164),
            Draft("audio.vad", 300, {"speech": True}, 332),
        ]
    )
    assert not v.speaking_at(99) and v.speaking_at(100) and not v.speaking_at(132)
    assert not Visual(pool, req, 200).speaking_at(300)
    mouth = [0.33, 0.01]

    def speaking(rgb):
        candidates = detect(rgb)
        for face, opening in zip(candidates, mouth, strict=True):
            face.shape = {"jawOpen": opening}
        return candidates

    pool.mp.detect = speaking
    assert boxes(v.step(frame(100, 1, 2))) == [LEFT]  # clear mouth activity outweighs area/score
    mouth[:] = [0.01, 0.40]
    assert boxes(v.step(frame(300, 1, 2))) == [LEFT]  # don't jump on every speaker change
    assert v.counts["auto_voice_hint"] == 1
    mouth[:] = [0.31, 0.30]
    v.select(None)
    assert boxes(v.step(frame(301, 1, 2))) == [RIGHT]  # ambiguous speech falls back to quality


def test_missing_model_does_not_switch_target(pool, monkeypatch):
    def unavailable(_):
        raise OSError()

    monkeypatch.setattr(focus, "SFace", unavailable)
    v = Visual(pool, request(mode="live"), 0)
    v.select([0.25, 0.5], frame(0, 1, 2))
    assert boxes(v.step(frame(33, 1, 2))) == [LEFT]
    assert v.runtime["sface"]["reason"] == "sface_unavailable"
    assert not boxes(v.step(frame(66)))
    assert not boxes(v.step(frame(100, 2)))
    assert not boxes(v.step(frame(560, 1, 2)))
    v.select([0.75, 0.5])
    assert boxes(v.step(frame(600, 1, 2))) == [RIGHT]


def test_runner_locks_displayed_frame_after_prefetch_and_keeps_lock_on_seek(pool, monkeypatch):
    job = Job("test", request(mode="live"))
    runner = Runner(SimpleNamespace(store=None, pool=pool), job)
    runner.visual_asset = {"path": "fixture"}
    runner.init_processors(0, False)
    located = []

    def locate(path, asset, at, max_edge):
        located.append((path, at))
        return frame(at, 1, 2)

    monkeypatch.setattr("emotionscope.core.jobs.locate", locate)
    job.user_point = [0.25, 0.5], 50, None
    runner._apply_selection()
    assert located == [("fixture", 50)] and job.user_point is None
    assert boxes(runner.v.step(frame(100, 2, 1))) == [RIGHT]
    runner.init_processors(2000, False)
    assert boxes(runner.v.step(frame(2000, 1, 2))) == [LEFT]
    job.user_point = None, None, None
    runner._apply_selection()
    runner.init_processors(100, False)
    assert runner.v.focus is None


def test_reanalysis_cannot_use_point_from_unreadable_frame(pool, monkeypatch):
    job = Job("test", request([0.25, 0.5]))
    runner = Runner(SimpleNamespace(store=None, pool=pool), job)
    runner.visual_asset = {"path": "fixture"}

    def missing(*args, **kwargs):
        raise OSError()

    monkeypatch.setattr("emotionscope.core.jobs.locate", missing)
    runner.init_processors(0, False)
    assert not boxes(runner.v.step(frame(33, 2)))
    assert not pool.calls
    assert runner.pending[0].reason == "face_lost"


def test_interrupted_job_has_no_template_and_cannot_lock_to_stale_position(pool):
    store = SimpleNamespace(session=lambda sid: {"backend": {"sface": {"backend": "cpu"}}})
    runner = Runner(
        SimpleNamespace(store=store, pool=pool), Job("test", request([0.25, 0.5]), checkpoint=1200)
    )
    runner.init_processors(1200, False)
    rows = runner.v.step(frame(1200, 2))
    assert not boxes(rows)
    assert any(r.reason == "select_face" for r in rows)
    assert not pool.calls


def test_sface_alignment_for_all_detection_paths():
    # Synthetic image and landmarks exercise the actual local ONNX graph
    # without requiring photographs, a CUDA device or a network download.
    rgb = frame(0, 1, 2).value
    points = np.array(
        [[0.16, 0.37], [0.33, 0.37], [0.25, 0.55], [0.19, 0.7], [0.31, 0.7]],
        np.float32,
    )
    mesh = np.zeros((478, 3), np.float32)
    mesh[[468, 473, 1, 61, 291], :2] = points
    cpu = Face(LEFT, landmarks5=points)
    detector = SimpleNamespace(detect=lambda _: [cpu])
    pool = SimpleNamespace(registry=ModelRegistry(), detector=lambda: detector)
    try:
        model = focus.SFace(pool)
    except ServiceError as exc:
        if exc.error["code"] == "MODEL_MISSING":
            pytest.skip("Optional SFace weights not installed")
        raise
    vec, mp, cuda, missed = model.embeddings(rgb, [cpu, Face(LEFT, mesh=mesh), Face(LEFT), Face(RIGHT)])
    assert vec.shape == (128,)
    assert vec @ mp == pytest.approx(1.0)
    assert vec @ cuda == pytest.approx(1.0)
    assert missed is None


def test_multi_reorders_reappears_and_does_not_export_templates(pool):
    visual = Visual(pool, request().model_copy(update={"subject": "multi"}), 0)
    samples = [frame(0, 1, 2), frame(40, 2, 1), frame(100), frame(3000, 1, 2)]
    result = visual.analyze(samples)
    boxes_by_id = [
        {d.track: d.data["xywh"] for d in rows if d.topic == "face.box" and d.status == "ok"}
        for rows in result
    ]
    assert boxes_by_id == [
        {"f1": LEFT, "f2": RIGHT},
        {"f2": LEFT, "f1": RIGHT},
        {},
        {"f1": LEFT, "f2": RIGHT},
    ]
    assert {d.track for d in result[2] if d.topic == "face.box" and d.reason == "face_lost"} == {
        "f1",
        "f2",
    }
    assert all("embedding" not in json.dumps(d.data) for rows in result for d in rows)
    assert visual.counts["detections"] == 6
    assert visual.anchor_for(10**8) is None
    assert visual.groups.last_id == 2
    fresh = Visual(pool, request().model_copy(update={"subject": "multi"}), 0)
    assert not fresh.groups.anchors


def test_multi_no_template_never_reuses_position_after_cut(pool, monkeypatch):
    monkeypatch.setattr(focus, "SFace", lambda pool: (_ for _ in ()).throw(OSError()))
    visual = Visual(pool, request().model_copy(update={"subject": "multi"}), 0)
    g = visual.groups
    im = frame(0, 1).value
    gray = cv2.cvtColor(im, cv2.COLOR_RGB2GRAY)
    first = g.assign(im, gray, detect(im), 0)[0][0][0]
    assert g.assign(im, gray, detect(im), 33)[0][0][0] == first
    assert g.assign(im, gray, detect(im), 66, cut=True)[0][0][0] != first
    assert visual.runtime["sface"]["reason"] == "sface_unavailable"


def test_multi_competing_detections_cannot_duplicate_one_identity(pool):
    v = Visual(pool, request().model_copy(update={"subject": "multi"}), 0)
    v.step(frame(0, 1))
    v.step(frame(500))
    rows = v.step(frame(900, 1, 3))
    assert len(boxes(rows)) == 1
    assert any(r.reason == "face_uncertain" for r in rows)
    assert len(v.groups.anchors) == 1


def test_retry_remaps_depth_and_rejects_ambiguous_crops():
    from emotionscope.vision.models import retry_landmarks

    rgb = np.zeros((200, 400, 3), np.uint8)
    box = [0.45, 0.4, 0.1, 0.2]
    mesh = np.array([[0.25, 0.25, 0.1], [0.75, 0.75, -0.1]], np.float32)
    face = Face(box, mesh=mesh, pose={"pitch_deg": 14})
    found = [face]
    detector = SimpleNamespace(detect=lambda image: found)
    result = retry_landmarks(detector, rgb, box)
    np.testing.assert_allclose(result.mesh, [[0.45, 0.4, 0.02], [0.55, 0.6, -0.02]], atol=1e-6)
    assert result.pose is None
    found.append(face)
    assert retry_landmarks(detector, rgb, box) is None
    found[:] = [Face(box, mesh=mesh * 0.5)]
    assert retry_landmarks(detector, rgb, box) is None


@pytest.mark.parametrize("delta,cut,expected", [(33, False, 6), (330, False, 0), (33, True, 0)])
def test_short_landmark_retry_expires(pool, delta, cut, expected):
    v = Visual(pool, request(mode="live"), 0)
    v.matcher = None
    crop = np.array([[0.25, 0.25, 0.1], [0.75, 0.75, -0.1]], np.float32)
    box = [0.4, 0.4, 0.2, 0.2]

    def detect(image):
        assert image.shape[:2] == (80, 80)
        return [Face(box, mesh=crop)]

    pool.mp.detect = detect
    for i in range(10):
        ms = 33 * i if i < 2 else 33 + delta + 33 * (i - 2)
        rgb = np.full((200, 200, 3), 240 if cut and i >= 2 else 100 + i, np.uint8)
        sample = Sample("visual", ms * 1000, rgb)
        faces = [Face(box, mesh=crop)] if i < 2 else []
        frame_result = v._prepare(sample, faces, *v._views([sample])[0][0])
        if 2 <= i < 2 + expected:
            assert frame_result.recropped and frame_result.track == "f1"
    assert v.counts["crop_recoveries"] == v.counts["crop_retries"] == expected
    assert v.counts["face_lost"]
