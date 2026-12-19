"""Session-limited regrouping. No photographs or external model services needed."""

import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from emotionscope.analysis import review
from emotionscope.contracts import Query, Retention, SessionRequest
from emotionscope.core.events import Draft
from emotionscope.sources.file import Sample
from emotionscope.storage.store import Store
from emotionscope.views import overview
from emotionscope.vision import focus
from emotionscope.vision.groups import FaceGroups
from emotionscope.vision.identity import MAX_GROUPS, SAMPLES, People, SecondLook, SparseMatcher
from emotionscope.vision.models import Face
from emotionscope.vision.pipeline import Visual

A, B, C = np.eye(3, dtype=np.float32)
P = np.array([[0.3, 0.3], [0.65, 0.3], [0.5, 0.5], [0.4, 0.61], [0.6, 0.61]], np.float32)
RECT = [0.2, 0.15, 0.6, 0.65]


def observe(book, key, v):
    book.observe(key, 0, v)
    return book.observe(key, 400, v)


def test_gallery_sparse_bounded_seek_and_transitive_earliest():
    book = People()
    assert observe(book, "f11", A) == "f11"
    assert book.confirmed == ["f11"]
    assert book.observe("f11", 440, A) == "f11"
    assert book.samples == 2
    assert book.observe("f4", 900, A) == "f4"
    assert book.observe("f1", 1400, A) == "f1"
    assert book.aliases == {"f11": "f1", "f4": "f1"}
    assert book.confirmed == ["f1"]
    book.seek()
    assert book.due("f1", 100)
    for i in range(20):
        book.observe("f11", 100 + i * 1400, A)
    assert len(book.gallery["f1"]) <= SAMPLES
    assert not People().aliases
    assert json.loads(json.dumps(book.aliases)) == book.aliases


def test_reacquired_face_cannot_join_a_co_visible_group_through_another_key():
    book = People()
    book.together(["f8", "f4"])
    observe(book, "f8", A)
    observe(book, "f4", B)
    # A previously unseen early fragment merges back into f8. Its entire
    # component must inherit f8's exclusions, including on later seeks.
    assert book.observe("f1", 1000, A) == "f1"
    assert book.root("f8") == "f1"
    assert book.excluded["f1"] == {"f4"}
    assert book.excluded["f4"] == {"f1"}
    book.seek()
    assert book.observe("f4", 600, A) == "f4"
    assert book.observe("f4", 1400, A) == "f4"
    assert book.root("f4") != "f1"
    book.together(["f2", "f8"])
    assert book.recover("f2", "f8") == "f1"
    assert book.root("f2") == "f2"
    assert book.recover("f3", "f4") == "f3"
    assert book.root("f4") == "f3"
    assert "f1" in book.excluded["f3"]


def test_ambiguous_bridge_rejected_even_for_close_vectors():
    book = People()
    book.together(["f1", "f2"])
    observe(book, "f1", A)
    observe(book, "f2", B)
    mixed = (A + B) / np.sqrt(2)
    assert book.likely(mixed) is None
    for t in [0, 400, 900, 2200]:
        assert book.observe("f3", t, mixed) == "f3"
    assert not book.aliases
    assert book.likely(A) == "f1"
    assert book.likely(B) == "f2"
    assert book.likely(np.zeros(3)) is None


def test_bad_observations_do_not_enter_clean_gallery_or_poison_another_face():
    book = People()
    for v in (None, np.zeros(3), np.full(3, np.nan)):
        assert book.observe("f1", 0, v) == "f1"
    assert not book.gallery
    observe(book, "f1", A)
    for t in (1500, 3000):
        book.observe("f1", t, B)
    assert len(book.gallery["f1"]) == 2
    assert observe(book, "f2", B) == "f2"
    assert not book.aliases


def test_limit_keeps_earliest_gallery_and_does_not_force_other_matches():
    book = People()
    for i, v in enumerate(np.eye(MAX_GROUPS + 1, dtype=np.float32), 1):
        assert book.observe(f"f{i}", 0, v) == f"f{i}"
    assert len(book.gallery) == MAX_GROUPS
    assert "f1" in book.gallery
    assert not book.aliases


def test_optional_model_unavailable_keeps_face_measurements(monkeypatch):
    def offline(_):
        raise OSError("no weights")

    monkeypatch.setattr(focus, "SFace", offline)
    frame = np.zeros((120, 130, 3), np.uint8)
    m = SparseMatcher(None)
    assert m.sample(frame, frame[:, :, 0], Face(RECT, landmarks5=P), "f1", 0) == (None, False)
    assert m.reason == "sface_unavailable"


def test_second_look_checks_geometry_under_a_per_position_cooldown():
    people = People()
    observe(people, "f2", A)
    frame = np.zeros((200, 200, 3), np.uint8)
    crop_face = Face([0.31, 0.3, 0.38, 0.4], landmarks5=P)
    hits = [crop_face]
    detector = SimpleNamespace(detect=lambda _: hits)
    retry = SecondLook(SimpleNamespace(detector=lambda: detector))
    model = SimpleNamespace(embeddings=lambda *_: iter([A]))
    assert retry.match(model, people, frame, Face(RECT), 0) is A
    assert retry.match(model, people, frame, Face(RECT), 200) is None
    hits.append(crop_face)
    assert retry.match(model, people, frame, Face(RECT), 900) is None
    hits[:] = [Face([0.83, 0.1, 0.1, 0.1], landmarks5=P)]
    assert retry.match(model, people, frame, Face(RECT), 2000) is None
    hits[:] = [crop_face]
    assert (
        retry.match(SimpleNamespace(embeddings=lambda *_: iter([B])), people, frame, Face(RECT), 3000)
        is None
    )
    assert (retry.count, retry.recovered) == (4, 1)
    assert people.samples == 2


def test_frame_match_is_unique_and_never_refreshes_with_a_stale_vector(monkeypatch):
    vectors = [A]
    monkeypatch.setattr(focus, "SFace", lambda _: SimpleNamespace(embeddings=lambda *_: iter(vectors)))
    g = FaceGroups(None, False)
    rgb = np.random.default_rng(11).integers(0, 255, (150, 150, 3), dtype=np.uint8)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    face = Face(RECT, landmarks5=P)
    assert g.assign(rgb, gray, [face], 0)[0][0][0] == "f1"
    vectors[0] = None
    for t in (350, 650):
        assert g.assign(rgb, gray, [face], t)[0][0][0] == "f1"
    assert g.assign(rgb, gray, [face], 1000)[0][0][0] == "f1"
    assert g.people.samples == 1
    assert g.assign(rgb, gray, [face], 1100, cut=True)[0][0][0] != "f1"


def test_reverse_shot_and_unpinned_return_to_a_single_face(monkeypatch):
    # Same location, same average brightness, two different visual patterns.
    side = 180
    y, x = np.indices((side, side))

    def frame(t, code):
        img = ((((x if code == 1 else y) // 18) % 2) * 55 + 70).astype(np.uint8)
        img[0, 0] = code
        return Sample("visual", t * 1000, cv2.cvtColor(img, cv2.COLOR_GRAY2RGB))

    def detect(img):
        code = img[0, 0, 0]
        return [Face(RECT, landmarks5=P)] * (2 if code == 3 else 1)

    class Fixed:
        def embeddings(self, image, faces):
            for _ in faces:
                yield A if image[0, 0, 0] == 1 else B

    monkeypatch.setattr(focus, "SFace", lambda _: Fixed())
    pool = SimpleNamespace(mp=SimpleNamespace(detect=detect), landmarker=lambda: None)
    req = SessionRequest(
        source={"kind": "asset", "asset_id": "x"},
        mode="live",
        vision="mediapipe",
        channels=["visual"],
        modules=["face.box"],
    )
    v = Visual(pool, req, 0)

    def track(t, k):
        rows = v.step(frame(t, k))
        return next((r.track for r in rows if r.topic == "face.box" and r.status == "ok"), None)

    assert track(0, 1) == "f1"
    assert track(100, 2) == "f2"
    # Duplicate boxes no longer force a manual choice or break an existing ID.
    assert track(200, 3) == "f2"
    assert track(300, 2) == "f2"
    v.selection_missed()
    assert track(400, 2) is None
    v.select(None)
    assert track(500, 2) is not None


@pytest.fixture
def db(tmp_path):
    db = Store(tmp_path)
    db.create(
        {
            "id": "s",
            "created_ms": 1,
            "status": "completed",
            "progress_ms": 3000,
            "duration_ms": 3000,
            "segment_id": 0,
            "request": {
                "subject": "multi",
                "retention": {"signals": True},
                "range": {"from_ms": 0, "to_ms": None},
            },
        }
    )
    try:
        yield db
    finally:
        db.close()


def segment(db, k, t, happy):
    rows = []
    for ms in (t, t + 100):
        rows.extend(
            [
                Draft("face.box", ms, {"xywh": RECT, "det_score": 0.9}, track=k),
                Draft(
                    "face.expression",
                    ms,
                    {
                        "scores": {"happy": happy, "neutral": 1 - happy},
                        "top": "happy" if happy > 0.5 else "neutral",
                    },
                    track=k,
                ),
            ]
        )
    rows.append(
        Draft(
            "body.action",
            t,
            {"kind": "hand_at_chin", "samples": 3},
            t + 150,
            k,
            source="posture-v1",
            key=k + "hand",
        )
    )
    db.append("s", rows, 0, Retention(signals=True))


def test_projection_merges_count_curves_and_actions_without_mutating_the_journal(db):
    segment(db, "f2", 200, 0.85)
    segment(db, "f4", 1000, 0.05)
    segment(db, "f6", 1500, 0.65)
    before = overview(db, "s", track="f4")
    assert len(before["face_tracks"]) == 3
    db.update("s", face_aliases={"f4": "f2"})
    after = overview(db, "s", track="f4")
    assert after["face_track"] == "f2"
    assert [r["frames"] for r in after["face_tracks"]] == [4, 2]
    assert {e["track_id"] for e in after["events"]} == {"f2"}
    assert {e.get("source_track_id") for e in after["events"]} == {None, "f4"}
    assert [p[1] for p in after["series"]["expression"]] == pytest.approx([0.85, 0.85, 0.05, 0.05])
    assert not after["transitions"]
    q = Query(topics=["body.action"])
    raw = list(db.iterate("s", q))
    assert [x["track_id"] for x in raw] == ["f2", "f4", "f6"]
    assert all("source_track_id" not in r for r in raw)
    assert [x["track_id"] for x in db.iterate("s", q, workbench=True)] == ["f2", "f2", "f6"]
    db.update("s", face_aliases={"f4": "f2", "f6": "f2"})
    all_faces = overview(db, "s", track="f6")
    assert all_faces["face_tracks"] == [{"id": "f2", "start_ms": 200, "last_ms": 1600, "frames": 6}]
    # A fresh session view must agree with the incremental one.
    db.projection = None
    assert all_faces == overview(db, "s", track="f2")


def test_confirmation_stops_at_original_track_boundary_but_can_start_again(db):
    segment(db, "f1", 100, 0.08)
    segment(db, "f3", 300, 0.9)
    db.update("s", face_aliases={"f3": "f1"})
    line = {"start_ms": 100, "end_ms": 650, "segment_id": 0}
    assert review.visible_ranges(db, "s", line, "f1", None) == [[100, 300]]
    assert review.visible_ranges(db, "s", line, "f3", [300, 650]) == [[300, 620]]
