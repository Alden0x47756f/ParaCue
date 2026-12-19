from __future__ import annotations
import json
import os
import struct
import zlib

import numpy as np
from pathlib import Path

from ..contracts import ServiceError


def pack(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


INDEX_COLUMNS = {
    "session_id",
    "segment_id",
    "seq",
    "event_id",
    "topic",
    "rev",
    "track_id",
    "start_ms",
    "end_ms",
    "v",
}
MESH_MAGIC = b"M1"


def encode_event(row):
    # Generated landmarks already use five decimal places. Only encode losslessly
    # representable frames here. External layouts, extras and historical JSON stay valid.
    if (
        row.topic == "face.mesh"
        and row.status == "ok"
        and row.data.keys() == {"points", "layout"}
        and row.data["layout"] == "mediapipe-478"
        and len(row.data["points"]) == 478
    ):
        points = np.asarray(row.data["points"], dtype=np.float64)
        fixed = np.rint(points * 100000)
        if (
            points.shape == (478, 3)
            and np.max(np.abs(fixed)) < 2**31
            and np.array_equal(fixed / 100000, points)
        ):
            header = pack(row.model_dump(exclude=INDEX_COLUMNS | {"data"}))
            return MESH_MAGIC + struct.pack("<I", len(header)) + header + fixed.astype("<i4").tobytes()
    return pack(row.model_dump(exclude=INDEX_COLUMNS))


def unpack(raw):
    if raw[:2] != MESH_MAGIC:
        return json.loads(raw)
    offset = len(raw) - 478 * 3 * 4
    if offset < 6 or struct.unpack_from("<I", raw, 2)[0] != offset - 6:
        raise ServiceError("BLOCK_CORRUPT", "人脸网格数据不完整，请重新分析。", 409)
    row = json.loads(raw[6:offset])
    pts = np.frombuffer(raw, dtype="<i4", offset=offset).reshape(478, 3)
    row["data"] = {"points": (pts / 100000).tolist(), "layout": "mediapipe-478"}
    return row


class Chunks:
    """Append-only, checksum-protected blocks. SQL references are committed after the data flush."""

    def __init__(self, root: Path):
        self.root = root / "blocks"
        self.root.mkdir(exist_ok=True)
        self.pending = {}
        self.readers = {}

    def path(self, sid, seg):
        if not sid.replace("_", "").isalnum():
            raise ValueError("Invalid session ID")
        return self.root / f"{sid}.{int(seg)}.esb"

    def append(self, sid, seg, payload):
        p = self.path(sid, seg)
        if p not in self.pending:
            self.pending[p] = p.open("ab")
        f = self.pending[p]
        off = f.tell()
        compressed = zlib.compress(payload, 1)
        f.write(compressed)
        return b"B" + struct.pack("<IQII", seg, off, len(compressed), zlib.crc32(compressed))

    def flush(self, durable=False):
        for fp in self.pending.values():
            fp.flush()
            if durable:
                os.fsync(fp.fileno())

    def read(self, sid, ref):
        if ref[:1] == b"B":
            seg, off, size, crc = struct.unpack("<IQII", ref[1:])
            path = self.path(sid, seg)
            if path not in self.readers:
                if len(self.readers) >= 16:
                    self.readers.pop(next(iter(self.readers))).close()
                self.readers[path] = path.open("rb")
            f = self.readers[path]
            f.seek(off)
            data = f.read(size)
            if len(data) != size or zlib.crc32(data) != crc:
                raise ServiceError("BLOCK_CORRUPT", "历史数据块校验失败，请重新分析。", 409)
            return unpack(zlib.decompress(data))
        if ref[:1] == b"Z":
            return unpack(zlib.decompress(ref[1:]))
        return unpack(ref)

    def close(self, sid=None):
        for table in (self.pending, self.readers):
            for key in list(table):
                if not sid or key.name.startswith(sid + "."):
                    table.pop(key).close()

    def remove(self, sid):
        self.close(sid)
        for path in self.root.glob(sid + ".*.esb"):
            path.unlink(missing_ok=True)
