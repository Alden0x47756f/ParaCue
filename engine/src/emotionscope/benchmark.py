"""Opt-in, per-process benchmark. Test material and inferred signals are never persisted."""

from __future__ import annotations
from collections import defaultdict
import threading
import time
import sys

import numpy as np
import psutil

from .contracts import Payloads, ServiceError, SessionRequest, wants_gpu
from .settings import local_path
from .sources.file import Sample, decode, inspect_file

DURATION = 60


class Profile:
    def __init__(self, svc, path):
        self.svc = svc
        self.path = local_path(path) if path else None
        self.info = inspect_file(self.path) if path else None
        self.status = {"status": "running", "progress": 0.0, "message": "初始化分析模块"}
        self.cancelled = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="local-profiler")
        self.ram = 0.0
        self.vram = 0.0
        self.process = psutil.Process()
        self.steps = defaultdict(list)
        self.cold = {}
        self.skips = 0
        self.pictures = 0
        self.first = 0.0

    def memory(self):
        self.ram = max(self.ram, self.process.memory_info().rss / 2**20)
        if "torch" in sys.modules:
            import torch

            if torch.cuda.is_initialized():
                self.vram = max(self.vram, torch.cuda.max_memory_allocated() / 2**20)

    def change(self, **values):
        self.status = {**self.status, **values}

    def measure(self, key, fn):
        t = time.perf_counter()
        v = fn()
        self.steps[key].append((time.perf_counter() - t) * 1000)
        return v

    def run(self):
        pool = None
        try:
            from .vision.models import Pool

            settings = self.svc.settings
            if "torch" in sys.modules:
                import torch

                if torch.cuda.is_initialized():
                    torch.cuda.reset_peak_memory_stats()
            pool = Pool(self.svc.registry)
            channels = self.info["channels"] if self.info else ["visual", "audio"]
            modules = [
                k
                for k in Payloads
                if k not in {"body.action", "body.motion"}
                and (not k.startswith("face.") or "visual" in channels)
                and (not k.startswith(("audio.", "speech.")) or "audio" in channels)
                and not (
                    settings.vision == "mediapipe"
                    and k in ("face.expression", "face.au", "state.expression")
                )
            ]
            request = SessionRequest(
                mode="live",
                channels=channels,
                modules=modules,
                source={"kind": "asset", "asset_id": "diagnostic"},
                backend=settings.backend,
                devices=settings.devices,
                speech_backend=settings.speech_backend,
                subject=settings.subject,
                vision=settings.vision,
            )
            pool.prepare(request)
            visual = None
            audio = None
            if "visual" in channels and not self.cancelled.is_set():
                from .vision.pipeline import Visual

                begin = time.perf_counter()
                visual = Visual(pool, request, 0, False)
                size = (self.info or {}).get("video") or {}
                visual.warmup(size.get("width", 640), size.get("height", 360))
                self.cold["visual"] = round((time.perf_counter() - begin) * 1000)
                self.memory()
            if "audio" in channels and not self.cancelled.is_set():
                from .audio.pipeline import Audio

                self.change(message="加载声音模型")
                begin = time.perf_counter()
                audio = Audio(pool, request)
                self.cold["audio"] = round((time.perf_counter() - begin) * 1000)
                self.memory()
            if self.cancelled.is_set():
                return
            self.first = time.perf_counter()
            self.change(message="测试中", cold_ms=self.cold)
            if self.path:
                self.file_input(visual, audio)
            else:
                self.synthetic(visual, audio)
            elapsed = max(0.001, time.perf_counter() - self.first)
            report = {}
            for k, items in self.steps.items():
                if items:
                    p50, p95 = np.percentile(items, [50, 95]).tolist()
                    report[k] = dict(
                        samples=len(items),
                        p50_ms=round(p50, 2),
                        p95_ms=round(p95, 2),
                        hz=round(len(items) / elapsed, 2),
                    )
            self.memory()
            if not report:
                raise ServiceError("NO_SAMPLES", "没有收到测试样本。", 409)
            expr = pool.expr
            label = (
                ("YuNet + Py-Feat" if visual and visual.mode == "pyfeat" else "MediaPipe + Py-Feat")
                if expr
                else ""
            )
            label = (label + " " + expr.device.upper()) if expr else "CPU"
            slow = (
                self.skips > self.pictures * 0.08
                or report.get("pipeline", {}).get("p95_ms", 0) > 65
                or report.get("speech", {}).get("p95_ms", 0) > 1700
            )
            self.change(
                status="completed",
                progress=1.0,
                message="测试完成",
                metrics=report,
                suggestion="light" if slow else "standard",
                ram_mb=round(self.ram),
                vram_mb=round(self.vram) if expr and expr.device == "cuda" else 0,
                backend=label,
                skipped=self.skips,
                frames=self.pictures,
                actual_seconds=round(elapsed, 2),
                synthetic=not bool(self.path),
            )
        except Exception as exc:
            msg = (
                exc.error["message"]
                if isinstance(exc, ServiceError)
                else "测试中断，请在设置中检查本地模型和素材。"
            )
            self.change(status="failed", message=msg)
        finally:
            if self.cancelled.is_set():
                self.change(status="cancelled", message="已停止")
            if pool:
                pool.release()
            with self.svc.lock:
                self.svc.profiling = False
                self.svc.lock.notify_all()

    def tick(self, now):
        if self.cancelled.is_set() or now - self.first >= DURATION:
            return False
        elapsed = (now - self.first) / DURATION
        if elapsed - self.status["progress"] > 0.006:
            self.change(
                progress=elapsed, message=f"还需约 {max(1, round(DURATION * (1 - elapsed)))} 秒"
            )
            self.memory()
        return True

    def step(self, s, visual, audio):
        if s.kind == "visual":
            start = time.perf_counter()
            before = visual.cost.copy()
            visual.step(s)
            for k, c in (("tracking", "tracking_ms"), ("expression", "classification_ms")):
                delta = visual.cost[c] - before[c]
                if delta > 0:
                    self.steps[k].append(delta)
            self.steps["pipeline"].append(1000 * (time.perf_counter() - start))
            self.pictures += 1
        else:
            before = audio.cost.copy()
            audio.step(s)
            for k, c in (("vad", "vad_ms"), ("speech", "speech_ms")):
                dt = audio.cost[c] - before[c]
                if dt > 0:
                    self.steps[k].append(dt)

    def file_input(self, visual, audio):
        offset = 0
        while self.tick(time.perf_counter()):
            start = time.perf_counter()
            n = 0
            it = decode(
                self.path,
                self.info,
                self.info["channels"],
                hz=30,
                max_edge=1024,
                accelerate=wants_gpu(self.svc.settings, "decoder"),
            )
            try:
                while self.tick(time.perf_counter()):
                    t = time.perf_counter()
                    s = next(it, None)
                    if s is None:
                        break
                    self.steps["decode"].append((time.perf_counter() - t) * 1000)
                    ahead = start + s.us / 1e6 - time.perf_counter()
                    if ahead > 0 and self.cancelled.wait(
                        min(ahead, max(0, self.first + DURATION - time.perf_counter()))
                    ):
                        return
                    n += 1
                    if s.kind == "visual" and ahead < -0.18:
                        self.skips += 1
                        self.pictures += 1
                        continue
                    s.us += offset
                    self.step(s, visual, audio)
            finally:
                it.close()
            if n == 0:
                return
            offset += max(
                100000 if self.info.get("kind") == "image" else 33333, self.info["duration_ms"] * 1000
            )
            if audio:
                before = audio.cost["speech_ms"]
                audio.finish()
                if audio.cost["speech_ms"] > before:
                    self.steps["speech"].append(audio.cost["speech_ms"] - before)
                audio.reset()
            if self.info.get("kind") == "image":
                self.cancelled.wait(max(0.0, 1 / 10 - (time.perf_counter() - start)))

    def synthetic(self, visual, audio):
        from .vision.models import Face

        tile = np.linspace(0, 255, 640, dtype=np.uint8)
        rgb = np.tile(tile.reshape(1, -1, 1), (360, 1, 3))
        mono = (0.045 * np.sin(np.arange(16000) * 2 * np.pi * 250 / 16000)).astype(np.float32)
        chip = Face([0.35, 0.15, 0.3, 0.7])
        index = 0
        while self.tick(time.perf_counter()):
            when = self.first + index / 30
            if when < time.perf_counter() - 0.18:
                self.skips += 1
                self.pictures += 1
                index += 1
                continue
            if self.cancelled.wait(max(0, when - time.perf_counter())):
                return
            rgb[:128, :, 0] = index % 256
            t = time.perf_counter()
            self.step(Sample("visual", round(index * 1e6 / 30), rgb), visual, None)
            if visual.classify and (visual.mode == "pyfeat" or index % 3 == 0):

                def classify():
                    if visual.mode != "pyfeat":
                        visual._detect([rgb])
                    visual._infer([(rgb, chip)])

                self.measure("expression", classify)
                self.steps["pipeline"][-1] = (time.perf_counter() - t) * 1000
            if audio.vad:
                self.measure("vad", lambda: audio.vad(mono[:512]))
            if audio.asr and index % 90 == 0:
                self.measure("speech", lambda: audio.asr(mono))
            index += 1


def command(dispatcher, method, args):
    svc = dispatcher.svc
    with svc.lock:
        state = dispatcher.benchmark
        if method == "benchmark":
            if svc.profiling or svc.jobs:
                raise ServiceError("BUSY", "请先结束正在运行的分析或测试。", 409)
            state = Profile(svc, args.get("path"))
            if svc.pool:
                svc.pool.release()
                svc.pool = None
            svc.profiling = True
            dispatcher.benchmark = state
            state.thread.start()
        elif method == "cancel_benchmark" and state and svc.profiling:
            state.cancelled.set()
        return state.status if state else {"status": "idle", "progress": 0}
