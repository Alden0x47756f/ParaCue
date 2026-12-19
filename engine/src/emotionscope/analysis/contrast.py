"""On-demand local video comparison. The desktop never supplies a media path or a command."""

from __future__ import annotations

import json
import math
import re
import subprocess
import threading
from collections import deque
from pathlib import Path

from ..contracts import ServiceError
from ..settings import ROOT, local_path
from ..vision.dynamics import CHECKPOINT as DYNAMICS
from .valence import CHECKPOINT as SEGMENT

WORKER = Path(__file__).with_name("compare_media.py")
PYTHON = ROOT / "engine/.venv/Scripts/python.exe"
VERSION = "v1-at-acoustic-022-1"
ERRORS = {
    "cuda": "原片复算需要本机 CUDA。",
    "memory": "显存不足，请等当前分析结束后再试。",
    "missing": "本地声画模型或运行环境不完整。",
    "changed": "原片已变更，请重新导入。",
    "failed": "声画对照失败，请检查本地模型和选区。",
}


def available():
    return all(p.is_file() for p in (PYTHON, WORKER, SEGMENT, DYNAMICS))


def parse_output(raw):
    line = next((s for s in reversed(raw.splitlines()) if s.startswith(b"ES_COMPARE ")), None)
    try:
        if not line or len(line) > 12000:
            raise ValueError
        r = json.loads(line[len(b"ES_COMPARE ") :])
        if r.get("error"):
            raise ServiceError("COMPARISON_FAILED", ERRORS.get(r["error"], ERRORS["failed"]), 409)
        if r.get("route") == "empty":
            raise ServiceError("EMPTY", "选区内缺少连续人脸和有效语音，请换一段。", 422)
        flags = r["available"]
        if len(flags) != 3 or any(type(v) is not bool for v in flags) or not any(flags):
            raise ValueError
        v, a, t = flags

        def validate_score(row):
            scores = row["scores"]
            if (
                len(scores) != 3
                or any(
                    type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= 1
                    for x in scores
                )
                or abs(sum(scores) - 1) > 0.00001
            ):
                raise ValueError
            return list(scores)

        parts = {
            k: validate_score(r["branches"][k])
            for k, use in zip(("V", "A", "T", "AT"), (v, a, t, a and t), strict=True)
            if use
        }
        base, rule = validate_score(r["baseline"]), validate_score(r["dynamic"])
        w = r["voice_text_share"]
        cue = r["negative_cue"]
        known = r.get("tone_known")
        if (
            r["rule"] != "acoustic"
            or type(cue) is not bool
            or (v and type(r["smile"]) is not bool)
            or (known is not None and type(known) is not bool)
            or (cue and known is False)
        ):
            raise ValueError
        if all(flags):
            face, words = parts["V"], parts["AT"]

            def top(values):
                return values.index(max(values))

            want = 0.72 if top(face) != top(words) and top(words) == 0 and cue else 0.5
            if w != want:
                raise ValueError
            for pick, weight in ((base, 0.5), (rule, w)):
                if any(
                    abs(pick[i] - ((1 - weight) * face[i] + weight * words[i])) > 1e-8 for i in range(3)
                ):
                    raise ValueError
        elif w is not None or base != rule:
            raise ValueError
        # A closed set of fields. Never persist an ASR string, the source path or stderr.
        return {
            "baseline": base,
            "adjusted": rule,
            "branches": parts,
            "voice_share": w,
            "smile": r["smile"] if v else None,
            "cue": cue,
            **({"tone_known": known} if known is not None else {}),
            "visual": r["visual"]
            if r["visual"] in ("ok", "multiple", "short", "fragmented")
            else "absent",
        }
    except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        raise ServiceError("COMPARISON_FAILED", ERRORS["failed"], 409) from exc


def bounds(store, info, segment):
    span = info["request"]["range"]
    low = span["from_ms"]
    length = info.get("duration_ms") or info["progress_ms"]
    high = min(span.get("to_ms") or length, length)
    if played := info.get("played_segments"):
        window = played.get(str(segment))
        if not window:
            raise ServiceError("RANGE", "该连续段暂无已播记录。", 422)
        return max(low, window[0]), min(high, window[1])
    if info["segment_id"]:
        with store.lock:
            row = store.db.execute(
                "SELECT min(t),max(max(u,t+1)) FROM journal WHERE sid=? AND seg=? AND topic IN "
                "('audio.vad','audio.prosody','audio.expression','face.box','face.expression')",
                (info["id"], segment),
            ).fetchone()
        if row[0] is None:
            raise ServiceError("RANGE", "这段没有可用的时间范围。", 422)
        low, high = max(low, row[0]), min(high, row[1])
    return low, high


def last(store, info):
    sid = info["id"]
    # Reading one selection must not deserialize every text report in a long session.
    with store.lock:
        row = store.db.execute(
            "SELECT body FROM reports WHERE sid=? AND kind='contrast' AND stamp=0 "
            "UNION ALL SELECT body FROM ephemeral_reports WHERE sid=? AND kind='contrast' AND stamp=0",
            (sid, sid),
        ).fetchone()
    if row:
        body = json.loads(row[0])
        if body.get("version") == VERSION and body.get("fingerprint") == info.get("fingerprint"):
            return {k: v for k, v in body.items() if k != "fingerprint"}
    return None


class Comparison:
    """A single short-lived process. Each request owns its cancellation token."""

    def __init__(self):
        self.lock = threading.RLock()
        self.cancelled = deque(maxlen=32)
        self.active = None
        self.closed = False

    def cancel(self, sid=None, ticket=None):
        with self.lock:
            if sid is None:
                self.closed = True
            if ticket:
                self.cancelled.append((sid, ticket))
            if self.active:
                key, proc = self.active
                if sid is None or (key[0] == sid and (ticket is None or (sid, ticket) == key)):
                    self.cancelled.append(key)
                    if proc.poll() is None:
                        proc.kill()
        return True

    def run(self, key, spec):
        with self.lock:
            if self.closed or key in self.cancelled:
                raise ServiceError("CANCELLED", "已取消声画对照。", 409)
            if self.active:
                raise ServiceError("BUSY", "另一段声画正在对照。", 409)
            try:
                child = subprocess.Popen(
                    [str(PYTHON), "-I", "-B", "-X", "utf8", str(WORKER)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    cwd=ROOT,
                )
            except OSError as exc:
                raise ServiceError("COMPARISON_FAILED", ERRORS["missing"], 409) from exc
            self.active = (key, child)
        try:
            raw, _ = child.communicate(json.dumps(spec).encode("ascii"), timeout=150)
            with self.lock:
                if key in self.cancelled or self.closed:
                    raise ServiceError("CANCELLED", "已取消声画对照。", 409)
            if child.returncode:
                raise ServiceError("COMPARISON_FAILED", ERRORS["failed"], 409)
            return parse_output(raw)
        except subprocess.TimeoutExpired as exc:
            raise ServiceError("TIMEOUT", "声画对照超时，请缩短选区。", 408) from exc
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
            with self.lock:
                self.active = None

    def call(self, svc, params):
        sid, action = params.get("id"), params.get("action")
        if not isinstance(sid, str) or not sid:
            raise ServiceError("SESSION", "请选择视频会话。")
        ticket = params.get("ticket")
        if action in ("run", "cancel") and (
            not isinstance(ticket, str) or not re.fullmatch(r"[\w-]{8,80}", ticket)
        ):
            raise ServiceError("REQUEST", "无效的任务编号。")
        if action == "cancel":
            return self.cancel(sid, ticket)
        if action == "signals":
            from .alignment import compare

            return compare(svc.store, sid, params)
        if action not in ("last", "run"):
            raise ServiceError("REQUEST", "无效的声画操作。")
        store = svc.store
        info = store.session(sid)
        req = info["request"]
        if (
            info["kind"] != "video"
            or not info.get("asset_id")
            or not {"audio", "visual"}.issubset(req["channels"])
        ):
            raise ServiceError("SOURCE", "需要同时选择画面和声音的视频会话。", 422)
        cached = last(store, info)
        if action == "last":
            return cached
        seg, lo, hi = (params.get(k) for k in ("segment", "from_ms", "to_ms"))
        if any(type(n) is not int for n in (lo, hi, seg)) or not 0 <= seg <= info["segment_id"]:
            raise ServiceError("RANGE", "选区无效。", 422)
        start, end = bounds(store, info, seg)
        if not start <= lo < hi <= end or not 500 <= hi - lo <= 30000:
            raise ServiceError("RANGE", "请在当前片段内选择 0.5 到 30 秒。", 422)
        track = req["source"].get("audio_track", 0)
        selectors = {"segment": seg, "from_ms": lo, "to_ms": hi, "track": track, "version": VERSION}
        if cached and all(cached.get(k) == v for k, v in selectors.items()):
            return cached
        if not available():
            raise ServiceError("COMPARISON_FAILED", ERRORS["missing"], 409)
        asset = store.asset(info["asset_id"])
        if not asset.get("path"):
            raise ServiceError("EXPIRED", "原片已清理，请重新关联。", 404)
        svc.verify(asset)
        if track < 0 or track >= len(asset["audio_tracks"]):
            raise ServiceError("TRACK_MISSING", "原音轨不可用。", 422)
        if info.get("fingerprint") != asset["fingerprint"]:
            raise ServiceError("FILE_CHANGED", ERRORS["changed"], 409)
        key = (sid, ticket)
        result = self.run(
            key,
            {
                "path": str(local_path(asset["path"])),
                "fingerprint": asset["fingerprint"],
                "track": track,
                "from_ms": lo,
                "to_ms": hi,
            },
        )
        response = {**selectors, **result}
        with self.lock:
            if key in self.cancelled or self.closed:
                raise ServiceError("CANCELLED", "已取消声画对照。", 409)
            store.save_report(sid, "contrast", dict(**response, fingerprint=asset["fingerprint"]))
        return response
