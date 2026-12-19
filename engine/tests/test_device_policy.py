"""Execution policy honors overrides and never silently reuses cross-policy models."""

import pytest
from pydantic import ValidationError

from emotionscope.audio import models
from emotionscope.contracts import Devices, SessionRequest, wants_gpu
from emotionscope.settings import Settings
from emotionscope.vision.models import Pool


def request(**config):
    return SessionRequest(
        source={"kind": "asset", "asset_id": "demo"},
        channels=["visual", "audio"],
        mode="batch",
        modules=["face.box", "speech.text"],
        **config,
    )


def test_default_and_mixed_cpu_gpu_precedence():
    modules = [*Devices.model_fields, "sensevoice"]
    assert all(wants_gpu(Settings(gpu_batch=1), k) for k in modules)
    on = {k: "cuda" for k in Devices.model_fields}
    off = {k: "cpu" for k in Devices.model_fields}
    assert all(wants_gpu(request(devices=off, speech_backend="cpu"), k) for k in modules)
    assert not any(
        wants_gpu(request(backend="cpu", devices=on, speech_backend="cuda"), k) for k in modules
    )
    config = request(
        backend="mixed", devices={**off, "pyfeat": "cuda", "pyannote": "cuda"}, speech_backend="cuda"
    )
    assert {k for k in modules if wants_gpu(config, k)} == {"pyfeat", "pyannote", "sensevoice"}
    with pytest.raises(ValidationError):
        request(backend="mixed", devices={"campplus": "tpu"})


def test_cache_released_when_only_one_device_changes():
    pool = Pool(None)
    cfg = request(backend="mixed")
    pool.prepare(cfg)
    pool.speech = object()
    pool.prepare(cfg)
    assert pool.speech is not None
    pool.prepare(request(backend="mixed", speech_backend="cpu"))
    assert pool.speech is None
    pool.speech = object()
    pool.prepare(request(backend="mixed", speech_backend="cpu", devices={"silero": "cuda"}))
    assert pool.speech is None


def test_legacy_explicit_speech_cpu_is_preserved(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text('{"backend":"auto","gpu_batch":1,"speech_backend":"cpu"}')
    monkeypatch.setattr("emotionscope.settings.CONFIG", path)
    settings = Settings.read()
    assert settings.backend == "mixed" and not wants_gpu(settings, "sensevoice")
    settings.backend = "auto"
    settings.save()
    assert wants_gpu(Settings.read(), "sensevoice")


@pytest.mark.parametrize(
    "choice", [{"selected_point": [0.3, 0.3]}, {"attribution": "confirmed_single"}]
)
def test_multi_forbids_single_face_assumptions(choice):
    with pytest.raises(ValidationError):
        request(subject="multi", **choice)


def test_ort_fallback_replays_once_and_keeps_actual_status(monkeypatch):
    calls = []

    class Session:
        def __init__(self, backend):
            self.backend = backend

        def run(self, outputs, inputs):
            calls.append(self.backend)
            if self.backend == "cuda":
                raise RuntimeError("provider failure")
            return [inputs]

    monkeypatch.setattr(models, "cuda_reason", lambda: None)
    monkeypatch.setattr(models, "_session", lambda reg, name, backend: Session(backend))
    model = models.OnnxModel(None, "model", "v", True)
    status = model.info
    assert status["backend"] == "cuda"
    assert model.run(None, 42) == [42]
    assert status["backend"] == "cpu" and status["reason"] == "cuda_failed"
    assert model.run(None, 43) == [43]
    assert calls == ["cuda", "cpu", "cpu"]
