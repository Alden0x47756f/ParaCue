"""Session scheduling. A batch job consumes every selected sample; live input can shed late frames."""

from __future__ import annotations

import threading
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from heapq import merge
from itertools import chain

import av

from ..audio.ahead import AnalysedAudio, prepare_audio
from ..contracts import AssetRef, Query, ServiceError, SessionRequest, wants_gpu
from ..sources.ahead import DecodeAhead
from ..sources.file import Sample, decode, locate, resume_decode
from .events import quality
from .fusion import Fusion

TERMINAL = {"completed", "failed", "cancelled"}
ACTIVE = {"preparing", "running", "capturing", "paused", "queued"}
VIDEO_LEAD_MS = 120
AUDIO_LEAD_MS = 360


@dataclass(slots=True)
class AnalysedVideo(Sample):
    rows: list = field(default_factory=list)


class Cancelled(Exception):
    pass


class Suspended(Exception):
    pass


class Restart(Exception):
    pass


class Finish(Exception):
    pass


@dataclass
class Job:
    id: str
    req: SessionRequest
    segment: int = 0
    start: int = 0
    checkpoint: int = 0
    clock: int = 0
    seek: int | None = None
    user_point: tuple[list | None, int | None, Sample | None] | None = None
    next_batch: int | None = None
    paused: bool = False
    stop: str | None = None
    was: str = "running"
    condition: threading.Condition = field(default_factory=threading.Condition)
    live: object | None = None
    last_clock: float = field(default_factory=time.monotonic)
    paused_seconds: float = 0.0
    resume_at: float = field(default_factory=time.monotonic)
    pause_begin: float | None = None
    force_segment: bool = False
    region_changed: bool = False

    @property
    def device(self):
        return not isinstance(self.req.source, AssetRef)

    def check(self):
        if self.stop == "suspend":
            raise Suspended
        if self.stop == "cancel":
            raise Cancelled
        if self.stop == "finish":
            raise Finish
        if self.seek is not None or self.force_segment:
            raise Restart

    def gate(self, ms=None, base=None, drain=False, lead_ms=0):
        with self.condition:
            while True:
                if drain and self.stop == "finish":
                    return 0
                self.check()
                if self.paused:
                    self.condition.wait(0.25)
                    continue
                if self.req.mode == "batch" or self.device or ms is None:
                    return 0
                ahead = (
                    self.clock
                    if self.req.follow_player
                    else self.start + int(1000 * (time.monotonic() - base - self.paused_seconds))
                )
                if ms <= ahead + lead_ms + 5:
                    return max(0, ahead - ms)
                self.condition.wait(min(0.075, (ms - ahead - lead_ms) / 1000))


class Runner:
    def __init__(self, service, job):
        self.service = service
        self.store = service.store
        self.pool = service.pool
        self.job = job
        self.req = job.req
        self.synchronous = job.req.mode == "live" and job.req.follow_player
        self.played_segments = {}
        self.unfinished_speech = []
        self.frontier = job.start
        self.enabled = set(job.req.modules)
        self.seg = job.segment
        self.pending = []
        self.progress = job.start
        self.started = self.last_commit = self.last_metrics = time.monotonic()
        self.last_durable = self.started
        self.cold_ms = 0
        self.v = self.a = None
        self.speakers = None
        self.replayed_voices = {}
        self.errors = []
        self.extra_runtime = {}
        self.dropped = 0
        self.last_drop = -1000
        self.replaying = bool(job.checkpoint)
        self.resume_at = job.checkpoint
        saved = self.store.session(job.id) if self.replaying else {}
        self._load_face_history(saved)
        # Resume may rewind to an earlier checkpoint to reconstruct temporal
        # state. The already committed tail remains available for review.
        self.committed_end = saved.get("progress_ms", 0) if self.req.retention.signals else 0
        self.anchor = saved.get("resume_anchor")
        self.lost_focus = "sface" in saved.get("backend", {})
        self.done_ms = {}
        self.real_samples = Counter()
        self.elapsed = 0.0
        self.decode_s = 0.0
        self.decode_wait_s = 0.0
        self.write_s = 0.0
        self.writer = None
        self.writes = deque()
        self.write_failed = None
        self.budget_error_at = None
        self.last_overrun = None
        self.throttled = 0
        self.latest_cost = deque(maxlen=450)
        self.caption_lag = deque(maxlen=120)
        self.hidden_until = None
        self.duration_ms = 0
        self.video_size = (640, 360)
        self.visual_asset = None

    def _load_face_history(self, saved):
        self.past_aliases = dict(saved.get("face_aliases", {}))
        self.past_samples = saved.get("face_samples", 0)
        self.past_confirmed = saved.get("face_confirmed", [])
        self.past_track = saved.get("face_last_id", 0)

    def emit(self, rows):
        for row in rows:
            if (
                row.topic == "audio.vad"
                and row.status == "ok"
                and row.end is not None
                and row.data.get("speech")
                and hasattr(self.v, "voice")
            ):
                self.v.voice.append((row.start, row.end))
            if (
                self.synchronous
                and row.topic in {"speech.text", "audio.expression"}
                and row.end is not None
                and row.end > self.progress
            ):
                self.unfinished_speech.append((row.start, row.end))
            if self.replayed_voices and row.topic == "speech.text":
                # Volatile captions can be regenerated while their paired voice
                # events are already durable. Only reuse the exact stored interval.
                key = row.start, row.end
                if key in self.replayed_voices:
                    row.data.pop("speaker_id", None)
                    if original := self.replayed_voices.pop(key):
                        row.data["speaker_id"] = original
            if row.topic in self.enabled or row.topic == "system.quality":
                self.pending.append(row)
            self.pending.extend(self.fusion.feed(row))

    def _restore_speakers(self):
        # A restored process has no old embeddings. Never attach previously
        # assigned names to its newly discovered voices, even at checkpoint 0.
        info = self.store.session(self.job.id)
        named = (int(s[1:]) for s in info.get("speaker_names", {}))
        if self.a.speakers:
            self.a.speakers.offset = max(info.get("speaker_last_id", 0), max(named, default=0))
        if info.get("speaker_last_id") and not self.req.retention.transcript:
            query = Query(
                topics=["audio.expression"], segment_id=self.seg, from_ms=max(0, self.resume_at - 1)
            )
            self.replayed_voices = {
                (r["start_ms"], r["end_ms"]): r["data"].get("speaker_id")
                for r in self.store.iterate(self.job.id, query)
            }

    def init_processors(self, start, still):
        from ..audio.pipeline import Audio
        from ..vision.pipeline import Visual

        previous = self.v
        self.a = self.v = None
        self.fusion = Fusion(self.req, self.seg)
        self.done_ms = {}
        self.unfinished_speech.clear()
        self.frontier = start
        start_time = time.monotonic()
        for channel, fn in (("audio", Audio), ("visual", Visual)):
            if channel not in self.req.channels:
                continue
            try:
                if channel == "audio":
                    # Seeks reset the audio windows, but the speaker IDs belong to this session.
                    self.a = fn(self.pool, self.req, self.duration_ms, speakers=self.speakers)
                    if self.req.mode == "batch" and self.speakers is None:
                        self._restore_speakers()
                    self.speakers = self.a.speakers
                    if self.replaying:
                        self.a.warm_before = max(0, self.resume_at - 36_000)
                else:
                    self.v = fn(
                        self.pool, self.req, self.req.range.from_ms if self.replaying else start, still
                    )
                    if self.anchor:
                        self.v.restore(self.anchor)
                        self.real_samples["visual"] = self.v.counts.get("frames", 0)
                    if (
                        previous is not None
                        and hasattr(previous, "people")
                        and hasattr(self.v, "people")
                    ):
                        self.v.people = previous.people
                        self.v.people.seek()
                        if self.v.groups is not None:
                            self.v.groups.people = self.v.people
                        else:
                            self.v.track_number = previous.track_number + 1
                            if self.v.matcher and previous.matcher:
                                self.v.matcher.model = previous.matcher.model
                    if self.req.subject == "multi":
                        groups = self.v.groups
                        if previous is not None and previous.groups is not None:
                            groups.anchors = previous.groups.anchors
                            groups.last_id = previous.groups.last_id
                        elif self.req.mode == "batch" or self.past_track:
                            # Never associate new embeddings to stale numbers after a restart.
                            groups.last_id = self.store.session(self.job.id).get("face_last_id", 0)
                    elif previous is not None:
                        self.v.resume_focus(previous.focus)
                    elif self.replaying or self.past_track:
                        # A lock could have changed after the original request.
                        # Never reuse its screen coordinates after an app restart.
                        if self.past_track and hasattr(self.v, "track_number"):
                            self.v.track_number = self.past_track + 1
                        self.v.resume_focus(None)
                        if self.lost_focus:
                            self.v.selection_missed()
                    elif not still and self.visual_asset and self.req.selected_point:
                        self._select(self.req.selected_point, self.req.range.from_ms, None)
                    if self.req.mode == "live":
                        self.v.warmup(*self.video_size)
            except Exception as exc:
                if channel == "visual":
                    self.v = None
                reason = exc.error["code"] if isinstance(exc, ServiceError) else "initialization_failed"
                self.errors.append((channel, reason))
                self.pending.append(quality(start, channel, reason, status="unavailable"))
                if len(self.req.channels) == 1:
                    raise
        if not self.a and not self.v:
            raise ServiceError("MODELS_FAILED", "分析模块无法启动，请在设置中检查模型。", 409)
        self.cold_ms = round((time.monotonic() - start_time) * 1000)

    def metrics(self, now):
        duration = max(0.001, now - self.started - self.job.paused_seconds)
        elapsed_ms = max(0, self.progress - self.job.start)
        ratio = elapsed_ms / 1000 / duration
        runtime = {
            **(deepcopy(self.a.runtime) if self.a else {}),
            **(self.v.runtime if self.v else {}),
            **self.extra_runtime,
        }
        vision = self.v.counts if self.v else {}
        n = vision.get("frames", 0)
        span = self.progress - self.req.range.from_ms if self.replaying else elapsed_ms
        hz = round(n * 1000 / max(1, span), 2) if span > 0 else 0
        if self.job.live:
            self.dropped = max(self.dropped, self.job.live.dropped)

        def p95(arr):
            return round(sorted(arr)[int(0.95 * (len(arr) - 1))], 2) if arr else None

        playback = {}
        if self.synchronous:
            # Only the clock-gated consumer can expand a played segment. A seek starts
            # a fresh span even if the new position is earlier than the previous one.
            self.played_segments[str(self.seg)] = [self.job.start, self.frontier]
            self.unfinished_speech = [(a, b) for a, b in self.unfinished_speech if b > self.frontier]
            ready = min(
                self.frontier, min((a for a, _ in self.unfinished_speech), default=self.progress)
            )
            playback = dict(
                played_segments=dict(self.played_segments),
                ready_ms=max(self.job.start, ready),
            )
        return dict(
            **playback,
            segment_id=self.seg,
            progress_ms=max(self.progress, self.committed_end),
            elapsed_ms=round(duration * 1000),
            speed=round(ratio, 3),
            dropped=self.dropped,
            backend=runtime,
            vision_hz=hz,
            vision_counts=dict(vision),
            audio_blocks=self.a.blocks if self.a else 0,
            coverage=round(vision.get("faces", 0) / n, 4) if n else None,
            cold_ms=self.cold_ms,
            failures=self.errors,
            source_counts=dict(self.real_samples),
            p95_step_ms=p95(self.latest_cost),
            p95_asr_ms=p95(self.caption_lag),
            costs_ms={
                k: round(v, 2)
                for k, v in {
                    **(self.v.cost if self.v else {}),
                    **(self.a.cost if self.a else {}),
                    "decode_ms": self.decode_s * 1000,
                    "decode_wait_ms": self.decode_wait_s * 1000,
                    "storage_ms": self.write_s * 1000,
                }.items()
            },
        )

    def _write(self, rows, segment, updates, durable):
        # Never publish a later progress checkpoint after a failed transaction.
        if self.write_failed is not None:
            raise self.write_failed
        start = time.perf_counter()
        try:
            self.store.append(self.job.id, rows, segment, self.req.retention, updates, durable)
        except Exception as exc:
            self.write_failed = exc
            raise
        return time.perf_counter() - start

    def _drain(self, all_pending=False):
        while self.writes and (all_pending or len(self.writes) >= 2 or self.writes[0].done()):
            self.write_s += self.writes.popleft().result()

    def flush(self, force=False, *, publish=False):
        now = time.monotonic()
        # Synchronous files normally publish once per player clock update.
        # A time limit still makes steady progress during large clock jumps.
        interval = 0.12 if self.synchronous or self.req.mode == "batch" else 0.048
        if not force and not publish and len(self.pending) < 160 and now - self.last_commit < interval:
            return
        self._drain(force)
        updates = self.metrics(time.monotonic())
        if self.v and self.req.subject == "multi":
            updates["face_last_id"] = self.v.groups.last_id
        elif self.v and hasattr(self.v, "track_number"):
            updates["face_last_id"] = self.v.track_number
        people = getattr(self.v, "people", None)
        if people and (people.samples or self.past_aliases):
            updates["face_aliases"] = {**self.past_aliases, **people.aliases}
            updates["face_samples"] = self.past_samples + people.samples
            updates["face_confirmed"] = [*self.past_confirmed, *people.confirmed]
        if self.req.mode == "batch" and self.speakers:
            # Journal only the counter, atomically with the events that use it.
            updates["speaker_last_id"] = self.speakers.last_id
        # Checkpoint at the minimum committed time across active tracks. Rewind temporal context on restart.
        checkpoint = max(self.job.checkpoint, min(self.done_ms.values(), default=self.job.checkpoint))
        if self.a and self.req.mode == "batch":
            checkpoint = max(self.job.checkpoint, self.a.checkpoint(checkpoint))
        if self.req.mode == "batch":
            # Published atomically with rows. A subtitle spanning two windows
            # holds back dispatch until the recognizer has actually emitted it.
            updates["ready_ms"] = (
                checkpoint if set(self.req.channels).issubset(self.done_ms) else self.job.start
            )
        durable = force or (
            now - self.last_durable >= 5
            if self.synchronous
            else checkpoint - self.job.checkpoint >= 5000
        )
        if durable and self.req.mode == "batch":
            self.job.checkpoint = checkpoint
            updates["checkpoint_ms"] = checkpoint
            if self.v:
                updates["resume_anchor"] = self.v.anchor_for(checkpoint)
        if self.replaying:
            # Process pre-roll for tracking and VAD, without re-publishing old evidence.
            self.pending = [
                d
                for d in self.pending
                if d.start >= self.resume_at
                or (d.end is not None and d.end >= self.resume_at)
                or d.rev > 1
            ]
        rows, self.pending = self.pending, []
        if self.writer is not None and not force:
            self.writes.append(
                self.writer.submit(self._write, rows, self.seg, deepcopy(updates), durable)
            )
        else:
            self.write_s += self._write(rows, self.seg, updates, durable)
        self.last_commit = now
        if durable:
            self.last_durable = now

    def adapt(self, ms, lag, used):
        if self.req.mode != "live" or self.synchronous or self.throttled >= 3:
            return
        if used + lag <= 200 and lag <= 90:
            if self.last_overrun is not None and ms - self.last_overrun > 500:
                self.budget_error_at = None
            return
        if self.budget_error_at is None or ms < self.budget_error_at:
            self.budget_error_at = ms
        self.last_overrun = ms
        if ms - self.budget_error_at < 5000:
            return
        if self.throttled == 0:
            from .clock import Sampler

            self.v.throttle = Sampler(3, ms * 1000)
        reason = ("lower_rate", "lower_resolution", "use_batch")[self.throttled]
        self.throttled += 1
        self.budget_error_at = ms
        self.pending.append(
            quality(
                ms, "vision", reason, lag=round(used + lag), dropped=self.dropped, status="warming_up"
            )
        )

    def _apply_selection(self):
        if self.job.user_point is None:
            return
        with self.job.condition:
            selection = self.job.user_point
            self.job.user_point = None
        if selection is not None:
            self._select(*selection)

    def _select(self, point, at, reference):
        if point and at is not None and self.visual_asset and reference is None:
            asset = self.visual_asset
            try:
                reference = locate(asset["path"], asset, at, max_edge=1024)
            except (ServiceError, OSError, av.FFmpegError, ValueError):
                # A failed frame read should never lock onto someone else
                # at the same position later in the video.
                self.v.selection_missed()
                self.pending.append(quality(at, "vision", "face_lost", status="unavailable"))
                return
        self.v.select(point, reference)

    def process(self, sample, lag, prepared=None):
        ms = sample.ms
        self.real_samples[sample.kind] += 1
        # File prefetch must not advance the playhead or a user marker into
        # the future. Each row still has its exact, unshifted source PTS.
        if self.synchronous:
            with self.job.condition:
                # A pending seek has already changed the clock. Do not extend
                # the old segment with that target or with predecoded rows.
                self.job.check()
                until = min(self.job.clock, sample.until)
                lead = AUDIO_LEAD_MS if sample.kind == "audio" else VIDEO_LEAD_MS
                self.frontier = max(self.frontier, min(self.job.clock, sample.ms - lead))
        else:
            until = sample.until
        self.progress = max(self.progress, until)
        self.done_ms[sample.kind] = sample.until
        if sample.kind == "visual" and self.v:
            if isinstance(sample, AnalysedVideo):
                prepared = sample.rows
            if prepared is not None:
                self.emit(prepared)
                return
            if self.req.mode == "live" and not self.synchronous and lag > 180:
                self.dropped += 1
                self.adapt(ms, lag, 0.0)
                if self.dropped == 1 or ms - self.last_drop >= 300:
                    self.pending.append(
                        quality(ms, "vision", "late_frame", lag=lag, dropped=self.dropped)
                    )
                    self.last_drop = ms
                    self.v.motion.reset()
                    if self.v.temporal:
                        self.v.temporal.reset()
                    if getattr(self.v, "dynamics", None):
                        self.v.dynamics.reset()
                    if self.req.subject == "multi":
                        for active in self.v.groups.active.values():
                            active.motion.reset()
                return
            start = time.perf_counter()
            self._apply_selection()
            rows = self.v.step(sample)
            used = (time.perf_counter() - start) * 1000
            self.latest_cost.append(used)
            self.adapt(ms, lag, used)
            self.emit(rows)
        elif isinstance(sample, AnalysedAudio):
            self.emit(sample.rows)
            if sample.recognition_ms:
                self.caption_lag.append(sample.recognition_ms)
        elif sample.kind == "audio" and self.a:
            before = self.a.cost["speech_ms"]
            self.emit(self.a.step(sample))
            if self.a.cost["speech_ms"] > before:
                self.caption_lag.append(self.a.cost["speech_ms"] - before + lag)

    def batches(self, items, views):
        # Limit read-ahead by both frame count and bytes. Keep the audio and visual
        # interleave even on variable-rate files, long gaps and the final short batch.
        self.v.plan.gate = self.job.gate
        while True:
            self.job.gate()
            chunk = []
            frames = []
            total = 0
            with self.job.condition:
                if self.job.next_batch is not None:
                    self.v.resize(self.job.next_batch)
                    self.job.next_batch = None
            limit = self.v.plan.limit
            while len(frames) < limit and len(chunk) < 512 and total < 224 * 2**20:
                self.job.gate()
                start = time.perf_counter()
                sample = next(items, None)
                self.decode_wait_s += time.perf_counter() - start
                self.decode_s += items.decode_seconds
                if sample is None:
                    break
                chunk.append(sample)
                total += sample.value.nbytes
                if sample.kind == "visual":
                    frames.append(sample)
            if not chunk:
                return
            if frames:
                self._apply_selection()
                start = time.perf_counter()
                rows = self.v.analyze(frames, views)
                elapsed = (time.perf_counter() - start) * 1000
                self.latest_cost.extend([elapsed / len(frames)] * len(frames))
                results = iter(rows)
            for sample in chunk:
                self.job.gate()
                self.process(sample, 0, next(results) if sample.kind == "visual" else None)
            # Commit a complete inference group. Earlier partial writes could show
            # the entire batch's frame count alongside only its first timestamp.
            self.flush()

    def playback_gate(self, due):
        """Publish the playhead through gaps, even when a selected stream ends early."""
        job = self.job
        while True:
            with job.condition:
                job.check()
                if job.paused:
                    job.condition.wait(0.25)
                    continue
                clock = job.clock
                if due <= clock + 5:
                    return
            # Both source streams have no work left before this clock tick.
            # Never hold the control lock while writing rows.
            if self.pending or self.frontier < clock:
                self.frontier = self.progress = clock
                self.flush(publish=True)
            with job.condition:
                if job.clock == clock:
                    job.condition.wait(0.075)

    def iterate(self, items, base):
        if self.req.mode == "batch" and self.v and self.v.plan.enabled and not self.v.still:
            import psutil

            # On roomy machines decode at most one additional 64-frame 1440x810
            # group, with a strict byte cap for other aspect ratios.
            budget = 48
            try:
                if self.v.plan.limit >= 16 and psutil.virtual_memory().available >= 8 * 2**30:
                    budget = 224
            except OSError:
                pass
            with (
                DecodeAhead(items, byte_limit=budget * 2**20, count_limit=192) as prepared,
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="scene") as views,
            ):
                self.batches(prepared, views)
            return
        draining = self.job.device and self.req.mode == "live"
        while True:
            self.job.gate(drain=draining)
            start = time.perf_counter()
            sample = next(items, None)
            self.decode_s += time.perf_counter() - start
            if sample is None:
                break
            if self.synchronous:
                lead = AUDIO_LEAD_MS if sample.kind == "audio" else VIDEO_LEAD_MS
                self.playback_gate(sample.ms - lead)
                lag = 0
            else:
                lag = self.job.gate(sample.ms, base, drain=draining)
            if (
                draining
                and self.req.retention.media
                and not self.job.live.record_frame(self.job, self.store, sample)
            ):
                self.pending.append(quality(sample.ms, "capture", "cache_full"))
                break
            if draining and not self.job.stop:
                newest = self.job.live.last.get(sample.kind, sample.us)
                lag = max(0, (newest - sample.us) // 1000)
            if sample.kind == "gap":
                self.pending.append(quality(sample.ms, "capture", "frames_dropped", dropped=sample.gap))
                if self.v:
                    self.v.motion.reset()
                    if self.v.temporal:
                        self.v.temporal.reset()
                    if getattr(self.v, "dynamics", None):
                        self.v.dynamics.reset()
                    if self.req.subject == "multi":
                        for active in self.v.groups.active.values():
                            active.motion.reset()
            else:
                if (
                    self.throttled >= 2
                    and sample.kind == "visual"
                    and max(sample.value.shape[:2]) > 640
                ):
                    import cv2

                    factor = 640 / max(sample.value.shape[:2])
                    sample.value = cv2.resize(
                        sample.value, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA
                    )
                self.process(sample, lag)
            self.flush()
        if self.synchronous and self.done_ms:
            # The last prepared packet may precede the player's end callback.
            # Commit its rows now but keep the session alive through playback.
            self.flush(True)
            # An individual selected stream can end before the player does.
            end = (
                self.req.range.from_ms + self.duration_ms
                if self.duration_ms
                else max(self.done_ms.values())
            )
            self.playback_gate(end)
            self.progress = self.frontier = end

    def playback_frames(self, source):
        """Group only frames already due, with a hard bound on both time and memory."""
        plan = getattr(self.v, "plan", None)
        if not plan or not plan.enabled or plan.limit < 2:
            yield from source
            return
        plan.gate = self.job.check
        sample = next(source, None)
        while sample is not None:
            self.job.check()
            frames = [sample]
            until = min(sample.ms, self.job.clock) + VIDEO_LEAD_MS
            sample = None
            while len(frames) < min(plan.limit, 8):
                sample = next(source, None)
                if sample is None or sample.ms > until:
                    break
                frames.append(sample)
                sample = None
            if len(frames) == 1:
                yield frames[0]
            else:
                self._apply_selection()
                start = time.perf_counter()
                rows = self.v.analyze(frames)
                elapsed = (time.perf_counter() - start) * 1000
                self.latest_cost.extend([elapsed / len(frames)] * len(frames))
                for frame, data in zip(frames, rows, strict=True):
                    yield AnalysedVideo(frame.kind, frame.us, frame.value, frame.gap, data)
            if sample is None:
                sample = next(source, None)

    @contextmanager
    def playback(self, asset, decoder, track):
        """Two decoders share one source clock; never queue unbounded RGB frames."""
        req, job = self.req, self.job

        def source(channels):
            return decode(
                asset["path"],
                asset,
                channels,
                req.sampling.vision_hz,
                track,
                start=job.start,
                end=req.range.to_ms,
                max_edge=1024,
                grid_origin=req.range.from_ms,
                accelerate=wants_gpu(req, "decoder"),
                decoder=decoder if "visual" in channels else None,
                gate=job.check,
            )

        def due(sample):
            lead = AUDIO_LEAD_MS if sample.kind == "audio" else VIDEO_LEAD_MS
            return sample.us - lead * 1000

        with ExitStack() as stack:
            streams = []
            if self.a:
                prepared = prepare_audio(source(["audio"]), self.a, job.check)
                # Four seconds of 16k mono float audio, plus the bounded VAD
                # working set and at most one in-flight recognition.
                audio = stack.enter_context(
                    DecodeAhead(prepared, byte_limit=4 * 16_000 * 4, count_limit=512)
                )
                streams.append(audio)
            if self.v:
                frames = stack.enter_context(closing(source(["visual"])))
                streams.append(stack.enter_context(closing(self.playback_frames(frames))))
            # Prepare the first frame and caption before telling the player to
            # start. The same small window is valid after a seek while paused.
            items = merge(*streams, key=due)
            for sample in items:
                job.check()
                if due(sample) > job.start * 1000:
                    items = chain((sample,), items)
                    break
                self.process(sample, 0)
            if self.pending:
                self.flush(publish=True)
            yield items

    def run(self, asset):
        if self.req.mode != "batch":
            return self._run(asset)
        # At most one active and one queued transaction. Drain on pause-to-disk,
        # cancellation, errors and EOF before the service changes session status.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="history") as self.writer:
            try:
                return self._run(asset)
            finally:
                self._drain(True)

    def _run(self, asset):
        job = self.job
        req = self.req
        if job.device and req.mode == "batch":
            self.service.transition(job, "capturing")
            asset = job.live.record(job, self.store)
            with job.condition:
                if job.stop == "cancel":
                    raise Cancelled
                job.stop = None
            if self.store.session(job.id).get("recording_stopped"):
                self.pending.append(quality(0, "capture", "cache_full"))
            for stamp, lost in job.live.recording_gaps:
                self.pending.append(quality(stamp, "capture", "frames_dropped", dropped=lost))
            for channel in set(req.channels) - set(asset["channels"]):
                self.pending.append(quality(0, channel, "no_samples", status="unavailable"))
            req = self.req = req.model_copy(update={"channels": asset["channels"]})
            job.start = 0
        self.visual_asset = asset
        still = bool(asset and asset.get("kind") == "image")
        if req.mode == "live" and "visual" in req.channels:
            rect = getattr(req.source, "rect_px", None)
            if rect:
                self.video_size = (rect.w, rect.h)
            elif asset and asset.get("video"):
                self.video_size = (asset["video"]["width"], asset["video"]["height"])
            else:
                self.video_size = (1280, 720)
        if asset:
            self.duration_ms = max(
                0, (req.range.to_ms or asset.get("duration_ms", 0)) - req.range.from_ms
            )
        while True:
            self.seg = job.segment
            self.progress = job.start
            self.init_processors(job.start, still)
            if job.device and req.mode == "live":
                source = closing(job.live.samples(job))
            else:
                decoder = (
                    self.extra_runtime.setdefault("decoder", {"backend": "cpu", "version": "FFmpeg"})
                    if "visual" in req.channels and not still
                    else None
                )
                track = getattr(req.source, "audio_track", 0)
                if self.synchronous:
                    source = self.playback(asset, decoder, track)
                elif self.anchor:
                    source = closing(
                        resume_decode(
                            asset["path"],
                            asset,
                            req.channels,
                            req.sampling.vision_hz,
                            track,
                            req.range.from_ms,
                            req.range.to_ms,
                            self.anchor["us"],
                            accelerate=wants_gpu(req, "decoder"),
                            decoder=decoder,
                            gate=job.check,
                        )
                    )
                else:
                    source = closing(
                        decode(
                            asset["path"],
                            asset,
                            req.channels,
                            req.sampling.vision_hz,
                            track,
                            start=req.range.from_ms if self.replaying else job.start,
                            end=req.range.to_ms,
                            max_edge=1440 if req.mode == "batch" else 1024,
                            grid_origin=req.range.from_ms,
                            accelerate=wants_gpu(req, "decoder"),
                            decoder=decoder,
                            gate=job.check,
                        )
                    )
            try:
                with source as items:
                    with job.condition:
                        if self.synchronous:
                            job.check()
                        self.service.transition(job, "running", **self.metrics(time.monotonic()))
                        base = self.started = time.monotonic()
                        job.paused_seconds = 0.0
                    self.iterate(items, base)
            except Restart:
                self.flush(True)
                with job.condition:
                    if job.region_changed:
                        # Keep IDs distinct across crops. A normal seek may reuse
                        # focus and embeddings, a new area must start without them.
                        req = self.req = job.req
                        self.v = None
                        self._load_face_history(self.store.session(job.id))
                        job.region_changed = False
                    job.segment += 1
                    job.start = job.seek if job.seek is not None else self.progress
                    if job.seek is None:
                        job.clock = job.start
                    job.seek = None
                    job.force_segment = False
                    job.checkpoint = 0
                continue
            except Finish:
                pass
            except Suspended:
                self.flush(True)
                raise
            break
        if job.device and req.mode == "live" and req.retention.media:
            asset = job.live.finish_recording()
        if self.a and not self.synchronous:
            self.emit(self.a.finish())
        if not self.real_samples and not job.device and job.stop != "finish":
            raise ServiceError("EMPTY_RANGE", "该范围没有可分析的样本，请调整所选时间。", 422)
        if asset and not still:
            end = req.range.to_ms or asset["duration_ms"]
            self.progress = (
                end if req.mode == "batch" and job.stop != "finish" else min(end, self.progress)
            )
        self.flush(True)
        self.store.flush(job.id)
