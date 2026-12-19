"""Streaming exports. Captions and user notes are untrusted data."""

import csv
import io
import json
import os

from .contracts import Query, Payloads, ServiceError
from .settings import local_path
from .storage.store import safeid

COLUMNS = [
    "v",
    "session_id",
    "segment_id",
    "seq",
    "event_id",
    "rev",
    "topic",
    "track_id",
    "start_ms",
    "end_ms",
    "status",
    "quality",
    "reason",
    "source",
]


def flatten(item, prefix=""):
    if isinstance(item, dict):
        for k, v in item.items():
            yield from flatten(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(item, (list, tuple)):
        for i, v in enumerate(item):
            yield from flatten(v, f"{prefix}.{i}")
    else:
        yield prefix, item


def cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def lines(store, sid, q: Query, fmt):
    if fmt == "jsonl":
        for event in store.iterate(sid, q):
            yield json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        return
    if fmt != "csv" or not q.topics or len(q.topics) != 1:
        raise ServiceError("SINGLE_TOPIC", "CSV 需选择且只选择一条轨道。")
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    keys = {}
    # Discover optional extension fields without retaining the whole transcript in RAM.
    watermark = store.session(sid)["watermark_seq"]

    def page():
        bound = q.model_copy(update={"limit": 1000})
        if not bound.cursor:
            import hashlib
            from .storage.store import pack

            sig = hashlib.sha256(
                pack([sid, bound.model_dump(exclude={"cursor", "limit"})])
            ).hexdigest()[:20]
            bound = bound.model_copy(update={"cursor": store._encode([sig, watermark, -1, ""])})
        return store.iterate(sid, bound)

    for event in page():
        keys.update(dict.fromkeys(k for k, _ in flatten(event["data"])))
        if len(keys) > 12000:
            raise ServiceError("TOO_MANY_COLUMNS", "列数超过上限，请改用 JSONL。", 422)
    if not keys:
        keys = dict.fromkeys(Payloads[q.topics[0]].model_fields)
    writer.writerow([*COLUMNS, *["data." + k for k in keys]])
    yield "\ufeff" + out.getvalue()
    for event in page():
        out.seek(0)
        out.truncate()
        fields = dict(flatten(event["data"]))
        writer.writerow([cell(event.get(k)) for k in COLUMNS] + [cell(fields.get(k)) for k in keys])
        yield out.getvalue()


def write_export(store, sid, q, fmt, target, progress=None):
    dest = local_path(target)
    if fmt not in {"csv", "jsonl"} or dest.suffix.lower() != "." + fmt:
        raise ServiceError("EXTENSION", "文件扩展名与导出格式不一致。", 400)
    if dest.exists():
        raise ServiceError("EXISTS", "已有同名文件，请换一个文件名。", 409)
    if not dest.parent.is_dir():
        raise ServiceError("MISSING_DIRECTORY", "保存目录不存在。", 404)
    tmp = dest.with_name("." + safeid("export") + ".tmp")
    try:
        with tmp.open("x", encoding="utf8", newline="") as f:
            for rows, line in enumerate(lines(store, sid, q, fmt), start=0 if fmt == "csv" else 1):
                f.write(line)
                if progress and rows % 128 == 0:
                    progress(rows)
            f.flush()
            os.fsync(f.fileno())
        tmp.rename(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"bytes": dest.stat().st_size, "name": dest.name}
