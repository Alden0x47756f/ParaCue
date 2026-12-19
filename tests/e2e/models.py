"""Real models, no personal data. Run with tools/dev-env.ps1 and the engine's Python."""

from __future__ import annotations
import json
from collections import Counter
from pathlib import Path
import tempfile
import time
import numpy as np

from emotionscope.settings import ROOT, runtime_env

runtime_env()
from emotionscope.audio.models import preload_runtime

preload_runtime()
from emotionscope.contracts import (
    SessionRequest,
    Query,
    Payloads,
    Control,
    MarkerRequest,
)
from emotionscope.service import SessionService
from emotionscope.core.jobs import TERMINAL


def wait_for(svc, sid, target, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = svc.store.session(sid)
        if current["status"] in target:
            return current
        assert current["status"] not in TERMINAL, current["error"]
        time.sleep(0.025)
    raise AssertionError((sid, current["status"], "timeout"))


def run(svc, path, backend, mode="hybrid", controls=False):
    asset = svc.import_file(path)
    modules = [
        k
        for k in Payloads
        if (not k.startswith("face.") or "visual" in asset["channels"])
        and (not k.startswith(("audio.", "speech.")) or "audio" in asset["channels"])
        and (
            mode != "mediapipe"
            or k not in {"face.au", "face.expression", "state.expression"}
        )
    ]
    req = SessionRequest(
        source={"kind": "asset", "asset_id": asset["asset_id"]},
        channels=asset["channels"],
        modules=modules,
        mode="batch",
        backend=backend,
        vision=mode,
    )
    task = svc.create(req, key=asset["asset_id"])
    assert svc.create(req, key=asset["asset_id"])["id"] == task["id"]
    sid = task["id"]
    if controls:
        wait_for(svc, sid, {"running"})
        svc.control(sid, Control(action="pause"))
        time.sleep(0.18)
        assert svc.store.session(sid)["status"] == "paused"
        svc.control(sid, Control(action="resume"))
    info = wait_for(svc, sid, {"completed"})
    events = list(svc.store.iterate(sid, Query(limit=100)))
    assert len(set(r["event_id"] for r in events)) == len(events)
    counts = Counter(r["topic"] for r in events if r["status"] == "ok")
    if controls:
        marker = svc.marker(sid, MarkerRequest(at_ms=900, label="Review"))
        assert marker["seq"] == info["watermark_seq"] + 1
    out = {
        k: info.get(k)
        for k in (
            "speed",
            "backend",
            "coverage",
            "cold_ms",
            "costs_ms",
            "p95_step_ms",
            "p95_asr_ms",
            "dropped",
            "vision_counts",
        )
    }
    out["counts"] = dict(counts)
    print(path.name, backend, mode, out, flush=True)
    if "访谈" in path.name:
        if mode != "mediapipe":
            assert all(
                counts[k]
                for k in (
                    "face.expression",
                    "face.au",
                    "face.action",
                    "face.shape",
                    "audio.vad",
                    "audio.prosody",
                    "audio.expression",
                    "speech.text",
                    "state.expression",
                )
            )
        assert any(
            "时间" in r["data"]["text"] for r in events if r["topic"] == "speech.text"
        )
        assert not any(
            r["topic"] == "state.expression"
            and r["data"].get("attribution") == "confirmed_single"
            for r in events
        )
        assert all(
            r["data"]["score"] is None
            for r in events
            if r["topic"] == "audio.expression"
        )
    if path.name == "quiet.wav":
        assert (
            counts["speech.text"] == counts["audio.expression"] == 0
            and counts["audio.vad"] > 0
        )
    if path.name == "astronaut.png":
        assert counts["face.expression"] == 1 and not counts["face.action"]
    if path.name == "multi_face.jpg":
        assert counts["face.expression"] == 0 and any(
            e["status"] == "ambiguous" for e in events
        )
    if path.name == "face_noface.mov":
        assert any(e.get("reason") == "face_lost" for e in events)
    return out, events


def main():
    sample = ROOT / ".dev/samples/中文 访谈样片.mp4"
    feat = ROOT / ".dev/feat/feat/tests/data"
    report = {}
    with tempfile.TemporaryDirectory(dir=ROOT / ".dev") as tmp:
        svc = SessionService(Path(tmp))
        try:
            report["auto"], gpu = run(svc, sample, "auto", controls=True)
            report["cpu"], cpu = run(svc, sample, "cpu")
            assert report["auto"]["backend"]["pyfeat"]["backend"] == "cuda"
            assert report["cpu"]["backend"]["pyfeat"]["backend"] == "cpu"

            def scores(rows):
                return np.array(
                    [
                        [r["start_ms"], *r["data"]["scores"].values()]
                        for r in rows
                        if r["topic"] == "face.expression" and r["status"] == "ok"
                    ]
                )

            diff = np.abs(scores(cpu) - scores(gpu))
            report["same_pts"] = bool(np.max(diff[:, 0]) == 0)
            report["max_score_diff"] = float(diff[:, 1:].max())
            assert report["same_pts"] and report["max_score_diff"] < 0.005
            for mode in ("mediapipe", "pyfeat"):
                report[mode], _ = run(svc, sample, "auto", mode)
            for p in [
                ROOT / ".dev/astronaut.png",
                ROOT / ".dev/samples/quiet.wav",
                ROOT / ".dev/samples/silent.mp4",
                feat / "multi_face.jpg",
                feat / "face_noface.mov",
            ]:
                run(svc, p, "auto")
        finally:
            svc.close()
    (ROOT / "benchmarks/dual-backend.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf8"
    )
    print("passed")


if __name__ == "__main__":
    main()
