"""Self-generated input only. Never opens a real microphone, camera or display."""

import mmap
import time
from pathlib import Path
import numpy as np
import pytest
from emotionscope.commands import Commands
from emotionscope.contracts import Control, ServiceError, SessionRequest
from emotionscope.core.jobs import Job
from emotionscope.service import SessionService
from emotionscope.sources.live import Stream, command
from emotionscope.sources.file import decode


def request(mode="batch", visual=True, audio=True):
    mic = {"kind": "mic", "device_id": "fixture"}
    roi = {
        "kind": "roi",
        "display_id": "fixture",
        "rect_px": {"x": 0, "y": 0, "w": 121, "h": 109},
        "audio": mic if audio else None,
    }
    return SessionRequest(
        source=roi if visual else mic,
        mode=mode,
        vision="mediapipe",
        channels=(["visual"] if visual else []) + (["audio"] if audio else []),
        modules=(["face.box"] if visual else []) + (["audio.prosody"] if audio else []),
        retention={"allow_spool": mode == "batch", "media": mode == "batch"},
    )


def send(live, job, i, track, memory, epoch=None):
    slot = i % 2
    meta = {
        "track": track,
        "seq": i,
        "epoch": live.epoch if epoch is None else epoch,
        "slot": slot,
        "qpc_us": 1_000_000 + i * 40_000,
    }
    if track == "visual":
        pic = np.empty((109, 121, 4), np.uint8)
        pic[:] = [12, 45, round(i * 10) % 255, 255]
        memory.seek(slot * live.stride)
        memory.write(pic.tobytes())
        meta.update(w=121, h=109, format="bgra8")
    else:
        x = np.arange(1920) + i * 1920
        memory.seek(live.stride * 2 + slot * 65536)
        memory.write(np.repeat(0.15 * np.sin(2 * np.pi * 330 * x / 48000), 2).astype("<f4").tobytes())
        meta.update(n=1920, format="f32le_48k_stereo")
    return live.receive(job, meta)


def test_shared_slots_latest_frame_epoch(tmp_path):
    req = request("live")
    svc = SessionService(tmp_path, start_worker=False)
    live = Stream(svc, req)
    job = Job("unit", req, live=live)
    with mmap.mmap(-1, len(live.memory), tagname=live.name) as memory:
        assert not send(live, job, 0, "visual", memory)["ready"]
        live.ready = True
        for i in range(10):
            send(live, job, i, "visual", memory)
        assert len(live.queues["visual"]) == 3 and live.dropped == 7
        assert live.queues["visual"][0].value[3, 3].tolist() == [70, 45, 12]
        assert len(live.frame()) == 8 + 121 * 109 * 4
        assert live.shown.ms == 320
        assert live.shown.value[3, 3].tolist() == [80, 45, 12]
        job.paused = True
        assert not send(live, job, 10, "visual", memory)["ready"]
        live.drain()
        assert live.shown is None
        job.paused = False
        send(live, job, 11, "visual", memory, 0)
        assert not live.queues["visual"]
        send(live, job, 12, "visual", memory)
        assert live.queues["visual"][0].ms >= 360
        with pytest.raises(ServiceError):
            send(live, job, 12, "visual", memory)
    live.close()
    assert live.frame() == b"" and live.memory.closed
    svc.close()


@pytest.mark.parametrize("video,audio", [(True, True), (True, False), (False, True)])
@pytest.mark.parametrize("mode", ["batch", "live"])
def test_record_and_analyze(tmp_path, video, audio, mode):
    svc = SessionService(tmp_path)
    d = Commands(svc)
    config = request(mode, video, audio).model_dump()
    config["retention"].update(allow_spool=True, media=True)
    args = {"request": config}
    if mode == "batch":
        with pytest.raises(ServiceError, match="实时分析"):
            d.call("start_capture", args, True)
        # Keep exercising the original recording engine for historical jobs.
        info = command(d, "start_capture", args)
    else:
        info = d.call("start_capture", args, True)
    sid = info["session"]["id"]
    job = svc.jobs[sid]
    live = job.live
    deadline = time.monotonic() + 25
    try:
        while not live.ready and time.monotonic() < deadline:
            time.sleep(0.02)
        assert live.ready, svc.store.session(sid)["error"]
        with mmap.mmap(-1, len(live.memory), tagname=live.name) as memory:
            for i in range(25):
                if audio:
                    send(live, job, i, "audio", memory)
                if video:
                    send(live, job, i, "visual", memory)
                time.sleep(0.04 if mode == "live" else 0.004)
            # Finish before a flush, without waiting for encoder queue drainage.
        svc.control(sid, Control(action="finish"))
        with svc.lock:
            assert svc.lock.wait_for(lambda: sid not in svc.jobs, 25)
        item = svc.store.session(sid)
        assert item["status"] == "completed", item["error"]
        a = svc.store.asset(item["asset_id"])
        assert a["channels"] == job.req.channels
        assert 920 <= a["duration_ms"] <= 1150
        samples = list(decode(a["path"], a, a["channels"], "native", 0))
        if video:
            frames = len([s for s in samples if s.kind == "visual"])
            assert frames == 25 if mode == "batch" else 0 < frames <= 25
        if audio:
            pcm = np.concatenate([s.value for s in samples if s.kind == "audio"])
            assert 0.06 < np.std(pcm) < 0.2
        assert live.closed
        if mode == "live":
            assert item["watermark_seq"] > 0 and item["progress_ms"] > 0
            svc.close()
            svc = SessionService(tmp_path, start_worker=False)
            assert Path(svc.store.asset(item["asset_id"])["path"]).is_file()
        svc.delete(sid)
        assert not Path(a["path"]).exists()
    finally:
        svc.close()


def test_finish_drains_accepted_audio_and_video(tmp_path):
    req = request("batch")
    svc = SessionService(tmp_path, start_worker=False)
    stream = Stream(svc, req)
    job = Job("unit", req, live=stream)
    try:
        stream.ready = True
        with mmap.mmap(-1, len(stream.memory), tagname=stream.name) as memory:
            for i in range(10):
                send(stream, job, i, "visual", memory)
                send(stream, job, i, "audio", memory)
            job.stop = "finish"
            assert not send(stream, job, 10, "visual", memory)["active"]
            rows = list(stream.samples(job))
        assert len([r for r in rows if r.kind == "visual"]) == 10
        assert sum(len(r.value) for r in rows if r.kind == "audio") == 6400
        assert not any(stream.queues.values())
    finally:
        stream.close()
        svc.close()


def test_overload_downgrades_in_stages_and_does_not_record():
    from types import SimpleNamespace
    from emotionscope.core.jobs import Runner

    req = request("live")
    runner = Runner(SimpleNamespace(store=None, pool=None), Job("unit", req))
    runner.v = SimpleNamespace()
    for t in range(0, 17500, 100):
        runner.adapt(t, 300, 0)
    assert runner.throttled == 3
    assert [d.reason for d in runner.pending] == ["lower_rate", "lower_resolution", "use_batch"]
    assert not req.retention.allow_spool
    assert not req.retention.media
