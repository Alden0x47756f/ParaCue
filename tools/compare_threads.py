"""A/B CPU usage during CUDA inference. Keep the same weights, frames, rates and optical flow."""

import argparse
import hashlib
import json
import time

from emotionscope.settings import ROOT, ModelRegistry, runtime_env

runtime_env()
from emotionscope.local_only import install

install()
from emotionscope.audio.models import preload_runtime

preload_runtime()
from emotionscope.contracts import SessionRequest, Payloads
from emotionscope.vision.models import Pool
from emotionscope.vision.pipeline import Visual
from emotionscope.sources.file import Sample, decode

import numpy as np
import psutil
import torch


def measure(pool, frames, n, threads):
    torch.set_num_threads(threads)
    req = SessionRequest(
        source={"kind": "asset", "asset_id": "test"},
        channels=["visual"],
        mode="live",
        modules=[k for k in Payloads if k.startswith("face.")],
        backend="auto",
        vision="hybrid",
    )
    pipeline = Visual(pool, req, 0)
    assert pipeline.pool.expr.device == "cuda"
    pipeline.warmup()
    process = psutil.Process()
    events = []
    costs = []
    outputs = []
    begin = time.perf_counter()
    cpu_start = time.process_time()
    times = lambda: {t.id: t.user_time + t.system_time for t in process.threads()}
    initial = times()
    for i in range(n):
        when = begin + i / 30
        if time.perf_counter() < when:
            time.sleep(max(0, when - time.perf_counter()))
        started = time.perf_counter()
        rows = pipeline.step(
            Sample("visual", round(i * 1e6 / 30), frames[i % len(frames)])
        )
        costs.append(1000 * (time.perf_counter() - started))
        for r in rows:
            if r.topic == "face.expression" and r.status == "ok":
                outputs.append([r.start, *r.data["scores"].values()])
            if r.topic == "face.action":
                events.append([r.start, r.data["kind"], r.data["peak_ms"], r.end])
    time.sleep(max(0, begin + n / 30 - time.perf_counter()))
    duration = time.perf_counter() - begin
    cpu = (time.process_time() - cpu_start) / duration
    top = sorted(
        [(s - initial.get(k, 0)) / duration for k, s in times().items()], reverse=True
    )
    data = dict(
        torch_threads=torch.get_num_threads(),
        cpu_pct=round(100 * cpu / psutil.cpu_count(), 2),
        cpu_cores=round(cpu, 3),
        hottest_threads=[round(x, 3) for x in top[:6]],
        duration_s=round(duration, 2),
        frames=pipeline.counts["frames"],
        expressions=len(outputs),
        actions=len(events),
        p95_step_ms=round(float(np.percentile(costs, 95)), 3),
        active_backend=pipeline.pool.expr.device,
    )
    print(data, flush=True)
    return data, np.array(outputs), events


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=180)
    ap.add_argument("--threads", type=int, nargs="+", default=[1, 4, 1])
    ap.add_argument("--report", default="cpu-threads")
    args = ap.parse_args()
    from emotionscope.sources.file import inspect_file

    path = ROOT / ".dev/samples/中文 访谈样片.mp4"
    info = inspect_file(path)
    frames = [s.value for s in decode(path, info, ["visual"], 30)]
    pool = Pool(ModelRegistry("models"))
    try:
        pool.classifier("auto")
        report = {
            "input_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "machine": torch.cuda.get_device_name(0),
            "logical_cpus": psutil.cpu_count(),
            "torch": str(torch.__version__),
            "cuda": torch.version.cuda,
            "workload": "vision only, paced 30Hz, Py-Feat 10Hz, MediaPipe+YuNet, all face topics and optical flow",
            "runs": [],
        }
        scores = None
        for threads in args.threads:
            result, actual, actions = measure(pool, frames, args.frames, threads)
            if scores is None:
                scores = actual
                original = actions
            assert actions == original
            assert len(actual) > 0 and scores.shape == actual.shape
            assert np.array_equal(scores[:, 0], actual[:, 0])
            result["max_score_delta"] = float(
                np.max(np.abs(scores[:, 1:] - actual[:, 1:]))
            )
            result["actions_identical"] = actions == original
            report["runs"].append(result)
            (ROOT / "benchmarks" / (args.report + ".json")).write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf8"
            )
    finally:
        pool.release()


if __name__ == "__main__":
    main()
