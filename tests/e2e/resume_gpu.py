"""Interrupt only our disposable child while writing a 64-frame job.

Reopen the SQLite index and compare retained time, IDs, actions, labels and
captions against an uninterrupted run. Inputs are public fixtures.
"""

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from emotionscope.settings import ROOT, runtime_env, Settings

runtime_env()
from emotionscope.local_only import install

install()
from emotionscope.audio.models import preload_runtime

preload_runtime()
from emotionscope.contracts import Query, SessionRequest, Payloads, Control
from emotionscope.service import SessionService
from models import wait_for


def interrupt(store):
    assert store.parent.resolve() == (
        ROOT / ".dev"
    ).resolve() and store.name.startswith("resume-gpu-")
    assert not (store / "history.sqlite3").exists()
    svc = SessionService(store, settings=Settings(gpu_batch=64))
    asset = svc.import_file(ROOT / ".dev/gpu-study/长片 1080p.mp4")
    req = SessionRequest(
        source={"kind": "asset", "asset_id": asset["asset_id"]},
        mode="batch",
        channels=asset["channels"],
        range={"from_ms": 137, "to_ms": 74892},
        modules=list(Payloads),
        retention={"mesh": True, "transcript": True},
    )
    sid = svc.create(req)["id"]
    for _ in range(4000):
        j = svc.store.session(sid)
        if j["status"] in {"failed", "completed", "cancelled"}:
            raise AssertionError(j.get("error"))
        if j["status"] == "running" and 42000 < j["checkpoint_ms"] < 68000:
            print("interrupt at", j["checkpoint_ms"], j["progress_ms"], flush=True)
            os._exit(54)
        time.sleep(0.05)
    raise AssertionError("No durable checkpoint before timeout")


def keys(svc, sid):
    result = []
    for event in svc.store.iterate(sid, Query(limit=850)):
        if event["topic"] in ("user.marker", "system.quality"):
            continue
        data = event["data"]
        result.append(
            (
                event["topic"],
                event["event_id"],
                event["start_ms"],
                event["end_ms"],
                event["status"],
                data.get("kind"),
                data.get("peak_ms"),
                data.get("top"),
                data.get("text"),
            )
        )
    assert len(result) == len({x[1] for x in result})
    return result


def run(store):
    svc = SessionService(store, settings=Settings(gpu_batch=64))
    try:
        paused = svc.store.list_sessions(limit=1)[0]
        assert paused["status"] == "paused" and paused["interrupted"]
        assert (
            0 < paused["resume_anchor"]["us"] // 1000 < paused["checkpoint_ms"] - 36000
        )
        sid = paused["id"]
        svc.control(sid, Control(action="resume"))
        after = wait_for(svc, sid, {"completed"}, 200)
        a = keys(svc, sid)
        print("resumed", len(a), after["vision_counts"], flush=True)
        other = svc.create(SessionRequest.model_validate(paused["request"]))["id"]
        reference = wait_for(svc, other, {"completed"}, 200)
        b = keys(svc, other)
        print("reference", len(b), reference["vision_counts"], flush=True)
        for k in Payloads:
            aa = [x for x in a if x[0] == k]
            bb = [x for x in b if x[0] == k]
            if aa != bb:
                print(
                    k,
                    len(aa),
                    len(bb),
                    next(((x[:8], y[:8]) for x, y in zip(aa, bb) if x != y), None),
                    flush=True,
                )
        assert a == b
        assert after["backend"]["pyfeat"]["backend"] == "cuda"
        assert after["dropped"] == reference["dropped"] == 0
        assert after["vision_counts"] == reference["vision_counts"]
        result = dict(
            test="Intentional exit of isolated test engine followed by resume on 1080p/AAC public fixtures",
            checkpoint_ms=paused["checkpoint_ms"],
            stop_ms=paused["progress_ms"],
            gpu_batch=64,
            visual_warmup_start_ms=paused["resume_anchor"]["us"] / 1000,
            counts=after["vision_counts"],
            identical_event_ids_times_labels_captions=True,
            topics=Counter(x[0] for x in a),
            total_events=len(a),
            frames=reference["vision_counts"]["frames"],
            devices=after["backend"],
        )
        (ROOT / "benchmarks/resume-gpu.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf8"
        )
        print("resume GPU PASS")
    finally:
        svc.close()


if __name__ == "__main__":
    if len(sys.argv) == 2:
        interrupt(Path(sys.argv[1]))
    else:
        with tempfile.TemporaryDirectory(
            dir=ROOT / ".dev", prefix="resume-gpu-"
        ) as name:
            child = subprocess.run([sys.executable, "-u", __file__, name], timeout=235)
            assert child.returncode == 54, child.returncode
            run(Path(name))
