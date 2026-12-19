from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from emotionscope.contracts import Query, Retention, SessionRequest
from emotionscope.core.clock import Sampler
from emotionscope.core.events import Draft, quality
from emotionscope.core.fusion import Fusion
from emotionscope.research import summarize
from emotionscope.review import reduce_rows
from emotionscope.sources.file import Sample
from emotionscope.storage.store import Store
from emotionscope.views import EMOTIONS, overview
from emotionscope.vision import dynamics, focus, pipeline, temporal
from emotionscope.vision.models import Face


def frame():
    return {
        "top": "neutral",
        "scores": dict(
            zip(temporal.SCORES, [0.034, 0.033, 0.037, 0.047, 0.421, 0.321, 0.107], strict=True)
        ),
        "valence": -0.18,
        "arousal": 0.27,
    }


def units():
    return {"scale": "probability", "values": {k: (i % 9) / 10 for i, k in enumerate(temporal.AUS)}}


def signal(topic, t, data, track="f1"):
    return Draft(topic, t, data, track=track, source="pyfeat-2.8", quality=0.99)


def decision(t, name="sad"):
    return {
        "model": "conv16-v1",
        "from_ms": max(0, t - 4000),
        "to_ms": t,
        "top": name,
        "scores": {k: float(k == name) for k in temporal.CLASSES},
    }


def test_causal_per_face_windows_and_frozen_scores():
    model = temporal.Temporal()
    single, au = frame(), units()
    for t in range(0, 700, 100):
        assert model.update("f1", t, single, au) is None
    assert model.update("f2", 700, single, au) is None
    prediction = model.update("f1", 700, single, au)
    assert (prediction["from_ms"], prediction["to_ms"]) == (0, 700)
    assert prediction["scores"] == pytest.approx(
        {
            "angry": 0.0370143,
            "disgust": 0.0598793,
            "fear": 0.1312248,
            "happy": 0.0096112,
            "neutral": 0.4603525,
            "sad": 0.3019179,
        },
        abs=1e-6,
    )
    for t in range(800, 4200, 100):
        prediction = model.update("f1", t, single, au)
    assert prediction["from_ms"] == 100 and "f2" not in model.tracks
    assert single == frame() and au == units()
    assert model.update("f1", 4361, single, au) is None
    assert model.update("f1", 0, single, au) is None
    assert len(model.tracks["f1"]) == 1
    for unusable in (None, {**au, "scale": "intensity_0_5"}, {**au, "values": {}}):
        assert model.update("f1", 100, single, unusable) is None
        assert not model.tracks


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
def test_light_preset_reaches_temporal_window_on_real_frame_grids(fps):
    visual, face = Sampler(15), Sampler(5)
    source = (round(i * 1_000_000 / fps) for i in range(fps * 12))
    samples = [round(t / 1000) for t in source if visual.due(t) and face.due(t)]
    assert len(samples) == 60
    assert max(np.diff(samples)) <= temporal.GAP_MS


def test_temporal_contract_preserves_single_frame_and_rejects_mixed_labels():
    data = {**frame(), "temporal": decision(700)}
    draft = signal("face.expression", 700, data)
    assert draft.event("s", 0, 1).data["top"] == "neutral"
    assert temporal.preferred(data)["top"] == "sad"
    req = SimpleNamespace(channels=["visual"], modules=["state.expression"], attribution="unknown")
    assert Fusion(req, 0).feed(draft)[0].data["top"] == "sad"
    for bad in (
        {"to_ms": 800},
        {"from_ms": 700},
        {"top": "neutral"},
        {"scores": {**decision(700)["scores"], "surprise": 0.0}},
    ):
        data["temporal"] = {**decision(700), **bad}
        with pytest.raises(ValidationError):
            draft.event("s", 0, 1)


def fake_visual(monkeypatch, still=False):
    monkeypatch.setattr(pipeline, "frame_quality", lambda *args: 0.99)
    req = SessionRequest(
        source={"kind": "asset", "asset_id": "a"},
        mode="batch",
        modules=["face.box", "face.au", "face.expression"],
        channels=["visual"],
        backend="cpu",
    )
    expr = SimpleNamespace(
        torch=None,
        device="cpu",
        reason=None,
        runtime=lambda: {"backend": "cpu"},
        infer_many=lambda pairs: [(frame(), units(), face) for _, face in pairs],
    )
    detector = SimpleNamespace(
        device="cpu",
        detect_many=lambda images: [
            [Face([0.15, 0.15, 0.65, 0.65], score=0.97)] if image[0, 0, 0] else [] for image in images
        ],
    )
    pool = SimpleNamespace(classifier=lambda _: expr, expr=expr, detector=lambda: detector)
    return pipeline.Visual(pool, req, 0, still=still)


def test_batch_and_stream_use_the_same_boundaries(monkeypatch):
    # Two faces separated by a scene cut, then a one-frame tracking loss.
    values = [10] * 9 + [130] * 9 + [0] + [130] * 9
    samples = []
    for i, v in enumerate(values):
        rgb = np.full((48, 64, 3), v or 130, dtype=np.uint8)
        rgb[0, 0] = v
        samples.append(Sample("visual", i * 100000, rgb))

    def readings(rows):
        return [
            next(e for e in group if e.topic == "face.expression" and e.status == "ok").data
            if i != 18
            else None
            for i, group in enumerate(rows)
        ]

    scene = fake_visual(monkeypatch)
    batch = readings(scene.analyze(samples))
    stream = fake_visual(monkeypatch)
    assert readings([stream.step(s) for s in samples]) == batch
    assert [i for i, row in enumerate(batch) if row and row["temporal"]] == [
        7,
        8,
        16,
        17,
        *range(19, 28),
    ]
    assert all({k: row[k] for k in frame()} == frame() for row in batch if row)
    assert batch[26]["temporal"]["from_ms"] == 900
    assert scene.runtime["conv16"]["version"] == temporal.MODEL and scene.cost["conv16_ms"] > 0
    image = fake_visual(monkeypatch, still=True)
    assert readings([image.step(samples[0])]) == [frame()]
    assert "conv16" not in image.runtime


@pytest.fixture
def stub_readouts(monkeypatch):
    # Exercise the actual window/association logic without opening any weights.
    monkeypatch.setattr(temporal, "weights", object)
    monkeypatch.setattr(temporal, "predict", lambda *_: np.eye(6)[4])
    monkeypatch.setattr(dynamics, "weights", object)
    monkeypatch.setattr(dynamics, "predict", lambda *_: np.array([0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]))


@pytest.mark.parametrize(
    "reason,delta,keep",
    [
        ("face_lost", 100, True),
        ("low_quality", 300, True),
        ("unmatched_face", 500, True),
        ("face_lost", 501, False),
        ("track_changed", 100, False),
        ("select_face", 100, False),
        ("classifier_unavailable", 100, False),
    ],
)
def test_both_windows_recover_only_from_a_short_confirmed_dropout(stub_readouts, reason, delta, keep):
    conv, deep = temporal.Temporal(), dynamics.Dynamics()
    for ms in range(0, 800, 100):
        conv.update("f5", ms, frame(), units())
        deep.update("f5", ms, np.zeros(1))
    for model in (conv, deep):
        model.interrupt("f5", 734, reason)
        if delta >= 300:
            model.interrupt("f5", 940, reason)  # a heartbeat cannot extend the recovery limit
    c = conv.update("f5", 700 + delta, frame(), units())
    d = deep.update("f5", 700 + delta, np.zeros(1))
    if keep:
        assert c["from_ms"] == d["from_ms"] == 0
        assert len(conv.tracks["f5"]) == len(deep.tracks["f5"]) == 9
    else:
        assert c is d is None


def test_interview_dropout_and_low_quality_do_not_restart_or_fill_rows(monkeypatch, stub_readouts):
    v = fake_visual(monkeypatch)
    v.dynamics = dynamics.Dynamics()
    v.pool.expr.infer_context = lambda pairs: [
        (pred, au, face, np.zeros(1)) for pred, au, face in v.pool.expr.infer_many(pairs)
    ]
    monkeypatch.setattr(
        pipeline, "frame_quality", lambda box, dims, pose, gray: 0.1 if gray[0, 0] == 2 else 1
    )

    def sample(ms, code=1):
        rgb = np.full((48, 64, 3), 130, dtype=np.uint8)
        rgb[0, 0] = code
        return Sample("visual", ms * 1000, rgb)

    inputs = [sample(t) for t in range(0, 800, 100)]
    inputs.extend([sample(734, 0), sample(800), sample(900, 2), sample(1000)])
    rows = v.analyze(inputs)
    track = [next(e for e in batch if e.topic == "face.expression") for batch in rows]
    assert track[8].reason == "face_lost" and not track[8].data
    assert track[10].reason == "low_quality" and not track[10].data
    for i in (7, 9, 11):
        assert track[i].data["temporal"]["from_ms"] == track[i].data["dynamics"]["from_ms"] == 0


def test_legacy_replay_respects_explicit_short_gap(stub_readouts):
    records = []
    for ms in range(0, 1100, 100):
        for topic, data in [("face.expression", frame()), ("face.au", units())]:
            records.append(
                {
                    "seq": len(records),
                    "topic": topic,
                    "start_ms": ms,
                    "segment_id": 0,
                    "track_id": "f1",
                    "source": "pyfeat-2.8",
                    "status": "unavailable" if ms == 800 else "ok",
                    "reason": "face_lost" if ms == 800 else None,
                    "data": {} if ms == 800 else data,
                }
            )
    store = SimpleNamespace(iterate=lambda *_: iter(records))
    readings = temporal.replay(store, "s")
    assert readings[18]["from_ms"] == 0 and 16 not in readings
    records[16]["reason"] = "track_changed"
    assert 18 not in temporal.replay(store, "s")


@pytest.mark.parametrize("active,error", [(True, False), (False, False), (True, True)])
def test_yunet_voice_tiebreak_reuses_winner_on_batch_one(monkeypatch, stub_readouts, active, error):
    v = fake_visual(monkeypatch)
    assert v.mode == "pyfeat" and v.plan.limit == 1
    left, right = [0.05, 0.1, 0.40, 0.7], [0.58, 0.1, 0.30, 0.7]
    v.detector.detect_many = lambda images: [[Face(left), Face(right)] for _ in images]
    calls = []

    def infer(pairs):
        assert len(pairs) == 1
        image, item = pairs[0]
        calls.append((int(image[0, 0, 0]), item.box))
        if error and item.box == right:
            raise ValueError("bad secondary crop")
        jaw = 0.04 if item.box == left else 0.38
        return [(frame(), units(), Face(item.box, shape={"jawOpen": jaw}))]

    v.pool.expr.infer_many = infer
    v.voice.append((0 if active else 200, 300))
    rows = v.analyze(
        [Sample("visual", t * 1000, np.full((64, 120, 3), t // 100 + 1, np.uint8)) for t in (0, 100)]
    )
    expected = right if active and not error else left
    assert [next(r.data["xywh"] for r in group if r.topic == "face.box") for group in rows] == [
        expected,
        expected,
    ]
    assert v.counts["expression"] == 2
    assert v.counts["auto_voice_unavailable"] == int(error)
    assert calls[-1] == (2, expected)
    if active and not error:
        assert calls == [(1, left), (1, right), (2, right)]
    if not active:
        assert calls == [(1, left), (2, left)]


@pytest.mark.parametrize("moved", [False, True])
def test_multi_face_windows_resume_only_on_same_track_and_position(monkeypatch, stub_readouts, moved):
    v = fake_visual(monkeypatch)
    left, right = [0.05, 0.1, 0.28, 0.7], [0.65, 0.1, 0.30, 0.7]

    class Fixed:
        def embeddings(self, rgb, faces):
            for face in faces:
                yield np.array([0, 1] if face.box == right else [1, 0], np.float32)

    monkeypatch.setattr(focus, "SFace", lambda _: Fixed())
    v.groups = pipeline.FaceGroups(v.pool, False)
    v.people = v.groups.people
    v.matcher = None

    def detect(image):
        i = image[0, 0, 0]
        box = [0.35, 0.1, 0.28, 0.7] if moved and i == 9 else left
        return [Face(right)] if i == 8 else [Face(box), Face(right)]

    v.detector.detect_many = lambda images: [detect(img) for img in images]
    samples = [Sample("visual", i * 100000, np.full((64, 120, 3), i, np.uint8)) for i in range(10)]
    rows = v.analyze(samples)
    readings = [{r.track: r for r in group if r.topic == "face.expression"} for group in rows]
    assert readings[8]["f1"].reason == "face_lost"
    assert readings[8]["f2"].data["temporal"]["from_ms"] == 0
    assert readings[9]["f2"].data["temporal"]["from_ms"] == 0
    assert (readings[9]["f1"].data["temporal"] is None) == moved
    cuts = [r for r in rows[9] if r.topic == "system.quality" and r.reason == "track_changed"]
    assert [r.track for r in cuts] == (["f1"] if moved else [])
    if cuts:
        assert rows[9].index(cuts[0]) < rows[9].index(readings[9]["f1"])


def test_bad_checkpoint_can_only_fall_back_to_raw(monkeypatch, tmp_path):
    path = tmp_path / "invalid.safetensors"
    path.write_bytes(b"bad")
    with pytest.raises(ValueError, match="checkpoint"):
        temporal.load_weights(path)
    monkeypatch.setattr(temporal, "weights", lambda: None)
    visual = fake_visual(monkeypatch)
    assert visual.runtime["conv16"]["reason"] == "conv16_unavailable"
    sample = Sample("visual", 0, np.ones((48, 64, 3), dtype=np.uint8))
    rows = visual.step(sample)
    assert any(e.reason == "conv16_unavailable" for e in rows)
    face = next(e for e in rows if e.topic == "face.expression")
    assert face.data == {**frame(), "temporal": None}


def create(store, kind="video"):
    store.create(
        {
            "id": "u",
            "kind": kind,
            "created_ms": 0,
            "progress_ms": 6000,
            "segment_id": 0,
            "request": {"retention": {"signals": True}},
        }
    )


def test_stored_readout_and_raw_projection_after_reopen(tmp_path, monkeypatch):
    db = Store(tmp_path)
    create(db)
    rows = []
    for t in range(0, 2200, 100):
        window = decision(t, "sad" if t < 1400 else "happy") if t >= 700 else None
        rows.append(signal("face.expression", t, {**frame(), "temporal": window}))
    db.append("u", rows, 0, Retention())
    db.close()
    monkeypatch.setattr(
        temporal, "replay", lambda *_: pytest.fail("new rows must use stored predictions")
    )
    db = Store(tmp_path)
    try:
        default = overview(db, "u", 0, 2200, segment=0, metric="sad")
        raw = overview(db, "u", 0, 2200, segment=0, metric="sad", single_frame=True)
        assert default["emotions"][7][4] is True
        smoothed = overview(db, "u", 0, 2200, segment=0, metric="sad", smoothing=True)
        # Display-only handoff blends the six shared classes at capture cadence.
        first = dict(smoothed["series"]["expression"])[700]
        assert 0.321 < first < 0.7
        assert smoothed["emotions"] == default["emotions"]
        assert smoothed["trend"][7][2][EMOTIONS.index("sad")] == first
        assert smoothed["trend"][7][2][EMOTIONS.index("surprise")] == 0
        assert default["emotions"][7][2][EMOTIONS.index("sad")] == 1
        assert raw["emotions"][7][2][EMOTIONS.index("sad")] == 0.321
        assert [700, 1.0] in default["series"]["expression"] and [700, 0.321] in raw["series"][
            "expression"
        ]
        assert [(r["previous"], r["name"]) for r in default["transitions"]] == [("sad", "happy")]
        assert raw["transitions"] == []
        assert all(
            v is None
            for ms, v in overview(db, "u", 0, 2200, segment=0, metric="surprise")["series"][
                "expression"
            ]
            if ms >= 700
        )
        assert raw["emotions"] == overview(db, "u", 0, 2200, segment=0, single_frame=True)["emotions"]
        events = list(db.iterate("u", Query(from_ms=700, to_ms=900), workbench=True))
        assert events[0]["data"] == {**frame(), "temporal": decision(700)}
        assert reduce_rows(events)["faces"]["f1"]["top"] == "sad"
        assert summarize(events, 700, 900, "f1")["expressions"] == {"sad": 2}
    finally:
        db.close()


def test_legacy_replay_is_read_only_and_pairs_by_time_track_segment(tmp_path):
    db = Store(tmp_path)
    try:
        create(db)
        for seg in (0, 1):
            rows = []
            for t in range(0, 1900, 100):
                for track in ("f1", "f2"):
                    rows.append(signal("face.expression", t, frame(), track))
                    if not (track == "f2" and t == 500):
                        rows.append(signal("face.au", t, units(), track))
                if t == 900 and seg == 0:
                    rows.append(quality(t, "scene", "scene_cut"))
            db.append("u", rows, seg, Retention())
        query = Query(topics=["face.expression"], limit=3)
        untouched = list(db.iterate("u", query))
        decorated = {
            (r["segment_id"], r["track_id"], r["start_ms"]): r["data"]["temporal"]
            for r in db.iterate("u", query, workbench=True)
        }
        assert decorated[0, "f1", 700] and decorated[0, "f2", 700] is None
        assert decorated[0, "f1", 900] is None and decorated[1, "f1", 900]
        assert decorated[0, "f2", 1600]["from_ms"] == 900
        assert list(db.iterate("u", query)) == untouched and all(
            r["data"] == frame() for r in untouched
        )
    finally:
        db.close()
