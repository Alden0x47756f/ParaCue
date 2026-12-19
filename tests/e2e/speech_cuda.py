"""End-to-end test on repeated public speech, without consulting external audio devices."""

from __future__ import annotations
import json
import time
import tempfile
import wave
from pathlib import Path
from unittest.mock import patch
import numpy as np
from emotionscope.settings import ROOT, runtime_env, Settings

runtime_env()
from emotionscope.local_only import install

install()
from emotionscope.audio.models import preload_runtime

preload_runtime()
from emotionscope.audio.models import Recognizer
from emotionscope.contracts import SessionRequest, Query
from emotionscope.service import SessionService
from emotionscope.sources.file import decode, inspect_file
from models import wait_for
import torch
import onnxruntime as ort


def sample(file):
    p = ROOT / ".dev/sense/test_wavs/zh.wav"
    x = np.concatenate([s.value for s in decode(p, inspect_file(p), ["audio"])])
    pcm = np.concatenate((x, np.zeros(16000, np.float32)))
    with wave.open(str(file), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(
            np.tile(
                np.rint(pcm * 32767).clip(-32768, 32767).astype("<i2"), 12
            ).tobytes()
        )


def main():
    result = dict(
        method="12 repetitions of public Mandarin sample with a one-second gap. Full file including VAD, pitch, event persistence and actual transcript inference. Error cases artificially fail CUDA calls.",
        ort=ort.__version__,
        device=torch.cuda.get_device_name(),
        cases={},
    )
    with tempfile.TemporaryDirectory(dir=ROOT / ".dev") as td:
        file = Path(td) / "普通话样片.wav"
        sample(file)
        svc = SessionService(Path(td) / "data", settings=Settings())
        try:
            asset = svc.import_file(file)
            result["duration_ms"] = asset["duration_ms"]
            base = SessionRequest(
                source={"kind": "asset", "asset_id": asset["asset_id"]},
                channels=["audio"],
                mode="batch",
                modules=[
                    "speech.text",
                    "audio.vad",
                    "audio.prosody",
                    "audio.expression",
                    "system.quality",
                ],
                retention={"transcript": True},
            )
            ref = None
            for name in (
                "cpu",
                "cpu_warm",
                "auto",
                "gpu_warm",
                "reduce",
                "fallback",
                "short_auto",
            ):
                req = base.model_copy(
                    update={"backend": "cpu" if name.startswith("cpu") else "auto"},
                    deep=True,
                )
                if name == "short_auto":
                    req.range.to_ms = 6500
                original = Recognizer.many

                def call(obj, segments):
                    if obj.device == "cuda" and (
                        name == "fallback" or name == "reduce" and len(segments) > 1
                    ):
                        raise RuntimeError("simulated CUDA allocation failure")
                    return original(obj, segments)

                start = time.perf_counter()
                with patch.object(Recognizer, "many", call):
                    sid = svc.create(req)["id"]
                    info = wait_for(svc, sid, {"completed"})
                elapsed = time.perf_counter() - start
                rows = list(svc.store.iterate(sid, Query(topics=["speech.text"])))
                labels = [
                    (r["start_ms"], r["end_ms"], r["data"]["language"]) for r in rows
                ]
                assert all(
                    "时间" in r["data"]["text"] and r["data"]["timestamps_ms"]
                    for r in rows
                )
                if ref is None:
                    ref = labels
                if name != "short_auto":
                    assert ref == labels
                asr = info["backend"]["sensevoice"]
                result["cases"][name] = {
                    "backend": asr,
                    "wall_ms": round(elapsed * 1000, 2),
                    "speech_ms": info["costs_ms"]["speech_ms"],
                    "lines": len(rows),
                }
                print(
                    name, asr, len(rows), result["cases"][name]["wall_ms"], flush=True
                )
                assert len(rows) == (1 if name == "short_auto" else 12)
                assert asr["backend"] == (
                    "cuda" if name in ("auto", "gpu_warm", "reduce") else "cpu"
                )
                if name in ("gpu_warm", "auto"):
                    assert asr["batch_peak"] >= 2
                if name == "reduce":
                    assert asr["batch_limit"] == 1
                if name == "fallback":
                    assert asr["reason"] == "cuda_failed"
                (ROOT / "benchmarks/speech-accelerated.json").write_text(
                    json.dumps(result, indent=2) + "\n", encoding="utf8"
                )
        finally:
            svc.close()


if __name__ == "__main__":
    main()
