from __future__ import annotations

from types import SimpleNamespace
import pytest
from pydantic import ValidationError

from emotionscope.contracts import SessionRequest
from emotionscope.settings import Settings
from emotionscope.vision.batching import BatchPlan
from emotionscope.sources import file as media


def torch_mock(free=12288):
    return SimpleNamespace(
        cuda=SimpleNamespace(
            mem_get_info=lambda: (free * 2**20, 16384 * 2**20),
            memory_reserved=lambda: 0,
            memory_allocated=lambda: 0,
            empty_cache=lambda: None,
        )
    )


def test_limit_backoff_only_retries_failed_slice():
    policy = BatchPlan(64)
    calls = []

    def work(xs):
        calls.append((xs[0], len(xs)))
        if len(xs) > 16 and xs[0] != 0:
            raise RuntimeError("CUDA out of memory")
        return [v * 2 for v in xs]

    values = list(range(161))
    result = policy.map(values, work, torch_mock(), lambda reason: pytest.fail(reason), count_runs=True)
    assert result == [v * 2 for v in values]
    assert calls[:4] == [(0, 64), (64, 64), (64, 32), (64, 16)]
    assert (
        policy.limit == 16
        and policy.peak == 64
        and policy.reductions == 2
        and policy.reason == "cuda_oom"
    )


@pytest.mark.parametrize("exc", [MemoryError, lambda: RuntimeError("CUDA device lost")])
def test_batch_recovers_cpu_exactly_once(exc):
    policy = BatchPlan(4)
    reasons = []

    def work(xs):
        if not reasons:
            raise exc()
        assert len(xs) == 1
        return xs

    assert policy.map([1, 2, 3, 4, 5], work, torch_mock(), reasons.append) == [1, 2, 3, 4, 5]
    assert policy.limit == 1 and len(reasons) == 1 and not policy.enabled
    with pytest.raises(MemoryError):
        policy.map([1], lambda _: (_ for _ in ()).throw(MemoryError()), torch_mock(), reasons.append)


def test_low_memory_avoids_oom_and_does_not_change_preference():
    plan = BatchPlan(64)
    assert plan.map(list(range(65)), lambda xs: xs, torch_mock(1300), pytest.fail) == list(range(65))
    assert plan.limit == 8 and plan.requested == 64
    assert plan.reason == "cuda_memory_low"
    other = BatchPlan(64)
    assert other.limit == 64


def test_gpu_batch_validation():
    req = dict(
        source={"kind": "asset", "asset_id": "a"},
        mode="batch",
        modules=["face.expression"],
        channels=["visual"],
    )
    assert SessionRequest(**req).vision == "pyfeat" and Settings().vision == "pyfeat"
    for batch in [True, False, 0, 3, 32.0, "8", 128, -2]:
        with pytest.raises(ValidationError):
            SessionRequest(**req, gpu_batch=batch)
        with pytest.raises(ValidationError):
            Settings(gpu_batch=batch)
    for n in [1, 2, 4, 8, 16, 32, 64]:
        assert SessionRequest(**req, gpu_batch=n).gpu_batch == n


def test_decoder_fallback_no_repeated_samples(monkeypatch):
    import numpy as np

    original = [
        media.Sample(k, t, np.zeros(32)) for t in (0, 32000, 64000, 96000) for k in ("visual", "audio")
    ]

    def fake_decode(*args, hw=None):
        for i, item in enumerate(original):
            if hw and i == 5:
                raise RuntimeError("decoder lost")
            yield item

    monkeypatch.setattr(media, "_decode", fake_decode)
    info = {"kind": "video", "video": {"codec": "h264", "width": 1920, "height": 1080}}
    state = {}
    actual = list(media.decode("demo", info, ["visual", "audio"], accelerate=True, decoder=state))
    assert actual == original
    assert state["backend"] == "cpu" and state["reason"] == "nvdec_failed"
    assert media.nvdec_candidate(
        {"kind": "video", "video": {"width": 640, "height": 360, "codec": "h264"}}, ["visual"]
    )
    assert not media.nvdec_candidate(info, ["audio"])


def test_decoder_replay_refuses_different_timeline(monkeypatch):
    import numpy as np

    def fake_decode(*args, hw=None):
        yield media.Sample("visual", 0 if hw else 1000, np.zeros(3))
        if hw:
            raise RuntimeError("lost")

    monkeypatch.setattr(media, "_decode", fake_decode)
    info = {"kind": "video", "video": {"codec": "h264", "width": 1920, "height": 1080}}
    with pytest.raises(media.ServiceError, match="时间戳"):
        list(media.decode("demo", info, ["visual"], accelerate=True, decoder={}))
