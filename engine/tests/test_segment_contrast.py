"""The opt-in comparison may read only the session's own asset and audio track."""

import json
import subprocess
import threading
from types import SimpleNamespace

import pytest

from emotionscope.analysis import contrast
from emotionscope.commands import Commands
from emotionscope.contracts import Retention, ServiceError
from emotionscope.service import SessionService
from emotionscope.settings import Settings
from emotionscope.storage.store import Store

DATA = {
    "action": "run",
    "id": "s_probe",
    "ticket": "a-valid-ticket",
    "segment": 0,
    "from_ms": 500,
    "to_ms": 4500,
}


def sample():
    return {
        "rule": "acoustic",
        "scope": "segment",
        "route": "dynamic",
        "available": [True] * 3,
        "voice_text_share": 0.72,
        "negative_cue": True,
        "smile": True,
        "visual": "ok",
        "transcript": "not retained",
        "baseline": {"scores": [0.4, 0.1, 0.5]},
        "dynamic": {"scores": [0.554, 0.1, 0.346]},
        "branches": {
            k: {"scores": v}
            for k, v in {
                "V": [0.05, 0.1, 0.85],
                "A": [0.5, 0.2, 0.3],
                "T": [0.7, 0.1, 0.2],
                "AT": [0.75, 0.1, 0.15],
            }.items()
        },
    }


def line(r):
    return b"log\nES_COMPARE " + json.dumps(r).encode("utf8") + b"\n"


def setup(db, path, policy):
    db.put_asset(
        {
            "asset_id": "a_probe",
            "status": "ready",
            "kind": "video",
            "path": str(path),
            "audio_tracks": [{}, {}],
            "fingerprint": "probe",
        }
    )
    db.create(
        {
            "id": "s_probe",
            "asset_id": "a_probe",
            "created_ms": 123,
            "status": "completed",
            "duration_ms": 45000,
            "progress_ms": 45000,
            "segment_id": 0,
            "fingerprint": "probe",
            "kind": "video",
            "modules": ["speech.text"],
            "request": {
                "range": {"from_ms": 500, "to_ms": 41000},
                "source": {"kind": "asset", "audio_track": 1},
                "channels": ["audio", "visual"],
                "retention": policy.model_dump(),
            },
        }
    )


@pytest.fixture
def svc(tmp_path, monkeypatch):
    path = tmp_path / "owned.mp4"
    path.write_bytes(b"local session reference")
    db = Store(tmp_path)
    setup(db, path, Retention(signals=True, transcript=True, media=True))

    def verify(asset):
        assert asset["path"] == str(path)

    monkeypatch.setattr(contrast, "available", lambda: True)
    try:
        yield SimpleNamespace(store=db, verify=verify, example=path)
    finally:
        db.close()


@pytest.mark.parametrize(
    "patch",
    [
        {"from_ms": 0},
        {"to_ms": 41001},
        {"to_ms": 30501},
        {"segment": 1},
        {"segment": False},
        {"from_ms": 3000, "to_ms": 3020},
        {"from_ms": 3000, "to_ms": 3000},
        {"from_ms": 2.0},
        {"to_ms": None},
    ],
)
def test_range(svc, patch):
    with pytest.raises(ServiceError) as exc:
        contrast.Comparison().call(svc, {**DATA, **patch})
    assert exc.value.error["code"] == "RANGE"


def test_session_track_and_cache(svc, monkeypatch):
    c = contrast.Comparison()
    captures = []

    def compute(key, spec):
        captures.append(spec)
        return contrast.parse_output(line(sample()))

    monkeypatch.setattr(c, "run", compute)
    row = c.call(svc, {**DATA, "path": "ignored.mov", "track": 0})
    assert captures[0]["path"] == str(svc.example) and captures[0]["track"] == 1
    assert "transcript" not in str(row) and "probe" not in str(row)
    assert c.call(svc, DATA) == row and len(captures) == 1
    assert c.call(svc, {"action": "last", "id": "s_probe"}) == row
    other = c.call(svc, {**DATA, "from_ms": 1000})
    assert len(captures) == 2 and len(svc.store.reports("s_probe")) == 1
    assert other["from_ms"] == 1000 and other["adjusted"][0] > 0.5 and other["voice_share"] == 0.72
    svc.store.delete("s_probe")
    assert svc.store.db.execute("SELECT count(*) FROM reports").fetchone()[0] == 0


def test_declined_retention_is_respected(tmp_path):
    db = Store(tmp_path)
    try:
        setup(db, tmp_path / "session.mp4", Retention(signals=False, transcript=False))
        db.save_report("s_probe", "contrast", {"voice_share": 0.5})
        assert db.reports("s_probe")
        assert not db.db.execute("SELECT count(*) FROM reports").fetchone()[0]
    finally:
        db.close()
    db = Store(tmp_path)
    try:
        with pytest.raises(ServiceError) as exc:
            db.reports("s_probe")
        assert exc.value.error["code"] == "SESSION_MISSING"
        assert db.db.execute("SELECT count(*) FROM reports").fetchone()[0] == 0
    finally:
        db.close()


@pytest.mark.parametrize(
    "field,value",
    [
        ("voice_text_share", 0.8),
        ("negative_cue", False),
        ("tone_known", False),
        ("tone_known", 1),
        ("available", [True, False]),
        ("rule", "dynamic"),
        ("dynamic", {"scores": [0, 1, 0]}),
        ("baseline", {"scores": [0, float("nan"), 1]}),
        ("baseline", {"scores": [0, False, 1]}),
    ],
)
def test_reject_partial_or_mismatched_output(field, value):
    with pytest.raises(ServiceError):
        contrast.parse_output(line({**sample(), field: value}))


def test_fallback_not_imputed():
    r = sample()
    r.update(
        available=[False, True, True],
        voice_text_share=None,
        baseline=r["branches"]["AT"],
        dynamic=r["branches"]["AT"],
        smile=None,
        visual="multiple",
    )
    out = contrast.parse_output(line(r))
    assert "V" not in out["branches"] and out["smile"] is None and out["voice_share"] is None
    assert out["baseline"] == out["adjusted"]
    with pytest.raises(ServiceError) as exc:
        contrast.parse_output(line({"route": "empty"}))
    assert exc.value.error["code"] == "EMPTY"


def test_busy_cancel_and_shutdown(svc, monkeypatch):
    start, stop = threading.Event(), threading.Event()

    class Child:
        returncode = None

        def __init__(self, cmd, **kwargs):
            assert cmd[1:3] == ["-I", "-B"] and str(svc.example) not in cmd

        def poll(self):
            return self.returncode

        def communicate(self, raw, timeout):
            start.set()
            assert json.loads(raw)["track"] == 1
            assert stop.wait(timeout=4)
            return b"", None

        def kill(self):
            self.returncode = -1
            stop.set()

    local = contrast.Comparison()
    monkeypatch.setattr(subprocess, "Popen", Child)
    errors = []

    def work():
        try:
            local.call(svc, DATA)
        except ServiceError as ex:
            errors.append(ex.error["code"])

    t = threading.Thread(target=work)
    t.start()
    assert start.wait(timeout=3)
    try:
        with pytest.raises(ServiceError) as ex:
            local.call(svc, {**DATA, "ticket": "another-token"})
        assert ex.value.error["code"] == "BUSY"
        local.cancel("s_probe", "wrong-ticket")
        assert not stop.is_set()
        local.call(svc, {**DATA, "action": "cancel"})
    finally:
        local.cancel()
        t.join(timeout=4)
    assert errors == ["CANCELLED"] and not svc.store.reports("s_probe") and local.active is None


def test_cli_cannot_invoke(tmp_path):
    svc = SessionService(tmp_path, Settings(), start_worker=False)
    dispatch = Commands(svc)
    try:
        with pytest.raises(ServiceError):
            dispatch.call("compare_segment", DATA, False)
    finally:
        dispatch.close()
        svc.close()


def test_changing_or_expired_source(svc):
    c = contrast.Comparison()
    a = svc.store.asset("a_probe")
    for patch, code in [
        ({"fingerprint": "new"}, "FILE_CHANGED"),
        ({"audio_tracks": [{}]}, "TRACK_MISSING"),
        ({"path": None}, "EXPIRED"),
    ]:
        svc.store.put_asset({**a, **patch})
        with pytest.raises(ServiceError) as exc:
            c.call(svc, DATA)
        assert exc.value.error["code"] == code
    assert not svc.store.reports("s_probe")


def test_segments_are_isolated(svc, monkeypatch):
    c = contrast.Comparison()
    db = svc.store
    db.update("s_probe", segment_id=1)
    with db.lock, db.db:
        for seg, lo, hi in [(0, 500, 4500), (1, 10000, 15000)]:
            db.db.execute(
                "INSERT INTO transient VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("s_probe", seg + 1, seg, "ev" + str(seg), 1, "audio.vad", "a1", lo, hi, b"{}"),
            )
    monkeypatch.setattr(c, "run", lambda key, spec: contrast.parse_output(line(sample())))
    assert c.call(svc, DATA)["segment"] == 0
    with pytest.raises(ServiceError) as exc:
        c.call(svc, {**DATA, "segment": 1})
    assert exc.value.error["code"] == "RANGE"
    assert c.call(svc, {**DATA, "segment": 1, "from_ms": 10000, "to_ms": 15000})["segment"] == 1
    assert c.call(svc, {"action": "last", "id": "s_probe"})["segment"] == 1


def test_cancel_before_start_and_after_response(svc, monkeypatch):
    c = contrast.Comparison()
    c.call(svc, {**DATA, "action": "cancel"})
    with pytest.raises(ServiceError) as exc:
        c.call(svc, DATA)
    assert exc.value.error["code"] == "CANCELLED"

    def finish(key, spec):
        output = contrast.parse_output(line(sample()))
        c.cancel(*key)
        return output

    monkeypatch.setattr(c, "run", finish)
    with pytest.raises(ServiceError) as exc:
        c.call(svc, {**DATA, "ticket": "next-task"})
    assert exc.value.error["code"] == "CANCELLED"
    assert not svc.store.reports("s_probe")


def test_ephemeral_numeric_result_without_saved_transcript(tmp_path):
    path = tmp_path / "asset.mp4"
    db = Store(tmp_path)
    try:
        setup(db, path, Retention(signals=True, transcript=False))
        info = db.session("s_probe")
        db.save_report(
            "s_probe",
            "contrast",
            {"voice_share": 0.5, "fingerprint": "probe", "version": contrast.VERSION},
        )
        assert contrast.last(db, info)["voice_share"] == 0.5
        assert contrast.last(db, {**info, "fingerprint": "changed"}) is None
    finally:
        db.close()
    db = Store(tmp_path)
    try:
        assert contrast.last(db, db.session("s_probe")) is None
    finally:
        db.close()
