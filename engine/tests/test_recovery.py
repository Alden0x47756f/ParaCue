import time
import threading
import wave
from types import SimpleNamespace

import pytest
import numpy as np
from emotionscope.audio.pipeline import Audio
from emotionscope.contracts import Control, Query, SessionRequest, ServiceError
from emotionscope.core.jobs import Job, Runner
from emotionscope.service import SessionService


def sound(root, seconds=49):
    p = root / "测试 音轨.wav"
    with wave.open(str(p), "wb") as w:
        w.setframerate(16000)
        w.setsampwidth(2)
        w.setnchannels(1)
        w.writeframes(np.zeros(seconds * 16000, dtype="<i2").tobytes())
    return p


def make(svc, p):
    a = svc.import_file(p)
    req = SessionRequest(
        mode="batch",
        channels=["audio"],
        modules=["audio.vad", "audio.prosody"],
        source={"kind": "asset", "asset_id": a["asset_id"]},
    )
    return svc.create(req)


def wait_end(svc, sid):
    with svc.lock:
        assert svc.lock.wait_for(lambda: sid not in svc.jobs, 25)
    record = svc.store.session(sid)
    assert record["status"] == "completed", record
    return record


def test_rebuild_temporal_state_preserves_committed_progress():
    req = SessionRequest(
        mode="batch",
        follow_player=True,
        channels=["audio"],
        modules=["audio.prosody"],
        source={"kind": "asset", "asset_id": "test"},
    )
    store = SimpleNamespace(session=lambda _: {"progress_ms": 146581})
    job = Job("test", req, start=140000, checkpoint=140000)
    runner = Runner(SimpleNamespace(store=store, pool=None), job)
    assert runner.metrics(time.monotonic())["progress_ms"] == 146581
    assert runner.progress == job.checkpoint == 140000
    runner.progress = 150000
    assert runner.metrics(time.monotonic())["progress_ms"] == 150000


def test_resume_closed_and_queued_without_duplicate_samples(tmp_path, monkeypatch):
    p = sound(tmp_path)
    store = tmp_path / "local"
    svc = SessionService(store)
    orig = Audio.step
    reached = threading.Event()

    def slow(self, sample):
        if sample.ms > 41000:
            reached.set()
            time.sleep(0.025)
        return orig(self, sample)

    monkeypatch.setattr(Audio, "step", slow)
    a, b = make(svc, p), make(svc, p)
    try:
        assert reached.wait(20)
        svc.control(a["id"], Control(action="pause"))
        svc.control(b["id"], Control(action="pause"))
    finally:
        svc.close()
    monkeypatch.setattr(Audio, "step", orig)
    restored = SessionService(store)
    try:
        resumed = restored.store.session(a["id"])
        assert resumed["interrupted"] and resumed["status"] == "paused"
        assert 40500 < resumed["checkpoint_ms"] < 45000
        assert restored.store.session(b["id"])["status"] == "paused"
        assert restored.store.asset(a["asset_id"])["path"] == str(p)
        restored.control(a["id"], Control(action="resume"))
        restored.control(b["id"], Control(action="resume"))
        wait_end(restored, a["id"])
        wait_end(restored, b["id"])

        def grid(s):
            return [
                (e["start_ms"], e["end_ms"])
                for e in restored.store.iterate(s["id"], Query(topics=["audio.vad"], limit=128))
            ]

        first = grid(a)
        assert first == grid(b)
        assert first[0][0] == 0 and first[-1][1] == 49000 and len(first) == len(set(first))
        restored.delete(a["id"])
        assert p.exists()
    finally:
        restored.close()


def test_interrupted_changed_file_cannot_resume(tmp_path):
    svc = SessionService(tmp_path, start_worker=False)
    src = sound(tmp_path, 1)
    item = make(svc, src)
    svc.close()
    src.write_bytes(b"changed")
    svc = SessionService(tmp_path, start_worker=False)
    try:
        with pytest.raises(ServiceError) as e:
            svc.control(item["id"], Control(action="resume"))
        assert e.value.error["code"] == "FILE_CHANGED"
        assert svc.control(item["id"], Control(action="cancel"))["status"] == "cancelled"
    finally:
        svc.close()
