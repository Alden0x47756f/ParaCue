from __future__ import annotations

from collections import deque
from time import perf_counter

import numpy as np

from ..contracts import ServiceError, wants_gpu
from ..core.events import Draft, quality
from .models import VAD, Recognizer, cuda_speech_reason, load_vad, rms, voiced_features
from .speakers import load_speakers

SPEAKER_ERRORS = (
    ServiceError,
    OSError,
    ImportError,
    RuntimeError,
    ValueError,
    MemoryError,
    LookupError,
    AttributeError,
    TypeError,
)


class Audio:
    """Windowed speech detection with bounded look-back and late, source-timed recognition."""

    def __init__(self, pool, request, duration_ms=0, *, speakers=None):
        self.pool = pool
        self.enabled = set(request.modules)
        self.synchronous = request.follow_player
        self.runtime = {}
        self.warnings = []
        self.cost = {"vad_ms": 0.0, "speech_ms": 0.0, "speaker_ms": 0.0}
        self.blocks = 0
        self.recognitions = 0
        self.limit = 1
        self.peak = 0
        self.ready = []
        self.warm_before = 0
        self.asr = None
        self.vad = None
        self.speakers = None
        try:
            gpu = wants_gpu(request, "silero")
            if pool.vad is None or getattr(pool.vad, "gpu", gpu) != gpu:
                pool.vad = load_vad(pool.registry, gpu)
            self.vad = VAD(pool.vad)
            self.runtime["silero"] = getattr(pool.vad, "info", {"backend": "cpu", "version": "16k/512"})
        except Exception as exc:
            self.warnings.append(
                ("silero", exc.error["code"] if isinstance(exc, ServiceError) else "vad_failed")
            )
        if self.enabled & {"speech.text", "audio.expression", "state.expression"}:
            try:
                self._recognizer(request, duration_ms)
            except Exception as exc:
                self.warnings.append(
                    ("sensevoice", exc.error["code"] if isinstance(exc, ServiceError) else "asr_failed")
                )
        if not self.vad and not self.asr and "audio.prosody" not in self.enabled:
            raise ServiceError("AUDIO_MODELS_MISSING", "声音模型不可用，请检查模型清单。", 409)
        if self.asr and self.vad and self.enabled & {"speech.text", "audio.expression"}:
            try:
                self.speakers = speakers or load_speakers(
                    pool.registry,
                    embed_gpu=wants_gpu(request, "campplus"),
                    segment_gpu=wants_gpu(request, "pyannote"),
                )
                self.runtime.update(self.speakers.runtime)
            except SPEAKER_ERRORS as exc:
                reason = exc.error["code"] if isinstance(exc, ServiceError) else "speaker_failed"
                self.warnings.append(("campplus", reason))
        self.reset()

    def _recognizer(self, request, duration_ms):
        prefer = wants_gpu(request, "sensevoice")
        reason = None
        if prefer:
            if self.pool.speech is None or self.pool.speech.device != "cuda":
                reason = cuda_speech_reason(self.pool.registry)
                if not reason:
                    try:
                        self.pool.speech = Recognizer(self.pool.registry, "cuda")
                    except Exception as exc:
                        reason = (
                            exc.error["code"] if isinstance(exc, ServiceError) else "cuda_init_failed"
                        )
            if not reason:
                self.asr = self.pool.speech
                # Delay is bounded to protect source-time fusion. When the user
                # explicitly pairs audio with a face, preserve the original timing.
                self.limit = (
                    1
                    if request.mode == "live"
                    or self.synchronous
                    or request.attribution == "confirmed_single"
                    else 4
                )
                self.runtime["sensevoice"] = {
                    "backend": "cuda",
                    "version": "2024-07-17/fp32",
                    "batch_limit": self.limit,
                    "batch_peak": 0,
                }
                return
        self._cpu(reason)

    def _cpu(self, reason):
        self.asr = None
        self.limit = 1
        if self.pool.speech is None or self.pool.speech.device != "cpu":
            self.pool.speech = None
            self.pool.speech = Recognizer(self.pool.registry)
        self.asr = self.pool.speech
        self.runtime["sensevoice"] = {
            "backend": "cpu",
            "version": "2024-07-17/int8",
            "reason": reason or "cpu_int8",
        }

    def checkpoint(self, until):
        # A partially filled 512-sample window is emitted only on the next
        # packet or a gap. Do not acknowledge its samples prematurely.
        if self.next_us is not None and len(self.pending):
            until = min(until, round(self.next_us / 1000))
        # Unpublished segments must be replayed after an interrupted batch.
        if self.first_voice is not None:
            until = min(until, self.first_voice)
        if self.noise:
            until = min(until, self.noise[0][0])
        if self.ready:
            until = min(until, self.ready[0][2])
        return until

    def reset(self):
        if self.vad:
            self.vad = VAD(self.pool.vad)
        self.pending = np.empty(0, np.float32)
        self.next_us = None
        self.is_voice = False
        self.near = deque(maxlen=3)
        self.pre = deque(maxlen=6)
        self.speech = []
        self.first_voice = None
        self.last_voice = None
        self.noise = []
        self.nonspeech = 0
        self.silence_ms = 0
        self.window = deque(maxlen=2)
        self.last_ms = 0

    def _interpret(self, records, voice, begin, end, speaker_id=None, solo=None):
        if not self.asr or end <= begin or len(records) < 4:
            return []
        pcm = np.concatenate([r[2] for r in records])
        self.ready.append((pcm, voice, begin, end, records[0][0], speaker_id, solo))
        if len(self.ready) >= self.limit or end - self.ready[0][2] >= 12000:
            return self._flush_ready()
        return []

    def _flush_ready(self):
        if not self.ready:
            return []
        pending, self.ready = self.ready, []
        if pending[-1][3] < self.warm_before:
            return []
        start = perf_counter()
        outputs = []
        try:
            while pending:
                tasks = pending[: self.limit]
                try:
                    # Group by duration inside this bounded window. Restore input order.
                    order = sorted(range(len(tasks)), key=lambda i: len(tasks[i][0]), reverse=True)
                    raw = self.asr.many([tasks[i][0] for i in order])
                    pairs = sorted(zip(order, raw, strict=True))
                except Exception:
                    if self.asr.device != "cuda":
                        raise
                    if self.limit > 1:
                        self.limit //= 2
                        self.runtime["sensevoice"].update(
                            batch_limit=self.limit, batch_reason="speech_reduced"
                        )
                        continue
                    self._cpu("cuda_failed")
                    outputs.append(
                        quality(tasks[0][2], "sensevoice", "cuda_failed", status="unavailable")
                    )
                    continue
                self.peak = max(self.peak, len(tasks))
                self.recognitions += len(tasks)
                self.runtime["sensevoice"].update(batch_peak=self.peak, segments=self.recognitions)
                for i, pred in pairs:
                    _, voice, begin, end, origin, speaker_id, solo = tasks[i]
                    outputs.extend(self._result(pred, voice, begin, end, origin, speaker_id, solo))
                del pending[: len(tasks)]
        except Exception:
            self.asr = None
            outputs.append(quality(pending[0][3], "sensevoice", "asr_failed", status="unavailable"))
        self.cost["speech_ms"] += (perf_counter() - start) * 1000
        return outputs

    def _result(self, pred, voice, begin, end, origin, speaker_id=None, solo=None):
        events = [
            s
            for s in pred["events"]
            if s.lower() not in {"speech", "event_unk", "event_unknown", "nospeech", "unknown", ""}
        ]
        # Laughter or music alone can trigger VAD and look like a new voice.
        # Retain the event and any caption, without attributing it to a person.
        if events and not any(s.lower() == "speech" for s in pred["events"]):
            speaker_id = None
        speaker = {"speaker_id": speaker_id} if speaker_id else {}
        result = []
        if voice and "speech.text" in self.enabled and pred["text"]:
            token_ms = [max(begin, min(end - 1, origin + round(t * 1000))) for t in pred["timestamps"]]
            result.append(
                Draft(
                    "speech.text",
                    begin,
                    dict(
                        text=pred["text"],
                        language=pred["language"],
                        final=True,
                        tokens=pred["tokens"],
                        timestamps_ms=token_ms,
                        **speaker,
                    ),
                    end,
                    "a1",
                    "sensevoice-202407",
                )
            )
        if self.enabled & {"audio.expression", "state.expression"} and (voice or events):
            label = pred["label"] if voice else "unknown"
            if label != "unknown" or events or speaker:
                result.append(
                    Draft(
                        "audio.expression",
                        begin,
                        dict(
                            label=label,
                            score=None,
                            events=events,
                            raw_label=pred["raw_label"] if voice else None,
                            **({"solo_ms": solo} if solo is not None else {}),
                            **speaker,
                        ),
                        end,
                        "a1",
                        "sensevoice-202407",
                    )
                )
            elif voice:
                result.append(
                    Draft(
                        "audio.expression",
                        begin,
                        {},
                        end,
                        "a1",
                        "sensevoice-202407",
                        status="unavailable",
                        reason="no_voice_label",
                    )
                )
        return result

    def _finish_voice(self):
        if not self.speech:
            return []
        first, last = self.first_voice, self.last_voice
        seq = self.speech
        self.speech = []
        self.first_voice = self.last_voice = None
        self.is_voice = False
        self.near.clear()
        if last - first < 125:
            return []
        if self.speakers is None or self.asr is None:
            return self._interpret(seq, True, first, last)
        start = perf_counter()
        result = []
        try:
            turns = self.speakers.turns(seq, first, last)
            if "pyannote" in self.runtime and self.speakers.segment is None:
                self.runtime["pyannote"]["reason"] = "speaker_failed"
        except SPEAKER_ERRORS:
            # The optional embedding model must not interrupt captions or voice analysis.
            self.speakers = None
            self.runtime["campplus"]["reason"] = "speaker_failed"
            result.append(quality(first, "campplus", "speaker_failed", status="unavailable"))
            turns = [(seq, first, last, None)]
        finally:
            self.cost["speaker_ms"] += (perf_counter() - start) * 1000
        for records, begin, end, speaker_id in turns:
            solo = getattr(self.speakers, "solo", {}).get(begin)
            result.extend(self._interpret(records, True, begin, end, speaker_id, solo))
        return result

    def _finish_noise(self):
        # Preserve standalone laughter/music: silence does not invoke the recognizer.
        items = self.noise
        self.noise = []
        self.nonspeech = 0
        if not items or len(items) < 8 or not self.enabled & {"audio.expression", "state.expression"}:
            return []
        return self._interpret(items, False, items[0][0], items[-1][1])

    def _block(self, block, t, end):
        result = self._flush_ready() if self.ready and t - self.ready[0][2] >= 12000 else []
        start = perf_counter()
        p = self.vad(block) if self.vad else None
        db = rms(block)
        self.near.append((p or 0) > 0.5)
        self.is_voice = (p or 0) > 0.32 if self.is_voice else sum(self.near) >= 2
        self.window.append(block)
        self.blocks += 1
        self.last_ms = end
        self.silence_ms = 0 if self.is_voice else self.silence_ms + (end - t)
        if end >= self.warm_before and "audio.vad" in self.enabled and p is not None:
            result.append(
                Draft(
                    "audio.vad",
                    t,
                    dict(speech=self.is_voice, p_speech=round(p, 6)),
                    end,
                    "a1",
                    "silero-1",
                )
            )
        if end >= self.warm_before and "audio.prosody" in self.enabled:
            f0, ratio = voiced_features(np.concatenate(self.window)) if self.is_voice else (None, None)
            measures = {"f0_hz": f0, "rms_dbfs": db, "pause_ms": self.silence_ms}
            if ratio is not None:
                measures["spectral_ratio_db"] = ratio
            result.append(
                Draft(
                    "audio.prosody",
                    t,
                    measures,
                    end,
                    "a1",
                    "prosody-1",
                )
            )
        self.cost["vad_ms"] += (perf_counter() - start) * 1000
        if self.asr is None:
            return result
        item = (t, end, block)
        if self.is_voice:
            if not self.speech:
                self.speech = list(self.pre)
                self.pre.clear()
                self.first_voice = max(t - 32, self.speech[0][0]) if self.speech else t
                self.noise.clear()
            self.last_voice = end
        if self.first_voice is not None:
            self.speech.append(item)
            pause, span = end - self.last_voice, end - self.first_voice
            # Allow a short hesitation inside a sentence. Near the limit,
            # prefer a short breath over splitting the next word in half.
            if self.synchronous:
                boundary = pause >= 448 or span >= 6400 or (span >= 4000 and pause >= 192)
            else:
                boundary = pause >= 352 or span >= 14000
            if boundary:
                result.extend(self._finish_voice())
        elif self.vad is None:
            self.noise.append(item)
            if len(self.noise) >= 200:
                result.extend(self._interpret(self.noise, True, self.noise[0][0], end))
                self.noise = []
        else:
            self.pre.append(item)
            if db is not None and db > -48:
                self.nonspeech = 0
                self.noise.append(item)
            elif self.noise:
                self.nonspeech += 1
                self.noise.append(item)
            if len(self.noise) >= 96 or self.nonspeech >= 9:
                result.extend(self._finish_noise())
        return result

    def step(self, sample):
        out = []
        for name, reason in self.warnings:
            out.append(quality(sample.ms, name, reason, status="unavailable"))
        self.warnings.clear()
        if self.next_us is None:
            self.next_us = sample.us
        drift = sample.us - self.next_us - len(self.pending) * 62.5
        if sample.gap or abs(drift) > 24000:
            out.extend(self.finish())
            self.reset()
            out.append(quality(sample.ms, "audio", "audio_gap", lag=abs(drift) / 1000))
            self.next_us = sample.us
        pcm = np.concatenate((self.pending, sample.value.astype(np.float32, copy=False)))
        index = 0
        while len(pcm) - index >= 512:
            t = round(self.next_us / 1000)
            out.extend(self._block(pcm[index : index + 512].copy(), t, t + 32))
            self.next_us += 32000
            index += 512
        self.pending = pcm[index:].copy()
        return out

    def finish(self):
        events = []
        if len(self.pending):
            t = round(self.next_us / 1000)
            events.extend(
                self._block(
                    np.pad(self.pending, (0, 512 - len(self.pending))),
                    t,
                    max(t + 1, round(self.next_us / 1000 + len(self.pending) / 16)),
                )
            )
            self.pending = np.empty(0, np.float32)
        events.extend(self._finish_voice())
        if self.vad is None and self.noise:
            events.extend(self._interpret(self.noise, True, self.noise[0][0], self.noise[-1][1]))
            self.noise = []
        else:
            events.extend(self._finish_noise())
        events.extend(self._flush_ready())
        return events
