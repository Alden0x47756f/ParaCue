"""Regenerate missing captions locally without rewriting a session's other events."""

from __future__ import annotations

import threading
import time

from ..contracts import Query, ServiceError, SessionRequest
from ..sources.file import decode


class Repair:
    def __init__(self, svc, info, segment):
        self.svc, self.sid = svc, info["id"]
        self.asset = svc.store.asset(info["asset_id"])
        svc.verify(self.asset)
        self.req = SessionRequest.model_validate(info["request"])
        if "audio" not in self.asset["channels"] or "audio" not in self.req.channels:
            raise ServiceError("NO_AUDIO", "此会话没有可用音轨。", 409)
        if type(segment) is not int or not 0 <= segment <= info["segment_id"]:
            raise ServiceError("RANGE", "请选择有效的片段。")
        self.segment = segment
        if svc.store.events(self.sid, Query(segment_id=segment, topics=["speech.text"], limit=1))[
            "data"
        ]:
            raise ServiceError("HAS_TEXT", "该片段已有字幕，请检查选区或发言人筛选。", 409)
        self.low = self.req.range.from_ms
        self.high = min(self.req.range.to_ms or self.asset["duration_ms"], self.asset["duration_ms"])
        if self.req.mode == "live" or info["status"] != "completed" or info["progress_ms"] < self.high:
            # For legacy seek-created segments only transcribe their actual acoustic coverage.
            with svc.store.lock:
                row = svc.store.db.execute(
                    "SELECT min(t),max(u) FROM journal WHERE sid=? AND seg=? AND topic IN "
                    "('audio.vad','audio.prosody','audio.expression')",
                    (self.sid, segment),
                ).fetchone()
            if row[0] is None:
                raise ServiceError("EMPTY", "该片段没有已分析的声音区间。", 409)
            self.low, self.high = max(self.low, row[0]), min(self.high, row[1])
        if self.high <= self.low:
            raise ServiceError("EMPTY", "该片段的音轨为空。", 409)
        self.cancelled = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="restore-captions")

    def run(self):
        pool = None
        store = self.svc.store
        problem = None
        try:
            from ..vision.models import Pool
            from .pipeline import Audio

            pool = Pool(self.svc.registry)
            pool.prepare(self.req)
            audio = Audio(
                pool, self.req.model_copy(update={"modules": ["speech.text"]}), self.high - self.low
            )
            if not audio.asr:
                raise ServiceError("ASR", "本地转写模型不可用，请检查模型设置。")
            voices = {
                (r["start_ms"], r["end_ms"]): r["data"].get("speaker_id")
                for r in store.iterate(
                    self.sid, Query(segment_id=self.segment, topics=["audio.expression"])
                )
            }
            rows = []
            last = time.monotonic()
            track = getattr(self.req.source, "audio_track", 0)
            for sample in decode(
                self.asset["path"], self.asset, ["audio"], track=track, start=self.low, end=self.high
            ):
                if self.cancelled.is_set():
                    return
                rows.extend(d for d in audio.step(sample) if d.topic == "speech.text")
                if time.monotonic() - last > 0.45:
                    store.update(
                        self.sid,
                        repair_progress=min(0.99, (sample.ms - self.low) / (self.high - self.low)),
                    )
                    last = time.monotonic()
            rows.extend(d for d in audio.finish() if d.topic == "speech.text")
            if self.cancelled.is_set():
                return
            if not audio.asr:
                raise ServiceError("ASR", "本地转写中断，原记录未改变。")
            if not rows:
                raise ServiceError("EMPTY", "未识别出可转写的语音，请核对所选音轨。")
            for draft in rows:
                # A newly clustered voice must not inherit a user's old name.
                draft.data.pop("speaker_id", None)
                if original := voices.get((draft.start, draft.end)):
                    draft.data["speaker_id"] = original
            if "speech.text" not in self.req.modules:
                self.req.modules.append("speech.text")
            self.req.retention.transcript = self.req.retention.signals
            store.append(
                self.sid,
                rows,
                self.segment,
                self.req.retention,
                {"request": self.req.model_dump(), "modules": self.req.modules, "repair_progress": 1},
                True,
            )
        except ServiceError as exc:
            problem = exc.error["message"]
        except Exception:  # noqa: BLE001 - Final thread boundary. Never publish a media path or raw transcript.
            problem = "本地补转写失败，请检查音轨、模型与磁盘空间。"
        finally:
            with self.svc.lock:
                self.svc.repairs.pop(self.sid, None)
                store.update(self.sid, repairing=False, repair_error=problem)
            if pool is not None:
                pool.release()
