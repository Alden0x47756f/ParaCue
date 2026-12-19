"""Replay the unedited discussion opening in one engine. No downloads or transcript output.

Run each engine in a fresh process using the same Python, model directory and local WAV.
The listening checkpoints below are specific to BV1ovCDzYEab. They are not a DER reference.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
# Deliberately sample both easy turns and difficult returns after interruptions.
CHECKS = {
    "main": [
        4100,
        18800,
        20700,
        25800,
        28800,
        33400,
        35000,
        40400,
        47000,
        50100,
        51900,
        54100,
        59900,
        60500,
        63500,
        70100,
        73700,
        76400,
        82300,
        87000,
    ],
    "higher_voice": [7300, 10900, 12800, 15700, 42500],
    "other_replies": [8600, 11600, 14800, 38800, 56100, 80000],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path, help="First 90 seconds, 16 kHz mono PCM16")
    parser.add_argument("--engine", type=Path, default=ROOT / "engine")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--cuda", action="store_true", help="Also check the long-file CUDA ASR path"
    )
    args = parser.parse_args()
    with wave.open(str(args.wav), "rb") as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (16000, 1, 2):
            parser.error("Expected 16 kHz mono PCM16")
        raw = f.readframes(90 * 16000)
        if len(raw) != 90 * 32000:
            parser.error("The input must contain at least 90 s")
    pcm = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    os.environ["EMOTIONSCOPE_ROOT"] = str(ROOT)
    sys.path.insert(0, str(args.engine.resolve() / "src"))
    from emotionscope import __version__
    from emotionscope.audio.pipeline import Audio
    from emotionscope.contracts import SessionRequest
    from emotionscope.settings import ModelRegistry, runtime_env
    from emotionscope.sources.file import Sample

    runtime_env()
    pool = SimpleNamespace(registry=ModelRegistry(), vad=None, speech=None)
    report = {
        "version": __version__,
        "pcm_sha256": hashlib.sha256(raw).hexdigest(),
        "checkpoints_ms": CHECKS,
    }
    cases = [("live", "cpu"), ("batch", "cpu")]
    if args.cuda:
        cases.append(("batch", "cuda"))
    for mode, device in cases:
        req = SessionRequest(
            mode=mode,
            follow_player=mode == "live",
            source={"kind": "asset", "asset_id": "discussion"},
            channels=["audio"],
            modules=["audio.expression", "speech.text"],
            speech_backend=device,
        )
        engine = Audio(pool, req, duration_ms=90_000)
        events = []
        for i in range(0, len(pcm), 1600):
            events.extend(
                engine.step(Sample("audio", i * 1000 // 16, pcm[i : i + 1600]))
            )
        events.extend(engine.finish())
        assert engine.speakers and engine.asr and engine.asr.device == device
        if hasattr(engine.speakers, "segment"):
            assert engine.speakers.segment is not None
        turns = [
            (r.start, r.end, r.data.get("speaker_id"))
            for r in events
            if r.topic == "speech.text"
        ]
        assert turns

        def label(at, turns=turns):
            return next((sid for t, u, sid in turns if t <= at < u), None)

        labels = {
            k: [label(t) for t in checkpoints] for k, checkpoints in CHECKS.items()
        }
        ref = labels["main"][0]
        assert ref
        same = labels["main"].count(ref)
        unknown = labels["main"].count(None)
        result = {
            "speaker_ms": round(engine.cost["speaker_ms"], 1),
            "unique_labels": len({s for _, _, s in turns if s}),
            "same_main": same,
            "other_main": len(labels["main"]) - same - unknown,
            "unassigned_main": unknown,
            "main_leak": sum(
                values.count(ref) for k, values in labels.items() if k != "main"
            ),
            "labels": labels,
            "turns_ms": turns,
        }
        print(
            __version__,
            mode,
            device,
            same,
            unknown,
            result["main_leak"],
            result["speaker_ms"],
            flush=True,
        )
        report[mode + "_" + device] = result
        del engine
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    main()
