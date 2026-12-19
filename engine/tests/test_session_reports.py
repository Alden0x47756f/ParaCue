"""Deterministic request scheduling, evidence and history. No external model or media."""

import itertools
import json
import threading
from types import SimpleNamespace

import pytest
from emotionscope.behavior import analyze
from emotionscope.cloud import Cloud
from emotionscope.contracts import Retention, ServiceError
from emotionscope.core.events import Draft
from emotionscope.intervals import GLOBAL, Run, encode, overview_input, window
from emotionscope.service import SessionService
from emotionscope.storage.store import Store

SID = "sample"
POLICY = Retention(transcript=True)


def init(store, policy=POLICY):
    store.create(
        {
            "id": SID,
            "created_ms": 0,
            "duration_ms": 18000,
            "progress_ms": 0,
            "ready_ms": 0,
            "segment_id": 0,
            "kind": "video",
            "status": "running",
            "modules": ["speech.text"],
            "request": {
                "source": {"kind": "asset"},
                "channels": ["audio", "visual"],
                "range": {"from_ms": 1000, "to_ms": 18000},
                "mode": "batch",
                "follow_player": True,
                "retention": policy.model_dump(),
            },
        }
    )

    def say(a, b, text):
        return Draft(
            "speech.text",
            a,
            {"text": text, "final": True, "language": "zh", "speaker_id": "s1"},
            b,
            "a1",
        )

    store.append(
        SID,
        [
            say(700, 1500, "outside"),
            say(5000, 7000, "cross"),
            say(12000, 13000, "last"),
            say(17300, 18500, "outside"),
            Draft("user.marker", 12000, {"label": "private"}),
            *[
                Draft("audio.prosody", t, {"f0_hz": 100 + t // 200, "rms_dbfs": -20, "pause_ms": 0})
                for t in (1100, 6100, 11500, 16500)
            ],
        ],
        0,
        policy,
    )


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path)
    init(store)
    yield store
    store.close()


def test_cross_boundary_utterances_and_history_policy(db):
    left = window(db, SID, 1000, 18000, 1000, 6000)
    right = window(db, SID, 1000, 18000, 6000, 11000)
    assert left["speech"] == right["speech"]
    assert [x["text"] for x in left["speech"]] == ["cross"]
    assert "speech" not in window(db, SID, 1000, 18000, 16000, 18000)
    assert "private" not in encode([left, right])


def test_playback_intervals_only_see_complete_watched_segments(db):
    calls = []

    def send(record, instruction, raw):
        points = json.loads(raw)
        calls.append((instruction, points))
        return encode({"summary": "test", "moments": [{"id": 1, "observation": "a"}]})

    request = db.session(SID)["request"]
    request.update(mode="live", follow_player=True)
    # Segment 0 contains a transcript ending past the seek and unrelated later events.
    # The skipped middle must stay absent in both local and global requests.
    db.append(
        SID,
        [
            Draft("speech.text", 12000, {"text": "played", "final": True, "language": "en"}, 13500),
            Draft("audio.prosody", 17000, {"f0_hz": 121, "rms_dbfs": -19, "pause_ms": 0}),
        ],
        1,
        POLICY,
    )
    db.update(
        SID,
        request=request,
        segment_id=2,
        played_segments={"0": [1000, 6100], "1": [11000, 18000], "2": [11000, 18000]},
        status="completed",
        progress_ms=18000,
    )
    worker = SimpleNamespace(_send=send, cancel=lambda: None)
    Run(db, SID, 5, {"model": "test"}, [worker, worker]).run()
    state = db.session(SID)["model_run"]
    assert state["state"] == "completed" and state["skipped"] == 1
    assert len(calls) == 4 and calls[-1][0] == GLOBAL
    assert [(p["from_ms"], p["segment"]) for p in calls[-1][1]] == [(1000, 0), (11000, 1), (16000, 1)]
    raw = encode([points for _, points in calls])
    assert "played" in raw and "cross" not in raw and "last" not in raw


def test_live_window_waits_for_audio_and_never_joins_partial_seeks(db):
    request = db.session(SID)["request"]
    request.update(mode="live", follow_player=True)
    db.update(SID, request=request)
    run = Run(db, SID, 5, {"model": "test"}, [])
    info = {"segment_id": 0, "played_segments": {"0": [1000, 6100]}, "ready_ms": 5000}
    assert not list(run.eligible(info, False))
    info.update(ready_ms=7000, played_segments={"0": [1000, 7000]})
    assert list(run.eligible(info, False)) == [(1000, 6000, 0, 1000, 7000)]
    info.update(segment_id=1, played_segments={"0": [1000, 7000], "1": [7000, 11000]}, ready_ms=11000)
    assert not list(run.eligible(info, False))


def test_interval_barrier_order_and_final(db):
    calls = []
    first, second, release = threading.Event(), threading.Event(), threading.Event()

    def send(record, instruction, raw):
        points = json.loads(raw)
        calls.append((instruction, points))
        at = points[0]["from_ms"]
        if instruction == GLOBAL:
            assert db.session(SID)["status"] == "completed"
        elif at == 1000:
            first.set()
            assert release.wait(5)
        elif at == 6000:
            second.set()
        return json.dumps({"summary": f"part {at}", "moments": [{"id": 1, "observation": "a"}]})

    worker = SimpleNamespace(_send=send, cancel=release.set)
    run = Run(db, SID, 5, {"model": "test"}, [worker, worker])
    run.update()
    run.thread.start()
    try:
        db.update(SID, progress_ms=16000, ready_ms=5999)
        assert not first.wait(0.23)
        db.update(SID, ready_ms=11000)
        assert first.wait(3) and second.wait(3)
        assert len(calls) == 2
        db.update(SID, progress_ms=18000, ready_ms=18000)
        assert not run.stop.wait(0.35)
        assert all(msg != GLOBAL and p[0]["from_ms"] < 16000 for msg, p in calls)
        db.update(SID, status="completed")
        release.set()
        run.thread.join(5)
        assert not run.thread.is_alive()
        state = db.session(SID)["model_run"]
        assert state["state"] == "completed" and state["done"] == state["total"] == 4
        assert len(calls) == 5 and calls[-1][0] == GLOBAL
        ordered = calls[-1][1]
        assert [p["from_ms"] for p in ordered] == [1000, 6000, 11000, 16000]
        assert ordered[-1]["to_ms"] == 18000
        assert ordered[0]["speech"] == ordered[1]["speech"]
        assert ordered[0]["previous"] == "part 1000"
        rows = db.reports(SID)
        assert [p["kind"] for p in rows] == ["interval"] * 4 + ["global"]
        assert "_source" not in str(rows)
        assert db.reports(SID, 4) == [rows[-1]]
        assert not run.parts and not run.evidence and run.record is None
    finally:
        run.cancel()
        run.thread.join(5)


@pytest.mark.parametrize("failure", ["format", "timeout"])
def test_10s_partial_failure_is_labelled_and_not_retried(db, failure):
    calls = []

    def send(record, instruction, raw):
        data = json.loads(raw)
        calls.append(data)
        if len(data) == 1 and data[0]["from_ms"] == 11000:
            if failure == "timeout":
                raise ServiceError("CLOUD", "timeout", 502, retryable=True)
            return "{}"
        return json.dumps({"summary": "a", "moments": [{"id": 1, "observation": "b"}]})

    worker = SimpleNamespace(_send=send, cancel=lambda: None)
    db.update(SID, status="completed", progress_ms=18000)
    run = Run(db, SID, 10, {"model": "test"}, [worker, worker])
    run.run()
    state = db.session(SID)["model_run"]
    assert state["state"] == "completed" and state["failed"] == 1
    assert len(calls) == 3 and calls[-1][1]["missing"]
    assert any(r["body"].get("error") for r in db.reports(SID))


@pytest.mark.parametrize(
    "keep_local,keep_global", [(False, False), (False, True), (True, True), (True, False)]
)
def test_selective_windows_still_get_one_contextual_review(db, keep_local, keep_global):
    calls = []

    def send(record, instruction, raw):
        points = json.loads(raw)
        calls.append((instruction, points))
        if instruction == GLOBAL and keep_global:
            return encode({"summary": "前后态度改变", "moments": [{"id": 2, "observation": "last"}]})
        if instruction != GLOBAL and keep_local and points[0]["from_ms"] == 11000:
            return encode({"summary": "改口", "moments": [{"id": 1, "observation": "last"}]})
        return encode({"summary": "", "moments": []})

    db.update(SID, status="completed", progress_ms=18000, ready_ms=18000)
    worker = SimpleNamespace(_send=send, cancel=lambda: None)
    Run(db, SID, 10, {"model": "test"}, [worker]).run()
    state = db.session(SID)["model_run"]
    assert state["state"] == "completed" and state["done"] == state["total"] == 2
    assert not state["failed"] and not state["skipped"]
    assert [instruction == GLOBAL for instruction, _ in calls] == [False, False, True]
    first, last = calls[-1][1]
    assert first["speech"][0]["text"] == "cross" and "previous" not in first
    assert last["speech"][0]["text"] == "last"
    assert ("previous" in last) == keep_local
    assert all("missing" not in point for point in (first, last))
    rows = db.reports(SID)
    assert [r["kind"] for r in rows] == ["interval"] * int(keep_local) + ["global"]
    assert "cross" not in str(rows) and "clue" not in str(rows)
    if keep_local:
        assert rows[0]["body"]["from_ms"] == 11000
    final = rows[-1]["body"]
    if keep_global:
        assert [m["from_ms"] for m in final["moments"]] == [11000]
    else:
        assert not final["summary"] and final["moments"] == []


def test_compressed_review_distinguishes_quiet_from_missing():
    rows = [
        {"from_ms": 0, "to_ms": 5000, "quiet": True, "clue": "先前答应了"},
        {"from_ms": 5000, "to_ms": 10000, "skipped": True},
        {"from_ms": 10000, "to_ms": 15000, "summary": "突然拒绝"},
    ]
    points, compact = overview_input(rows)
    assert compact and points[0]["clue"] == "先前答应了" and "missing" not in points[0]
    assert points[1]["missing"] and points[2]["previous"] == "突然拒绝"


def test_access_denied_stops_calls_and_does_not_send_overall(db):
    calls = []

    def send(*args):
        calls.append(args)
        raise ServiceError("CLOUD", "denied", 502)

    db.update(SID, status="completed", progress_ms=18000)
    worker = SimpleNamespace(_send=send, cancel=lambda: None)
    run = Run(db, SID, 5, {"model": "test"}, [worker])
    run.run()
    assert len(calls) == 1 and calls[0][1] != GLOBAL
    assert db.session(SID)["model_run"]["state"] == "failed"
    assert not db.reports(SID)


def test_cancellation_no_global_or_post_delete_writes(db):
    started = threading.Event()
    stopped = threading.Event()

    def send(*args):
        started.set()
        assert stopped.wait(5)
        raise ServiceError("CANCELLED", "stopped")

    db.update(SID, ready_ms=11000, progress_ms=11000)
    worker = SimpleNamespace(_send=send, cancel=stopped.set)
    run = Run(db, SID, 10, {"model": "test"}, [worker])
    run.thread.start()
    assert started.wait(3)
    run.cancel()
    run.thread.join(5)
    assert not run.thread.is_alive() and db.session(SID)["model_run"]["state"] == "stopped"
    assert not db.reports(SID)


@pytest.mark.parametrize("consent,interval", [(False, 5), (True, 12), (True, 5.0), (True, None)])
def test_consent_and_discrete_interval(db, consent, interval):
    with pytest.raises(ServiceError) as exc:
        Cloud(SimpleNamespace(store=db, root=db.root)).start_intervals(
            {"id": SID, "consent": consent, "interval": interval}
        )
    assert exc.value.error["code"] == "CONSENT"
    assert not db.session(SID).get("model_run")


def test_long_global_is_bounded_and_has_last_interval():
    parts = [
        {"from_ms": i * 5000, "to_ms": (i + 1) * 5000, "summary": "转折" * 800} for i in range(4320)
    ]
    points, compact = overview_input(parts)
    assert compact and len(encode(points).encode()) <= 150000
    assert points[0]["from_ms"] == 0 and points[-1]["to_ms"] == 21600000
    assert points[-1]["id"] == len(points)
    assert all(b["from_ms"] == a["to_ms"] for a, b in itertools.pairwise(points))


def test_report_retention_and_cascade(tmp_path):
    store = Store(tmp_path)
    init(store, Retention(transcript=False))
    store.save_report(SID, "global", {"summary": "temporary"})
    store.save_report(SID, "behavior", {"face": "f1"})
    assert len(store.reports(SID)) == 2
    store.close()
    store = Store(tmp_path)
    try:
        assert [r["kind"] for r in store.reports(SID)] == ["behavior"]
        store.delete(SID)
        assert not store.db.execute("SELECT * FROM reports").fetchall()
    finally:
        store.close()


def test_behavior_without_text_is_independent_of_words(db):
    db.update(SID, status="completed", progress_ms=18000)
    box = {"xywh": [0, 0, 0.25, 0.3], "det_score": 0.98}
    rows = [Draft("face.box", 6200, box, track=face) for face in ("f1", "f2")]
    rows += [
        Draft("face.pose", 6200 + i * 100, {"yaw_deg": y, "pitch_deg": 0, "roll_deg": 0}, track="f2")
        for i, y in enumerate((3, 4, 25))
    ]
    rows += [
        Draft(
            "audio.expression",
            6300 + j * 200,
            {"label": "neutral", "speaker_id": name, "score": None, "events": []},
            6450 + j * 200,
        )
        for j, name in enumerate(("s1", "s2"))
    ]
    db.append(SID, rows, 0, POLICY)
    args = {"id": SID, "segment": 0, "from_ms": 6000, "to_ms": 11000, "linked": True}
    with pytest.raises(ServiceError) as error:
        analyze(db, args)
    assert error.value.error["code"] == "FACE"
    report = analyze(db, {**args, "face": "f2"})
    assert report["face"] == "f2" and not report["linked"]
    assert report["pose"][0]["at_ms"] == 6400 and report["pose"][0]["degrees"] == 21
    assert report["windows"][1]["pitch_hz"] == 130 and report["windows"][1]["frames"] == 1
    assert "cross" not in str(report)
    with db.db:
        db.db.execute("DELETE FROM events WHERE topic='speech.text'")
    assert analyze(db, {**args, "face": "f2"}) == report


def test_view_state_is_disjoint_and_cannot_change_analysis_progress(db):
    svc = SimpleNamespace(store=db)
    view = {"at_ms": 14000, "ranges": [[1000, 5000], [10000, 14000]], "all": False}
    assert SessionService.playback(svc, SID, view)
    for ranges in [
        [[1, 2]],
        [[1000, 2000], [1900, 2200]],
        [[1500, 20000]],
        [[2000, 1700]],
        [[1150, True]],
    ]:
        with pytest.raises(ServiceError):
            SessionService.playback(svc, SID, {**view, "ranges": ranges})
    assert db.session(SID)["playback"] == view
    assert db.session(SID)["progress_ms"] == 0
