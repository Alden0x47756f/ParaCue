"""One explicit desktop opt-in, two bounded workers, and one final cross-window review."""

from __future__ import annotations

import json
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from .contracts import Query, ServiceError
from .review import GUIDE, SELECTION, TOPICS, clip_posture, parse_review, reduce_rows

LOCAL = (
    GUIDE
    + """
只解释当前窗口。只选这一段新出现、值得回放的一处变化。前一段延续过来的台词只作上下文。没有新线索就留空。
跳过时只返回 {"summary":"","moments":[]}。
入选时 summary 用一句话点出你读出的情绪或态度，observation 给最有说服力的一条依据，各约 30 字，避免重复。
返回 {"summary":"一句解读","moments":[{"id":1,"observation":"一句依据"}]}。"""
)
GLOBAL = (
    GUIDE
    + """
这是整体核对。通读前后文，独立重选真正改变对话走向或情绪的瞬间。特别留意单看一段容易漏掉的铺垫、改口和前后反差。
previous 和 observation 是分段初判和依据，优先重读台词和声画线索。没有初判的时段同样可以入选。clue 是压缩线索，missing 表示资料缺失。直接写最终解读，合并重复，不逐段点评。"""
    + "segment 不同或时间不连续表示中间有跳转，分别解读，不补写缺失信息。"
    + SELECTION
)


def window(store, sid, low, high, begin, end, segment=0):
    # A final utterance can straddle 5 s/10 s boundaries. Never include a word
    # from outside the authorized *session* range, even in an edge window.
    query = Query(from_ms=begin, to_ms=end, segment_id=segment, topics=TOPICS, limit=1000)
    rows = (
        clip_posture(r, begin, end) if r["topic"] == "body.action" else r
        for r in store.iterate(sid, query, workbench=True)
        if r["status"] == "ok"
        and (r["topic"] == "body.action" or low <= r["start_ms"] <= r["end_ms"] <= high)
        and (r["start_ms"] >= begin or r["topic"] in ("speech.text", "audio.expression", "body.action"))
    )
    data = reduce_rows(rows)
    return dict(id=1, from_ms=begin, to_ms=end, **data) if data else None


def encode(points):
    return json.dumps(points, ensure_ascii=False, separators=(",", ":"))


def compact_clue(point):
    """Retain context for a quiet interval if the full evidence exceeds the budget."""
    lines = [s["text"] for s in point.get("speech", [])]
    if lines:
        return " / ".join(lines)[:240]
    return encode({k: v for k, v in point.items() if k not in ("id", "from_ms", "to_ms")})[:240]


def overview_input(parts, evidence=None):
    """Keep an ordered trace of every interval within the disposable transport budget."""
    if evidence:
        points = []
        for i, row in enumerate(parts, 1):
            point = dict(
                evidence.get(row["from_ms"], {}), id=i, from_ms=row["from_ms"], to_ms=row["to_ms"]
            )
            if "segment" in row:
                point["segment"] = row["segment"]
            if row.get("summary"):
                point.update(
                    previous=row["summary"][:320], observation=row.get("observation", "")[:240]
                )
            elif not row.get("quiet"):
                point["missing"] = True
            points.append(point)
        if len(encode(points).encode()) <= 150_000:
            return points, False
    for width in (240, 100, 40, 16):
        points = []
        for i, row in enumerate(parts, 1):
            point = {"id": i, "from_ms": row["from_ms"], "to_ms": row["to_ms"]}
            if "segment" in row:
                point["segment"] = row["segment"]
            if row.get("summary"):
                point["previous"] = row["summary"][:width]
            elif row.get("quiet"):
                point["clue"] = row["clue"][:width]
            else:
                point["missing"] = True
            if width >= 100 and row.get("observation"):
                point["observation"] = row["observation"][:width]
            points.append(point)
        if len(encode(points).encode()) <= 150_000:
            return points, True
    # Long programs: retain each summary in chronological groups. Bound by
    # characters as well as bytes so very long UTF-8 inputs cannot overflow.
    points = []
    stride = max(2, (len(parts) + 399) // 400)
    width = max(1, 22500 // len(parts))
    offset = 0
    while offset < len(parts):
        group = parts[offset : offset + stride]
        for i in range(1, len(group)):
            if (
                group[i].get("segment") != group[0].get("segment")
                or group[i]["from_ms"] != group[i - 1]["to_ms"]
            ):
                group = group[:i]
                break
        offset += len(group)
        text = " / ".join((r.get("summary") or r.get("clue") or "缺失")[:width] for r in group)
        if len(text) > 94:
            text = text[:46] + "…" + text[-46:]
        points.append(
            {
                "id": len(points) + 1,
                "from_ms": group[0]["from_ms"],
                "to_ms": group[-1]["to_ms"],
                "previous": text,
                **({"segment": group[0]["segment"]} if "segment" in group[0] else {}),
            }
        )
    if len(encode(points).encode()) > 150_000:
        raise ServiceError("RANGE", "回放片段过多，已保留分段结果，未发送整体核对。")
    return points, True


class Run:
    def __init__(self, store, sid, interval, record, workers):
        self.store, self.sid = store, sid
        self.record, self.workers = record, workers
        self.step = interval * 1000
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="emotion-windows", daemon=True)
        info = store.session(sid)
        span = info["request"]["range"]
        self.low = span["from_ms"]
        self.high = span["to_ms"] or info["duration_ms"]
        self.live = info["request"]["mode"] == "live" and info["request"].get("follow_player")
        if (
            info["request"]["source"]["kind"] != "asset"
            or (not self.live and info["request"]["mode"] != "batch")
            or info["kind"] == "image"
            or (not self.live and info["segment_id"] != 0)
            or self.high <= self.low
            or info["status"] in ("failed", "cancelled")
        ):
            raise ServiceError("RANGE", "分段分析需要单个音视频文件和有效的时间范围。")
        self.parts = {}
        self.assigned = {}
        self.cursors = {}
        self.evidence = {}
        self.evidence_bytes = 0
        self.state = {
            "state": "waiting",
            "model": record["model"],
            "interval": interval,
            "total": (self.high - self.low + self.step - 1) // self.step,
            "done": 0,
            "failed": 0,
            "skipped": 0,
        }

    def update(self, **changes):
        self.state.update(changes)
        self.store.update(self.sid, model_run=dict(self.state))

    def cancel(self):
        self.stop.set()
        for worker in self.workers:
            worker.cancel()

    def eligible(self, info, complete):
        # Every window must fit in one committed continuous segment. Seeking
        # past a gap never authorizes it. Replaying a window cannot resend it.
        spans = info.get("played_segments", {}) if self.live else {"0": (self.low, self.high)}
        for key, (low, high) in spans.items():
            segment = int(key)
            low, high = max(self.low, low), min(self.high, high)
            ready = high
            if not complete and segment == info["segment_id"]:
                ready = min(high, info.get("ready_ms", low))
            first = self.low + ((low - self.low + self.step - 1) // self.step) * self.step
            start = self.cursors.get(segment, first)
            while start < ready:
                end = min(start + self.step, self.high)
                if end > ready or (end == self.high and not complete):
                    break
                self.cursors[segment] = end
                if start not in self.assigned:
                    self.assigned[start] = segment
                    yield start, end, segment, low, high
                start = end

    def local(self, worker, start, end, segment, low, high):
        point = window(self.store, self.sid, low, high, start, end, segment)
        if not point:
            return {"skipped": True}
        if self.stop.is_set():
            raise ServiceError("CANCELLED", "已停止分段分析。")
        result = parse_review(worker._send(self.record, LOCAL, encode([point])), [point])
        if not result["moments"]:
            return {"quiet": True, "clue": compact_clue(point), "_source": point}
        return dict(summary=result["summary"], _source=point, **result["moments"][0])

    def collect(self, future, start, end):
        try:
            result = future.result()
        except ServiceError as exc:
            if (
                exc.error["code"] in {"CANCELLED", "PROFILE", "CLOUD", "WORKER"}
                and not exc.error["retryable"]
            ):
                raise
            result = {"error": exc.error["message"]}
        # Keep temporary evidence only while a single final request could fit.
        point = result.pop("_source", None)
        if point and self.evidence_bytes <= 150_000:
            self.evidence_bytes += len(encode(point).encode())
            if self.evidence_bytes > 150_000:
                self.evidence.clear()
            else:
                self.evidence[start] = point
        row = dict(result, from_ms=start, to_ms=end)
        if self.live:
            row["segment"] = self.assigned[start]
        # Use ordinal stamps so a late first answer still reaches the GUI.
        # A quiet window counts as processed. Its context is for the final pass only.
        if not row.get("quiet"):
            self.store.save_report(self.sid, "interval", row, len(self.parts) + 1)
        self.parts[start] = row
        self.update(
            state="running",
            done=len(self.parts),
            failed=self.state["failed"] + int("error" in row),
            skipped=self.state["skipped"] + int("skipped" in row),
        )

    def process(self, executor):
        idle = list(self.workers)
        pending = {}
        while not self.stop.is_set():
            info = self.store.session(self.sid)
            complete = info["status"] == "completed" and info["progress_ms"] >= self.high
            if info["status"] in ("failed", "cancelled") or (
                info["status"] == "completed" and not complete
            ):
                self.cancel()
                return
            available = self.eligible(info, complete)
            while idle and info["status"] != "paused" and not self.stop.is_set():
                section = next(available, None)
                if section is None:
                    break
                worker = idle.pop()
                start, end, *_ = section
                future = executor.submit(self.local, worker, *section)
                pending[future] = (worker, start, end)
            if pending:
                finished, _ = wait(pending, timeout=0.18, return_when=FIRST_COMPLETED)
                for f in finished:
                    if self.stop.is_set():
                        return
                    worker, a, b = pending.pop(f)
                    idle.append(worker)
                    self.collect(f, a, b)
                continue
            if complete:
                break
            self.stop.wait(0.15)
        if self.stop.is_set():
            return
        if self.live:
            missing = self.state["total"] - len(self.parts)
            self.update(done=self.state["total"], skipped=self.state["skipped"] + missing)
        if not any(p.get("summary") or p.get("quiet") for p in self.parts.values()):
            raise ServiceError("EMPTY", "没有可用的分段结果，未发送整体核对。")
        points, compact = overview_input([self.parts[k] for k in sorted(self.parts)], self.evidence)
        self.update(state="checking", compact=compact)
        if self.stop.is_set():
            return
        answer = self.workers[0]._send(self.record, GLOBAL, encode(points))
        report = parse_review(answer, [p for p in points if not p.get("missing")])
        if self.live:
            for moment in report["moments"]:
                moment["segment"] = self.assigned[moment["from_ms"]]
        if not self.stop.is_set():
            self.store.save_report(
                self.sid,
                "global",
                dict(report, model=self.record["model"], from_ms=self.low, to_ms=self.high, segment=0),
                len(self.parts) + 1,
            )

    def run(self):
        error = None
        try:
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="emotion-call") as executor:
                try:
                    self.process(executor)
                except Exception:
                    for worker in self.workers:
                        worker.cancel()
                    raise
        except ServiceError as exc:
            error = exc.error["message"]
        except Exception:  # noqa: BLE001 - Final thread boundary. Keep transport payloads out of history.
            error = "分段分析中断，已返回的结果仍可查看。"
        finally:
            self.record = None
            self.parts.clear()
            self.evidence.clear()
        try:
            if self.stop.is_set():
                self.update(state="stopped")
            elif error:
                self.update(state="failed", error=error)
            else:
                self.update(state="completed")
        except ServiceError:
            pass  # Session was deleted while the last worker was closing.
