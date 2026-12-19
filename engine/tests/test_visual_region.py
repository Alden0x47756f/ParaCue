"""Video region tests use synthetic pixels, fake detectors and a temporary store."""

from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from emotionscope.contracts import Control, ServiceError, SessionRequest
from emotionscope.core.jobs import Job, Runner
from emotionscope.service import SessionService
from emotionscope.settings import Settings
from emotionscope.sources.file import Sample
from emotionscope.vision.models import Face, retry_landmarks
from emotionscope.vision.pipeline import Visual

AREA = [0.5, 0.25, 0.25, 0.5]


def request(**kwargs):
    return SessionRequest(
        source={"kind": "asset", "asset_id": "x"},
        mode="live",
        follow_player=True,
        vision="mediapipe",
        channels=["visual"],
        modules=["face.box"],
        **kwargs,
    )


@pytest.mark.parametrize("area", [[0, 0, 0, 1], [-0.1, 0, 1, 1], [0, 0.2, 1, 0.9], [0, 1]])
def test_invalid_region(area):
    with pytest.raises(ValidationError):
        request(visual_region=area)
    with pytest.raises(ValidationError):
        Control(action="region", at_ms=100, visual_region=area)


def test_region_requires_time_and_compatible_source_and_selection():
    with pytest.raises(ValidationError):
        Control(action="region", visual_region=AREA)
    with pytest.raises(ValidationError):
        request(visual_region=AREA, selected_point=[0.2, 0.5])
    with pytest.raises(ValidationError):
        SessionRequest.model_validate(
            {
                **request().model_dump(),
                "channels": ["audio"],
                "modules": ["audio.vad"],
                "visual_region": AREA,
            }
        )


@pytest.mark.parametrize("mode", ["pyfeat", "mediapipe"])
def test_detectors_and_selection_use_crop_but_match_in_original_frame(mode):
    rgb = np.zeros((200, 400, 3), np.uint8)
    rgb[50:150, 200:300] = 77
    sample = Sample("visual", 0, rgb)
    local = Face(
        [0.1, 0.2, 0.8, 0.6],
        mesh=np.array([[0.2, 0.4, -0.1]], np.float32),
        landmarks5=np.full((5, 2), 0.5, np.float32),
    )

    def detect(image):
        assert image.shape == (100, 100, 3) and np.all(image == 77)
        return [local]

    pool = SimpleNamespace(
        mp=SimpleNamespace(detect=detect),
        landmarker=lambda: None,
        expr=SimpleNamespace(torch=None),
    )
    visual = Visual(pool, request(visual_region=AREA), 0)
    visual.mode = mode
    visual.detector = SimpleNamespace(detect_many=lambda images: [detect(img) for img in images])
    picked = []
    visual._pick = lambda faces, image, gray, ms: picked.append((faces[0], image))
    visual.select([0.625, 0.5], sample)
    face, original = picked[0]
    assert original is rgb
    np.testing.assert_allclose(face.box, [0.525, 0.35, 0.2, 0.3])
    np.testing.assert_allclose(face.mesh, [[0.55, 0.45, -0.025]])
    np.testing.assert_allclose(face.landmarks5, [[0.625, 0.5]] * 5)
    np.testing.assert_allclose(local.mesh, [[0.2, 0.4, -0.1]])
    gray, scene = visual._views([sample])[0][0]
    assert gray.shape == rgb.shape[:2] and np.all(scene == 77)


def test_background_cut_outside_crop_does_not_interrupt_face_events():
    def detect(image):
        assert image.shape == (100, 100, 3) and np.all(image == 77)
        return [Face([0.1, 0.2, 0.8, 0.6])]

    pool = SimpleNamespace(mp=SimpleNamespace(detect=detect), landmarker=lambda: None)
    visual = Visual(pool, request(visual_region=AREA), 0)
    visual.matcher = None
    for ms, background in [(0, 0), (33, 255)]:
        rgb = np.full((200, 400, 3), background, np.uint8)
        rgb[50:150, 200:300] = 77
        rows = visual.step(Sample("visual", ms * 1000, rgb))
        assert not any(row.reason == "scene_cut" for row in rows)
        box = next(row for row in rows if row.topic == "face.box")
        assert box.track == "f1"
        np.testing.assert_allclose(box.data["xywh"], [0.525, 0.35, 0.2, 0.3])


def test_retry_near_edge_never_sees_pixels_outside_region():
    rgb = np.zeros((200, 400, 3), np.uint8)
    rgb[50:150, 200:300] = 77
    box = [0.5, 0.25, 0.1, 0.2]

    def detect(image):
        assert image.shape == (80, 80, 3) and np.all(image == 77)
        return [Face(box, mesh=np.array([[0, 0, 0.1], [0.5, 0.5, -0.1]], np.float32))]

    face = retry_landmarks(SimpleNamespace(detect=detect), rgb, box, AREA)
    np.testing.assert_allclose(face.box, box, atol=1e-6)


@pytest.mark.parametrize("paused", [False, True])
def test_live_region_change_restarts_at_player_and_forgets_focus(tmp_path, paused):
    svc = SessionService(tmp_path, settings=Settings(), start_worker=False)
    job = Job("test", request(), paused=paused)
    svc.jobs[job.id] = job
    try:
        svc.store.create(
            dict(
                id=job.id,
                kind="video",
                asset_id="x",
                created_ms=0,
                duration_ms=9000,
                segment_id=0,
                status="paused" if paused else "running",
                request=job.req.model_dump(),
            )
        )
        runner = Runner(svc, job)
        runner.pool = SimpleNamespace(
            mp=SimpleNamespace(detect=lambda rgb: []), landmarker=lambda: None
        )
        runner.playback = lambda *args: nullcontext([])
        seen = []

        def iterate(items, base):
            seen.append((job.start, runner.v.region, runner.v.track))
            assert runner.v.focus is None and not runner.v.people.gallery and job.paused == paused
            if job.segment == 2:
                runner.real_samples["visual"] = 1
                return
            runner.v.focus = object()
            runner.v.people.gallery["f1"] = [object()]
            job.user_point = [0.1, 0.5], 0, None
            area = AREA if job.segment == 0 else None
            ctl = Control(action="region", at_ms=1200 + job.segment * 500, visual_region=area)
            saved = svc.control(job.id, ctl, expected_segment=job.segment)
            assert saved["request"]["visual_region"] == area and job.user_point is None
            if area:
                with pytest.raises(ServiceError):
                    svc.control(job.id, Control(action="select", point=[0.1, 0.1]))
            job.check()

        runner.iterate = iterate
        runner.run({"kind": "video", "duration_ms": 9000})
        assert seen == [(0, None, "f1"), (1200, AREA, "f2"), (1700, None, "f3")]
        saved = svc.store.session(job.id)
        assert saved["segment_id"] == 2 and saved["request"]["visual_region"] is None
    finally:
        svc.jobs.clear()
        svc.close()
