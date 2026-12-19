"""Paced 30 Hz / 48 kHz capture simulation. Uses only project fixture data."""

from __future__ import annotations

import argparse
from array import array
import json
import mmap
from pathlib import Path
import subprocess
import tempfile
import threading
import time

import av
import numpy as np
import psutil

from emotionscope.settings import ROOT, runtime_env

runtime_env()
from emotionscope.local_only import install, denied_count

install()
from emotionscope.audio.models import preload_runtime

preload_runtime()
from emotionscope.service import SessionService
from emotionscope.commands import Commands
from emotionscope.contracts import SessionRequest, Control, Payloads, Query
from emotionscope.views import overview


def fixture():
    path = ROOT / ".dev/samples/中文 访谈样片.mp4"
    with av.open(str(path)) as source:
        frames = [f.to_ndarray(format="bgra").tobytes() for f in source.decode(video=0)]
    with av.open(str(path)) as source:
        res = av.AudioResampler(format="flt", layout="stereo", rate=48000)
        pcm = b"".join(
            s.to_ndarray().tobytes()
            for f in source.decode(audio=0)
            for s in res.resample(f)
        )
    # A brief pause between utterances for VAD hangover and final ASR.
    pcm += bytes(48000 * 8 * 2)
    audio = [pcm[i : i + 12800] for i in range(0, len(pcm) - 12800, 12800)]
    return frames, audio


def quantile(values, p=95):
    # Take a snapshot before NumPy releases the GIL. A borrowed memoryview would
    # prevent the producer from appending timestamps while calculating quantiles.
    return round(float(np.percentile(values[:], p)), 2) if values else None


def gpu():
    try:
        line = (
            subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=temperature.gpu,memory.used,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=4,
            )
            .decode()
            .splitlines()[0]
        )
        return list(map(int, line.split(",")))
    except Exception:
        return None


def run(root, duration, file, profile):
    frames, audio = fixture()
    process = psutil.Process()
    svc = SessionService(root)
    d = Commands(svc)
    req = SessionRequest(
        source={
            "kind": "roi",
            "display_id": "generated",
            "rect_px": {"x": 0, "y": 0, "w": 640, "h": 360},
            "audio": {"kind": "process", "device_id": "generated"},
        },
        channels=["visual", "audio"],
        mode="live",
        modules=list(Payloads),
        sampling={"vision_hz": 30, "expression_hz": 10},
        backend=profile,
    )
    start = time.perf_counter()
    info = d.call("start_capture", {"request": req.model_dump()}, True)
    sid = info["session"]["id"]
    job = svc.jobs[sid]
    live = job.live
    store = svc.store
    while not live.ready:
        assert time.perf_counter() - start < 90 and not live.closed, store.session(
            sid
        ).get("error")
        time.sleep(0.02)
    memory = mmap.mmap(-1, len(live.memory), tagname=live.name)
    frame_count = 0
    metrics = {}
    cpus = psutil.cpu_count()
    started_cpu = time.process_time()

    def mean_cpu():
        return round(
            100
            * (time.process_time() - started_cpu)
            / max(0.001, time.perf_counter() - base)
            / cpus,
            3,
        )

    points = []
    done = threading.Event()
    errors = []
    network = {"checks": 0, "external_tcp": 0, "listening_tcp": 0, "udp": 0}
    values = {
        k: array("d")
        for k in [
            "consumer_latency",
            "feed",
            "chart",
            "lookup",
            "scheduler_jitter",
            "speech_latency",
        ]
    }

    def save(current):
        import torch

        metrics.update(
            logical_cpus=cpus,
            cpu_process_mean_pct=mean_cpu(),
            torch=str(torch.__version__),
            gpu=torch.cuda.get_device_name() if torch.cuda.is_initialized() else None,
            input="generated 640x360 / 30 Hz, 48 kHz, dual channel, repeated fixtures",
            sampling=req.sampling.model_dump(),
            profile=profile,
            target_seconds=duration,
            wall_seconds=round(time.perf_counter() - base, 3),
            input_frames=frame_count,
            measurements=points,
            backend=current.get("backend"),
            progress_ms=current["progress_ms"],
            status=current["status"],
            vision_counts=current.get("vision_counts"),
            dropped=current["dropped"],
            network={**network, "python_denied": denied_count()},
            handles=process.num_handles(),
            watermark_seq=current["watermark_seq"],
            costs_ms=current.get("costs_ms"),
            coverage=current.get("coverage"),
            failures=current.get("failures"),
            cuda_peak_mib=round(torch.cuda.max_memory_allocated() / 2**20, 1)
            if torch.cuda.is_initialized()
            else 0,
            latency_ms={
                k: dict(
                    p50=quantile(v, 50),
                    p95=quantile(v),
                    p99=quantile(v, 99),
                    count=len(v),
                )
                for k, v in values.items()
            },
        )
        temp = file.with_suffix(".partial")
        temp.write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf8"
        )
        temp.replace(file)

    def review():
        try:
            seq = 0
            target = 0
            graph = 0
            lookup = 0
            check = 0
            n = 0
            while not done.is_set():
                elapsed = time.perf_counter() - base
                if elapsed > check:
                    import socket, ipaddress

                    for conn in process.net_connections(kind="inet"):
                        if conn.type == socket.SOCK_DGRAM:
                            network["udp"] += 1
                        elif (
                            conn.raddr
                            and not ipaddress.ip_address(conn.raddr.ip).is_loopback
                        ):
                            network["external_tcp"] += 1
                        elif conn.status == "LISTEN":
                            network["listening_tcp"] += 1
                    network["checks"] += 1
                    check = elapsed + 0.47
                page = store.stream(
                    sid,
                    seq,
                    topics=["face.box", "speech.text", "system.quality"],
                    limit=450,
                )
                seq = page["meta"]["after_seq"]
                now = (time.perf_counter() - base) * 1000
                for r in page["data"]:
                    if r["topic"] == "face.box" and r["status"] == "ok":
                        values["consumer_latency"].append(now - r["start_ms"])
                    if r["topic"] == "speech.text":
                        values["speech_latency"].append(now - r["end_ms"])
                s = store.session(sid)
                if s["status"] == "failed":
                    raise RuntimeError(s.get("error"))
                if elapsed > graph:
                    t = time.perf_counter()
                    overview(
                        store,
                        sid,
                        end=max(1, s["progress_ms"] + 1),
                        segment=s["segment_id"],
                        pixels=1250,
                    )
                    values["chart"].append(1000 * (time.perf_counter() - t))
                    graph = elapsed + 1.2
                if elapsed > lookup:
                    t = time.perf_counter()
                    p = max(0, s["progress_ms"] - 3200)
                    store.events(
                        sid,
                        Query(
                            from_ms=p,
                            to_ms=p + 3800,
                            topics=[
                                "face.action",
                                "face.box",
                                "face.expression",
                                "audio.vad",
                                "audio.expression",
                            ],
                            limit=900,
                        ),
                    )
                    values["lookup"].append(1000 * (time.perf_counter() - t))
                    lookup = elapsed + 4.75
                if elapsed >= target:
                    import torch

                    n += 1
                    gb = gpu()
                    record = dict(
                        time=round(elapsed, 1),
                        cpu_process_pct=round(process.cpu_percent(None) / cpus, 2),
                        rss_mib=round(process.memory_info().rss / 2**20, 2),
                        system_gpu_temp_c_total_vram_mib_util_percent=gb,
                        events=seq,
                        dropped=s["dropped"],
                        queue_sizes=[len(q) for q in live.queues.values()],
                        cuda_alloc_mib=round(torch.cuda.memory_allocated() / 2**20, 2)
                        if torch.cuda.is_initialized()
                        else 0,
                        stored_mib=round(
                            sum(
                                p.stat().st_size
                                for p in root.glob("**/*")
                                if p.is_file()
                            )
                            / 2**20,
                            2,
                        ),
                    )
                    points.append(record)
                    save(s)
                    print(record, metrics["latency_ms"]["chart"]["p95"], flush=True)
                    target = elapsed + (10 if elapsed < 60 else 60)
                done.wait(0.038)
        except Exception as e:
            errors.append(e)
            done.set()

    process.cpu_percent(None)
    started_cpu = time.process_time()
    base = time.perf_counter()
    read = threading.Thread(target=review, daemon=True)
    read.start()
    try:
        for i in range(duration * 30):
            if done.is_set():
                break
            delta = base + i / 30 - time.perf_counter()
            if delta > 0:
                time.sleep(delta)
            t = time.perf_counter()
            values["scheduler_jitter"].append(abs(t - base - i / 30) * 1000)
            slot = i % 2
            meta = dict(
                qpc_us=10_000_000 + round(i * 1_000_000 / 30), epoch=0, slot=slot, seq=i
            )
            memory.seek(slot * live.stride)
            memory.write(frames[i % len(frames)])
            live.receive(
                job, dict(**meta, track="visual", format="bgra8", w=640, h=360)
            )
            memory.seek(2 * live.stride + 65536 * slot)
            memory.write(audio[i % len(audio)])
            live.receive(
                job, dict(**meta, track="audio", format="f32le_48k_stereo", n=1600)
            )
            values["feed"].append(1000 * (time.perf_counter() - t))
            frame_count += 1
        if errors:
            raise errors[0]
        time.sleep(0.32)
        svc.control(sid, Control(action="finish"))
        with svc.lock:
            assert svc.lock.wait_for(lambda: sid not in svc.jobs, 15)
        done.set()
        read.join(12)
        final = store.session(sid)
        save(final)
        print("finished", metrics["latency_ms"], final["status"], flush=True)
        assert (
            final["status"] == "completed"
            and final["progress_ms"] >= duration * 1000 - 400
        )
        assert not errors
    finally:
        done.set()
        read.join(10)
        memory.close()
        svc.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--profile", choices=["auto", "cpu"], default="auto")
    parser.add_argument("--report", default="soak")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="soak-", dir=ROOT / ".dev") as temp:
        run(
            Path(temp),
            args.seconds,
            ROOT / "benchmarks" / (args.report + ".json"),
            args.profile,
        )
