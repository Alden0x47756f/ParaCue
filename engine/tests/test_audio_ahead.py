"""Synthetic file playback. No microphone, real media, GPUs or downloaded weights."""

import threading
import time
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from emotionscope.audio import pipeline
from emotionscope.audio.models import voiced_features
from emotionscope.contracts import Control, Prosody, Query, SessionRequest
from emotionscope.core import jobs
from emotionscope.core.events import Draft
from emotionscope.service import SessionService
from emotionscope.settings import Settings
from emotionscope.sources.file import Sample, decode
from emotionscope.views import overview
from emotionscope.vision import pipeline as vision


def test_voiced_spectrum_reuses_pitch_fft_and_does_not_depend_on_gain(monkeypatch):
    fft = np.fft.rfft
    calls = []

    def count(*args):
        calls.append(1)
        return fft(*args)

    monkeypatch.setattr(np.fft, "rfft", count)
    t = np.arange(1024) / 16000
    tone = np.sin(2 * np.pi * 250 * t) + 0.5 * np.sin(2 * np.pi * 3000 * t)
    for gain in (0.1, 0.5):
        hz, db = voiced_features((tone * gain).astype(np.float32))
        assert hz == pytest.approx(250, abs=1)
        assert db == pytest.approx(-6.02, abs=0.1)
    assert voiced_features(np.zeros(1024)) == (None, None)
    assert len(calls) == 2


def test_prosody_from_previous_versions_has_no_spectral_reading():
    previous = Prosody.model_validate({"f0_hz": 140, "rms_dbfs": -20, "pause_ms": 0})
    assert previous.spectral_ratio_db is None


class Recognizer:
    device = "cpu"

    def __init__(self, registry):
        self.owner = threading.current_thread()

    def many(self, clips):
        assert self.owner is not threading.current_thread()
        return [
            {
                "text": "第一句" if clip.max() < 0.4 else "第二句",
                "tokens": ["第", "一句"],
                "timestamps": [0.05, 0.12],
                "language": "zh",
                "events": [],
                "label": "neutral" if clip.max() < 0.4 else "happy",
                "raw_label": "NEUTRAL" if clip.max() < 0.4 else "HAPPY",
            }
            for clip in clips
        ]


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Recognizer", Recognizer)
    monkeypatch.setattr(pipeline, "load_vad", lambda registry, gpu=False: object())
    monkeypatch.setattr(pipeline, "VAD", lambda session: lambda frame: float(frame.max() > 0.1))
    path = tmp_path / "clock.wav"
    tone = np.sin(2 * np.pi * np.arange(16_000 * 24) * 160 / 16_000)
    pcm = np.zeros_like(tone)
    # 384 ms hesitation, then a clear gap. Final continuous speech stresses
    # chunk splitting, the prefetch limit, cancellation and seek isolation.
    pcm[512 * 6 : 512 * 23] = 0.25
    pcm[512 * 35 : 512 * 64] = 0.25
    pcm[512 * 90 :] = 0.6
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes((tone * pcm * 32767).astype("<i2").tobytes())
    svc = SessionService(tmp_path / "data", settings=Settings())
    try:
        asset = svc.import_file(path)
        req = SessionRequest(
            mode="live",
            backend="cpu",
            follow_player=True,
            source={"kind": "asset", "asset_id": asset["asset_id"]},
            channels=["audio"],
            modules=["audio.vad", "audio.prosody", "speech.text", "audio.expression"],
        )
        yield svc, req
    finally:
        svc.close()


def wait(svc, sid, ready):
    end = time.monotonic() + 10
    while True:
        item = svc.store.session(sid)
        assert item["status"] != "failed" and time.monotonic() < end, item
        if ready(item):
            return item
        time.sleep(0.01)


def test_first_sentence_ready_before_onset_and_short_pause_retained(source):
    svc, req = source
    sid = svc.create(req)["id"]
    info = wait(svc, sid, lambda i: i["status"] == "running")
    assert info["progress_ms"] == 0
    view = overview(svc.store, sid)
    (caption,) = view["transcript"]
    assert caption["data"]["text"] == "第一句"
    assert caption["data"]["timestamps_ms"] == [192, 192]
    assert (caption["start_ms"], caption["end_ms"]) == (192, 2048)
    assert view["events"][0]["data"]["label"] == "neutral"
    assert 300 <= view["series"]["energy"][-1][0] < 480
    assert not svc.store.snapshot(sid, 0, ["speech.text"])["data"]
    rows = {r["topic"]: r["data"] for r in svc.store.snapshot(sid, 260)["data"]}
    assert rows["audio.vad"]["speech"] and rows["audio.prosody"]["f0_hz"] == pytest.approx(160, abs=1)
    assert rows["audio.prosody"]["spectral_ratio_db"] < -20
    assert rows["speech.text"]["text"] == "第一句"
    assert rows["audio.expression"]["label"] == "neutral"

    svc.control(sid, Control(action="clock", at_ms=23_850))
    wait(svc, sid, lambda i: i["progress_ms"] == 23_850)
    assert svc.store.session(sid)["status"] == "running"
    svc.control(sid, Control(action="clock", at_ms=24_000))
    wait(svc, sid, lambda i: i["status"] == "completed")
    view = overview(svc.store, sid)
    assert view["transcript"][-1]["end_ms"] == 24_000
    assert all(r["end_ms"] - r["start_ms"] <= 6400 for r in view["transcript"])
    # Every waveform interval is published exactly once, even after a large clock jump.
    assert [t for t, _ in view["series"]["pitch"]] == list(range(0, 24_000, 32))


def test_pause_seek_resume_and_cancel_while_full(source):
    svc, req = source
    sid = svc.create(req)["id"]
    wait(svc, sid, lambda i: i["status"] == "running")
    svc.control(sid, Control(action="pause"))
    svc.control(sid, Control(action="seek", at_ms=4096))
    state = wait(svc, sid, lambda i: i["segment_id"] == 1)
    assert state["status"] == "paused" and state["progress_ms"] == 4096
    assert state["played_segments"] == {"0": [0, 0], "1": [4096, 4096]}
    svc.control(sid, Control(action="clock", at_ms=12900), expected_segment=0)
    assert svc.jobs[sid].clock == 4096
    view = overview(svc.store, sid, segment=1)
    assert view["transcript"][0]["data"]["text"] == "第二句"
    assert view["events"][0]["data"]["label"] == "happy"
    assert view["series"]["pitch"][0][0] == 4096
    assert not svc.store.snapshot(sid, 200, segment_id=1)["data"]
    svc.control(sid, Control(action="resume"))
    wait(svc, sid, lambda i: i["status"] == "running")
    update = svc.control(sid, Control(action="seek", at_ms=0))
    assert update["status"] == "preparing"
    svc.control(sid, Control(action="clock", at_ms=1000))
    state = wait(svc, sid, lambda i: i["segment_id"] == 2 and i["progress_ms"] == 1000)
    assert state["played_segments"]["1"] == [4096, 4096]
    assert state["ready_ms"] <= state["played_segments"]["2"][1] <= 1000
    captions = svc.store.events(sid, Query(segment_id=2, topics=["speech.text"]))["data"]
    assert [r["data"]["text"] for r in captions] == ["第一句"]
    svc.control(sid, Control(action="cancel"))
    wait(svc, sid, lambda i: i["status"] == "cancelled")
    assert not any(t.name == "media-decode" for t in threading.enumerate())


def test_finish_does_not_commit_unplayed_tail(source):
    svc, req = source
    sid = svc.create(req)["id"]
    wait(svc, sid, lambda i: i["status"] == "running")
    svc.control(sid, Control(action="finish"))
    info = wait(svc, sid, lambda i: i["status"] == "completed")
    assert info["progress_ms"] == 0
    assert info["played_segments"] == {"0": [0, 0]}
    assert not svc.store.events(sid, Query(from_ms=3000))["data"]


@pytest.mark.parametrize("grouped", [False, True])
def test_mixed_playback_gates_both_tracks_without_advancing_the_playhead(source, monkeypatch, grouped):
    svc, req = source
    asset = svc.store.asset(req.source.asset_id)
    asset.update(kind="video", channels=["visual", "audio"], video={"width": 16, "height": 16})
    svc.store.put_asset(asset)
    req = req.model_copy(
        update={"channels": asset["channels"], "modules": [*req.modules, "face.expression"]}
    )

    def streams(path, info, channels, *args, **kwargs):
        if channels == ["audio"]:
            yield from decode(path, info, channels, *args, **kwargs)
        else:
            assert channels == ["visual"]
            for stamp in range(0, 24_000, 40):
                yield Sample("visual", stamp * 1000, np.zeros((16, 16, 3), dtype=np.uint8))

    batches = []

    class Visual:
        def __init__(self, *args):
            self.runtime, self.counts, self.cost = {}, {"frames": 0}, {}
            if grouped:
                self.plan = SimpleNamespace(enabled=True, limit=64)

        def warmup(self, *args):
            pass

        def step(self, sample):
            self.counts["frames"] += 1
            data = {"top": "neutral", "scores": {"neutral": 1.0}}
            return [Draft("face.expression", sample.ms, data, track="f1")]

        def analyze(self, samples):
            batches.append([s.ms for s in samples])
            return [self.step(s) for s in samples]

    monkeypatch.setattr(jobs, "decode", streams)
    monkeypatch.setattr(vision, "Visual", Visual)
    sid = svc.create(req)["id"]
    info = wait(svc, sid, lambda i: i["status"] == "running")
    assert info["progress_ms"] == 0
    rows = svc.store.events(sid, Query(topics=["face.expression"]))["data"]
    assert [r["start_ms"] for r in rows] == [0, 40, 80, 120]
    svc.control(sid, Control(action="clock", at_ms=80))
    wait(svc, sid, lambda i: i["vision_counts"]["frames"] >= 6)
    state = svc.store.snapshot(sid)
    assert state["meta"]["at_ms"] == 80
    assert not any(r["topic"] == "speech.text" for r in state["data"])
    assert next(r["start_ms"] for r in state["data"] if r["topic"] == "face.expression") == 80
    assert overview(svc.store, sid)["transcript"][0]["start_ms"] == 192
    if grouped:
        assert batches == [[0, 40, 80, 120]]
        svc.control(sid, Control(action="clock", at_ms=24000))
        final = wait(svc, sid, lambda i: i["status"] == "completed")
        assert final["vision_counts"]["frames"] == 600 and final["dropped"] == 0
        assert final["played_segments"] == {"0": [0, 24000]}
        assert all(b[-1] - b[0] <= 120 and len(b) <= 8 for b in batches)
        return
    svc.control(sid, Control(action="cancel"))
    wait(svc, sid, lambda i: i["status"] == "cancelled")
