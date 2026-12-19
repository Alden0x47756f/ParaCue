from emotionscope.contracts import Retention, Query
from emotionscope.views import overview, Columns, Expressions
from emotionscope.storage.store import Store
from emotionscope.core.events import Draft


def test_distributions_preserve_sampling_track_and_gaps():
    col = Expressions()

    def add(t, happy, track="f1", seg=0):
        col.sample(
            dict(
                start_ms=t,
                end_ms=t,
                segment_id=seg,
                track_id=track,
                status="ok" if happy is not None else "unavailable",
                data={"scores": {"neutral": 1 - happy, "happy": happy}} if happy is not None else {},
            )
        )

    add(0, 1)
    add(100, 0)
    add(400, None)
    add(500, 0.8, "f2")
    add(600, 0.9, "f2", 1)
    add(1400, 0.9, "f2", 1)
    assert col.distribution(80, 300, 4)[0] == [80, 100, [0, 1, 0, 0, 0, 0, 0], "f1"]
    assert col.distribution(0, 400, 1) == [[0, 400, [0.75, 0.25, 0, 0, 0, 0, 0], "f1"]]
    assert col.distribution(400, 500, 3) == [[400, 500, None]]
    assert col.distribution(500, 700, 1) == [[500, 700, None]]
    assert not col.distribution(1200, 1300, 5)
    assert col.distribution(600, 1500, 1) == [[600, 1401, None]]
    assert len(col.distribution(0, 1600, 4)) <= 4


def test_decimation_preserves_order_and_gaps():
    c = Columns()
    for i in range(1000):
        c.append(i, i, {"v": 1 if i == 237 else -1 if i == 238 else None if i == 701 else 0})
    pts = c.reduce("v", 0, 1000, 50, False)
    assert len(pts) <= 100 and [237, 1] in pts and [238, -1] in pts and [701, None] in pts
    assert pts == sorted(pts)
    c.append(31, 32, {"v": 0.55})
    assert [31, 0.55] in c.reduce("v", 24, 38, 50, False)


def test_projection_includes_late_arrivals_and_intervals(tmp_path):
    db = Store(tmp_path)
    db.create(
        dict(
            id="u",
            created_ms=0,
            progress_ms=9000,
            segment_id=0,
            request={"retention": {"signals": True}},
        )
    )
    db.append(
        "u",
        [Draft("audio.vad", i, dict(speech=True, p_speech=0.9), i + 20) for i in range(0, 25000, 20)],
        0,
        Retention(),
    )
    frame = overview(db, "u", begin=22440, end=22500)
    assert len(frame["speech"]) == 1 and not frame["events"]
    db.append("u", [Draft("user.marker", 22450, {"label": "校验"}, key="m")], 0, Retention())
    assert len(overview(db, "u", begin=22440, end=22500)["events"]) == 1
    db.append("u", [Draft("user.marker", 22450, {"label": "修订"}, key="m", rev=2)], 0, Retention())
    assert overview(db, "u", begin=22440, end=22500)["events"][0]["data"]["label"] == "修订"
    zoomed = overview(db, "u", begin=40, end=200)
    assert not zoomed["events"] and zoomed["marker_times"] == [22450]
    db.append(
        "u",
        [Draft("audio.vad", 100, dict(speech=True, p_speech=0.9), 22000, key="long")],
        1,
        Retention(),
    )
    assert len(list(db.iterate("u", Query(from_ms=21998, to_ms=22000, segment_id=1)))) == 1
    assert not db.events("u", Query(from_ms=22000, to_ms=22001, segment_id=1))["data"]
    db.close()


def test_face_selector_shares_audio_but_not_au_curves_or_actions(tmp_path):
    store = Store(tmp_path)
    policy = Retention(signals=True)
    try:
        store.create(
            dict(
                id="multi",
                created_ms=0,
                name="fixture",
                progress_ms=1000,
                request=dict(subject="multi", retention=policy.model_dump()),
            )
        )
        rows = []
        for time in (0, 100, 200):
            for face, top, x in (("f1", "happy", 0.8), ("f2", "neutral", 0.1)):
                rows.extend(
                    [
                        Draft("face.box", time, dict(xywh=[0, 0, 0.2, 0.2], det_score=0.9), track=face),
                        Draft(
                            "face.au", time, dict(values={"AU12": x}, scale="probability"), track=face
                        ),
                        Draft("face.expression", time, dict(scores={top: 1}, top=top), track=face),
                    ]
                )
            rows.append(Draft("audio.prosody", time, dict(f0_hz=110, rms_dbfs=-30, pause_ms=0)))
        rows.append(
            Draft(
                "face.action",
                210,
                dict(kind="blink", peak_ms=240, strength=0.5, evidence=["e"]),
                290,
                "f1",
            )
        )
        store.append("multi", rows, 0, policy)
        first = overview(store, "multi", end=500, segment=0, track="f1")
        projection = store.projection
        second = overview(store, "multi", end=500, segment=0, track="f2")
        assert store.projection is projection
        assert [r["frames"] for r in first["face_tracks"]] == [3, 3]
        assert first["face_track"] == "f1" and second["face_track"] == "f2"
        assert first["series"]["pitch"] == second["series"]["pitch"]
        assert first["series"]["au"] != second["series"]["au"]
        assert first["series"]["expression"] != second["series"]["expression"]
        assert first["events"][0]["track_id"] == "f1" and not second["events"]
        assert {e[-1] for e in first["emotions"] if e[2]} == {"f1"}
        assert {e[-1] for e in second["emotions"] if e[2]} == {"f2"}
    finally:
        store.close()
