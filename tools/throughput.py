"""End-to-end file analysis on the public fixture. Warm model timings exclude opening the app."""

from __future__ import annotations
import argparse
import hashlib
import json
import statistics
import tempfile
import time
from pathlib import Path
from collections import Counter

from emotionscope.settings import ROOT, runtime_env

runtime_env()
from emotionscope.local_only import install

install()
from emotionscope.audio.models import preload_runtime

preload_runtime()
from emotionscope.contracts import Query, Payloads, SessionRequest
from emotionscope.service import SessionService
from emotionscope.core.jobs import TERMINAL
from emotionscope.vision.models import YuNet, ExpressionModel

import numpy as np
import psutil
import torch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", type=int, nargs="+", default=[1])
    parser.add_argument("--warmup-batch", type=int, default=1)
    parser.add_argument(
        "--prime-each",
        action="store_true",
        help="Warm every tested shape before collecting samples",
    )
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--report", default="throughput")
    parser.add_argument("--vision", default="hybrid")
    parser.add_argument("--rate", default="10")
    parser.add_argument("--input", default="中文 访谈样片.mp4")
    args = parser.parse_args()
    source = ROOT / ".dev/samples" / args.input
    timings = Counter()

    def capture(cls, name, tag):
        old = getattr(cls, name)

        def measured(*items, **kw):
            t = time.perf_counter()
            result = old(*items, **kw)
            timings[tag] += (time.perf_counter() - t) * 1000
            return result

        setattr(cls, name, measured)

    capture(YuNet, "detect", "yunet_ms")
    capture(
        ExpressionModel,
        "infer_many" if hasattr(ExpressionModel, "infer_many") else "infer",
        "model_ms",
    )
    ref = None
    with tempfile.TemporaryDirectory(dir=ROOT / ".dev") as tmp:
        svc = SessionService(Path(tmp))
        try:
            asset = svc.import_file(source)
            report = dict(
                device=torch.cuda.get_device_name(),
                cuda=torch.version.cuda,
                torch=str(torch.__version__),
                input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                cpu_count=psutil.cpu_count(),
                vision=args.vision,
                duration_ms=asset["duration_ms"],
                tracking_hz=30,
                expression_hz=args.rate,
                conditions="Warm Py-Feat CUDA fp32, all modules + optical flow, selection 30 Hz. No player. Timed through final durable commit. GPU allocation excludes CUDA context. Stage times may overlap.",
                runs=[],
                summary={},
                warmup_by_batch={},
            )

            def measure(n, warmup=False):
                nonlocal ref
                params = (
                    {"gpu_batch": n}
                    if "gpu_batch" in SessionRequest.model_fields
                    else {}
                )
                req = SessionRequest(
                    source={"kind": "asset", "asset_id": asset["asset_id"]},
                    channels=asset["channels"],
                    modules=list(Payloads),
                    mode="batch",
                    backend="auto",
                    vision=args.vision,
                    sampling={
                        "expression_hz": "native"
                        if args.rate == "native"
                        else float(args.rate)
                    },
                    **params,
                )
                timings.clear()
                torch.cuda.reset_peak_memory_stats()
                start = time.perf_counter()
                cpu = time.process_time()
                sid = svc.create(req)["id"]
                while time.perf_counter() - start < 150:
                    task = svc.store.session(sid)
                    if task["status"] in TERMINAL:
                        break
                    time.sleep(0.01)
                elapsed = (time.perf_counter() - start) * 1000
                cpu_ms = (time.process_time() - cpu) * 1000
                assert task["status"] == "completed", task.get("error")
                assert task["backend"]["pyfeat"]["backend"] == "cuda"
                assert task["dropped"] == 0
                rows = list(svc.store.iterate(sid, Query(limit=1000)))
                scores = np.array(
                    [
                        [
                            *r["data"]["scores"].values(),
                            r["data"]["valence"],
                            r["data"]["arousal"],
                        ]
                        for r in rows
                        if r["topic"] == "face.expression" and r["status"] == "ok"
                    ]
                )
                assert len(scores) > 0
                keys = [
                    (
                        r["topic"],
                        r.get("track_id"),
                        r["start_ms"],
                        r.get("end_ms"),
                        r.get("status"),
                        r["data"].get("kind"),
                        r["data"].get("top"),
                        r["data"].get("text"),
                        r["data"].get("peak_ms"),
                    )
                    for r in rows
                ]
                if ref is None:
                    ref = keys, scores
                if keys != ref[0]:
                    print(
                        "first difference",
                        next(((a, b) for a, b in zip(keys, ref[0]) if a != b), None),
                        len(keys),
                        len(ref[0]),
                    )
                assert keys == ref[0]
                delta = round(float(np.abs(scores - ref[1]).max()), 7)
                assert delta < 0.005
                costs = task["costs_ms"]
                result = dict(
                    batch=n,
                    elapsed_ms=round(elapsed, 1),
                    speed=round(asset["duration_ms"] / elapsed, 3),
                    cpu_pct=round(cpu_ms / elapsed * 100 / psutil.cpu_count(), 2),
                    gpu_alloc_mib=round(torch.cuda.max_memory_allocated() / 2**20, 1),
                    costs={**costs, **{k: round(v, 2) for k, v in timings.items()}},
                    max_score_delta=delta,
                    identical_event_order_labels_and_times=True,
                    events=len(rows),
                    frames=task["vision_counts"]["frames"],
                    expressions=len(scores),
                    backend=task["backend"]["pyfeat"],
                    decoder=task["backend"].get("decoder"),
                    speech=task["backend"].get("sensevoice"),
                )
                print(
                    "warmup" if warmup else "run",
                    n,
                    result["elapsed_ms"],
                    result["speed"],
                    result["costs"],
                    delta,
                    flush=True,
                )
                if warmup:
                    report.setdefault("first", result)
                    report["warmup_by_batch"][n] = result
                else:
                    report["runs"].append(result)
                    page = [r for r in report["runs"] if r["batch"] == n]
                    report["summary"][n] = {
                        k: round(statistics.median(r[k] for r in page), 3)
                        for k in ("elapsed_ms", "speed", "gpu_alloc_mib", "cpu_pct")
                    }
                    report["summary"][n]["ms"] = {
                        k: round(
                            statistics.median(r["costs"].get(k, 0) for r in page), 2
                        )
                        for k in result["costs"]
                    }
                    report["summary"][n]["count"] = len(page)
                    (ROOT / "benchmarks" / (args.report + ".json")).write_text(
                        json.dumps(report, indent=2) + "\n", encoding="utf8"
                    )

            measure(args.warmup_batch, True)
            if args.prime_each:
                for batch in args.batches:
                    if batch != args.warmup_batch:
                        measure(batch, True)
            for i in range(args.rounds):
                for batch in args.batches if i % 2 == 0 else reversed(args.batches):
                    measure(batch)
        finally:
            svc.close()


if __name__ == "__main__":
    main()
