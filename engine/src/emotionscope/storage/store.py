"""Session journal with stable point-in-time cursors, sequence replay and volatile private fields."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
import zlib
from pathlib import Path

from ..contracts import ServiceError, SignalEvent, Query, snapshot, Retention
from .chunks import Chunks, encode_event, pack, MESH_MAGIC

TABLE = """(
    sid TEXT NOT NULL, seq INTEGER NOT NULL, seg INTEGER NOT NULL, eid TEXT NOT NULL,
    rev INTEGER NOT NULL, topic TEXT NOT NULL, track TEXT, t INTEGER NOT NULL, u INTEGER NOT NULL,
    payload BLOB NOT NULL, PRIMARY KEY(sid,seq), UNIQUE(sid,eid,rev)
) WITHOUT ROWID"""

DDL = f"""
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA busy_timeout=4000;
PRAGMA temp_store=MEMORY;
PRAGMA secure_delete=ON;
CREATE TABLE IF NOT EXISTS sessions(sid TEXT PRIMARY KEY, created INTEGER, info TEXT, seq INTEGER DEFAULT 0, expired INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS chronological ON sessions(created);
CREATE TABLE IF NOT EXISTS assets(aid TEXT PRIMARY KEY, body TEXT);
CREATE TABLE IF NOT EXISTS web_sources(aid TEXT PRIMARY KEY, sealed BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS requests(scope TEXT, key TEXT, checksum TEXT, sid TEXT, PRIMARY KEY(scope,key));
CREATE TABLE IF NOT EXISTS spans(sid TEXT PRIMARY KEY, duration INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reports(sid TEXT, kind TEXT, stamp INTEGER, body BLOB, PRIMARY KEY(sid,kind,stamp));
CREATE TEMP TABLE ephemeral_reports AS SELECT * FROM reports WHERE 0;
CREATE TABLE IF NOT EXISTS events {TABLE};
CREATE INDEX IF NOT EXISTS evtime ON events(sid,t,eid);
CREATE INDEX IF NOT EXISTS evtopic ON events(sid,topic,t,eid);
CREATE INDEX IF NOT EXISTS evsegment ON events(sid,seg,topic,t);
CREATE TEMP TABLE transient {TABLE};
CREATE INDEX temp.tmp_time ON transient(sid,t,eid);
CREATE TEMP VIEW journal AS SELECT * FROM events UNION ALL SELECT * FROM transient;
"""


def safeid(prefix):
    return prefix + "_" + secrets.token_hex(10)


def now_ms():
    return int(time.time() * 1000)


class Store:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(root / "history.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(DDL)
        # The planner may select (sid,seq) for correlated revision lookups. Pin the
        # unique event index, otherwise committing N samples degenerates to O(N²).
        branches = []
        for table in ("events", "transient"):
            index = next(
                r["name"] for r in self.db.execute(f"PRAGMA index_list({table})") if r["origin"] == "u"
            )
            branches.append(f'SELECT sid,eid,rev,seq FROM {table} INDEXED BY "{index}"')
        self.db.execute("CREATE TEMP VIEW revisions AS " + " UNION ALL ".join(branches))
        self.key = secrets.token_bytes(32)
        self.chunks = Chunks(root)
        self.expire_at = {}
        self.view_lock = threading.RLock()
        self.projection = None
        self.legacy_readings = None
        self._closed = False
        with self.db:
            # Volatile mesh/subtitle rows are deliberately gone after restart.
            self.db.execute("UPDATE sessions SET expired=seq WHERE seq>0 AND expired<seq")
            self.db.execute(
                "INSERT OR IGNORE INTO spans SELECT sid,coalesce((SELECT max(u-t) FROM events e WHERE e.sid=s.sid),0) FROM sessions s WHERE NOT EXISTS (SELECT 1 FROM spans p WHERE p.sid=s.sid)"
            )
            for record in self.list_sessions(limit=0):
                if not record["request"]["retention"]["signals"]:
                    self.delete(record["id"])

    def close(self):
        with self.lock:
            if self._closed:
                return
            for s in self.list_sessions(limit=0):
                if not s["request"]["retention"]["signals"]:
                    self.delete(s["id"])
            self.projection = None
            self.legacy_readings = None
            self.chunks.close()
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self.db.close()
            self._closed = True

    def _portable(self, asset):
        # Keep imported files absolute. Only the application's own files travel
        # with the portable directory.
        record = asset.copy()
        if record.get("archived") and record.get("path"):
            record["path"] = "$library/" + Path(record["path"]).name
        cache = (self.root / "cache").resolve()
        for key in ("path", "preview"):
            if not record.get(key) or (key == "path" and not record.get("cache")):
                continue
            p = Path(record[key]).resolve()
            if cache in p.parents:
                record[key] = "$cache/" + p.relative_to(cache).as_posix()
        return record

    def _asset_record(self, raw):
        record = json.loads(raw)
        if record.get("archived") and (record.get("path") or "").startswith("$library/"):
            library = (self.root / "library").resolve()
            name = record["path"][9:]
            item = (library / name).resolve()
            if (
                library.parent != self.root.resolve()
                or item.parent != library
                or item.name != name
                or item.stem != record["asset_id"]
            ):
                raise ServiceError("ARCHIVE_PATH", "会话素材路径无效。", 409)
            record["path"] = str(item)
        for key in ("path", "preview"):
            value = record.get(key)
            if not value or not value.startswith("$cache/"):
                continue
            cache = (self.root / "cache").resolve()
            item = (cache / value[7:]).resolve()
            if cache.parent != self.root.resolve() or cache not in item.parents:
                raise ServiceError("CACHE_PATH", "缓存路径无效，请重新导入。", 409)
            record[key] = str(item)
        return record

    def put_asset(self, asset, *, web_source=None):
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO assets VALUES (?,?)",
                (asset["asset_id"], pack(self._portable(asset))),
            )
            if web_source is not None:
                self.db.execute(
                    "INSERT OR REPLACE INTO web_sources VALUES (?,?)",
                    (asset["asset_id"], web_source),
                )
            elif asset.get("origin") != "web":
                self.db.execute("DELETE FROM web_sources WHERE aid=?", (asset["asset_id"],))

    def web_source(self, aid):
        with self.lock:
            row = self.db.execute("SELECT sealed FROM web_sources WHERE aid=?", (aid,)).fetchone()
            return row[0] if row else None

    def asset(self, aid):
        with self.lock:
            row = self.db.execute("SELECT body FROM assets WHERE aid=?", (aid,)).fetchone()
            if not row:
                raise ServiceError("ASSET_MISSING", "素材不存在，请重新导入。", 404)
            return self._asset_record(row[0])

    def assets(self):
        with self.lock:
            return [self._asset_record(r[0]) for r in self.db.execute("SELECT body FROM assets")]

    def forget_asset(self, aid):
        with self.lock, self.db:
            self.db.execute("DELETE FROM web_sources WHERE aid=?", (aid,))
            self.db.execute("DELETE FROM assets WHERE aid=?", (aid,))

    def create(self, info, idempotency=None):
        with self.lock, self.db:
            if idempotency:
                scope, key, digest = idempotency
                self.db.execute(
                    "INSERT INTO requests VALUES (?,?,?,?)", (scope, key, digest, info["id"])
                )
            self.db.execute(
                "INSERT INTO sessions(sid,created,info) VALUES (?,?,?)",
                (info["id"], info["created_ms"], pack(info)),
            )
            self.db.execute("INSERT INTO spans VALUES (?,0)", (info["id"],))

    def idempotent(self, scope, key, digest):
        with self.lock:
            row = self.db.execute(
                "SELECT checksum,sid FROM requests WHERE scope=? AND key=?", (scope, key)
            ).fetchone()
            if not row:
                return None
            if not hmac.compare_digest(row["checksum"], digest):
                raise ServiceError("KEY_REUSED", "同一请求编号已用于其他参数。", 409)
            return self.session(row["sid"])

    def session(self, sid):
        with self.lock:
            row = self.db.execute("SELECT info,seq FROM sessions WHERE sid=?", (sid,)).fetchone()
            if not row:
                raise ServiceError("SESSION_MISSING", "找不到此会话。", 404)
            return {**json.loads(row["info"]), "watermark_seq": row["seq"]}

    def update(self, sid, **changes):
        with self.lock, self.db:
            info = self.session(sid)
            info.update(changes)
            self.db.execute("UPDATE sessions SET info=? WHERE sid=?", (pack(info), sid))
            return info

    def rename_speaker(self, sid, speaker_id, name):
        # Labels belong to this session, not the media, event payload or a global voice profile.
        with self.lock:
            record = self.session(sid)
            names = dict(record.get("speaker_names", {}))
            if name:
                names[speaker_id] = name
            else:
                names.pop(speaker_id, None)
            self.update(sid, speaker_names=names)
            return names

    def list_sessions(self, limit=100, offset=0, status=None):
        with self.lock:
            if not status:
                rows = self.db.execute(
                    "SELECT info,seq FROM sessions ORDER BY created DESC,rowid DESC LIMIT ? OFFSET ?",
                    (limit or -1, offset),
                )
                offset = 0
            else:
                rows = self.db.execute("SELECT info,seq FROM sessions ORDER BY created DESC,rowid DESC")
            result = []
            for row in rows:
                info = json.loads(row["info"])
                if status and info["status"] != status:
                    continue
                if offset > 0:
                    offset -= 1
                    continue
                info["watermark_seq"] = row["seq"]
                result.append(info)
                if limit and len(result) >= limit:
                    break
            return result

    def delete(self, sid):
        with self.lock, self.db:
            self.session(sid)
            for table in (
                "sessions",
                "events",
                "transient",
                "requests",
                "spans",
                "reports",
                "ephemeral_reports",
            ):
                self.db.execute(f"DELETE FROM {table} WHERE sid=?", (sid,))
            self.chunks.remove(sid)
            self.expire_at.pop(sid, None)
            if self.projection is not None and self.projection.sid == sid:
                self.projection = None
            if self.legacy_readings and self.legacy_readings[0] == sid:
                self.legacy_readings = None

    def compact_if_empty(self):
        """Release unused disk space without rewriting an active history."""
        with self.lock:
            if self.db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
                return
            # SQLite normally keeps deleted pages in the file for later reuse.
            # Maintenance must not turn a committed deletion into a failed one.
            try:
                free = self.db.execute("PRAGMA freelist_count").fetchone()[0]
                size = self.db.execute("PRAGMA page_size").fetchone()[0]
                if free * size >= 1024**2:
                    self.db.execute("VACUUM")
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.OperationalError:
                pass

    def save_report(self, sid, kind, body, stamp=0):
        """Only the desktop can read model output. It may contain quoted subtitles."""
        with self.lock, self.db:
            info = self.session(sid)
            policy = info["request"]["retention"]
            durable = policy["signals"] and (
                kind == "behavior"
                or policy["transcript"]
                or (
                    "modules" in info
                    and "speech.text" not in info["modules"]
                    and kind not in {"study", "turn_edits"}
                )
            )
            table = "reports" if durable else "ephemeral_reports"
            self.db.execute(
                f"DELETE FROM {table} WHERE sid=? AND kind=? AND stamp=?", (sid, kind, stamp)
            )
            self.db.execute(f"INSERT INTO {table} VALUES (?,?,?,?)", (sid, kind, stamp, pack(body)))

    def turn_edits(self, sid):
        with self.lock:
            row = self.db.execute(
                "SELECT body FROM reports WHERE sid=? AND kind='turn_edits' "
                "UNION ALL SELECT body FROM ephemeral_reports WHERE sid=? AND kind='turn_edits'",
                (sid, sid),
            ).fetchone()
            return json.loads(row[0]) if row else {"rev": 0, "items": {}}

    def emotion_review(self, sid):
        """Single direction only. Statement analysis may request the latest segment review."""
        with self.lock:
            row = self.db.execute(
                "SELECT body FROM reports WHERE sid=? AND kind='review' AND stamp=0 "
                "UNION ALL SELECT body FROM ephemeral_reports WHERE sid=? AND kind='review' AND stamp=0",
                (sid, sid),
            ).fetchone()
            return json.loads(row[0]) if row else None

    def reports(self, sid, after=-1):
        with self.lock:
            self.session(sid)
            rows = self.db.execute(
                "SELECT kind, stamp, body FROM reports WHERE sid=? AND stamp>? AND kind!='turn_edits' "
                "UNION ALL SELECT kind, stamp, body FROM ephemeral_reports WHERE sid=? AND stamp>? AND kind!='turn_edits' "
                "ORDER BY stamp",
                (sid, after, sid, after),
            )
            return [dict(kind=k, stamp=i, body=json.loads(raw)) for k, i, raw in rows]

    def _transient(self, event, policy):
        return (
            not policy.signals
            or (event.topic == "speech.text" and not policy.transcript)
            or (event.topic == "face.mesh" and not policy.mesh)
        )

    def append(self, sid, drafts, segment, policy: Retention, updates=None, checkpoint=False):
        with self.lock, self.db:
            info = self.session(sid)
            seq = info["watermark_seq"]
            emitted = []
            drafts = [(d.id(segment), d) for d in drafts]
            keys = list(dict.fromkeys(k for k, _ in drafts))
            revisions = {}
            for start in range(0, len(keys), 400):
                block = keys[start : start + 400]
                placeholders = ",".join("?" for _ in block)
                # Pin the indexed (sid,eid,rev) lookups through the revisions view.
                sql = f"SELECT eid,max(rev) FROM revisions WHERE sid=? AND eid IN ({placeholders}) GROUP BY eid"
                revisions.update(self.db.execute(sql, [sid, *block]))
            inserts = {"transient": [], "events": []}
            for eid, draft in drafts:
                if revisions.get(eid, 0) >= draft.rev:
                    continue
                revisions[eid] = draft.rev
                row = draft.event(sid, segment, seq + 1)
                transient = self._transient(row, policy)
                raw = encode_event(row)
                if (
                    not transient
                    and len(raw) > 420
                    and row.topic in ("face.shape", "face.au", "face.mesh")
                ):
                    payload = self.chunks.append(sid, segment, raw)
                else:
                    payload = (
                        b"Z" + zlib.compress(raw, 1)
                        if len(raw) > 400 and raw[:2] != MESH_MAGIC
                        else raw
                    )
                table = "transient" if transient else "events"
                seq += 1
                inserts[table].append(
                    (
                        sid,
                        seq,
                        segment,
                        eid,
                        row.rev,
                        row.topic,
                        row.track_id,
                        row.start_ms,
                        row.end_ms,
                        payload,
                    )
                )
                emitted.append(row)
            for table, records in inserts.items():
                if records:
                    self.db.executemany(f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?,?,?)", records)
            self.chunks.flush(checkpoint)
            if updates:
                info.update(updates)
            info["watermark_seq"] = seq
            expired = 0
            if emitted and seq >= self.expire_at.get(sid, 200):
                self.expire_at[sid] = seq + 150
                # Dense ephemeral mesh is for current overlays. Bound by sequence, even on seeks.
                clause = "sid=? AND ((topic='face.mesh' AND seq<?) OR (topic!='speech.text' AND seq<?))"
                args = (sid, seq - 1200, seq - 50000)
                expired = (
                    self.db.execute(f"SELECT max(seq) FROM transient WHERE {clause}", args).fetchone()[
                        0
                    ]
                    or 0
                )
                if expired:
                    self.db.execute(f"DELETE FROM transient WHERE {clause}", args)
            if emitted:
                span = max(e.end_ms - e.start_ms for e in emitted)
                if span:
                    self.db.execute(
                        "UPDATE spans SET duration=max(duration,?) WHERE sid=?", (span, sid)
                    )
            self.db.execute(
                "UPDATE sessions SET info=?,seq=?,expired=max(expired,?) WHERE sid=?",
                (pack(info), seq, expired, sid),
            )
            return emitted

    def row(self, r):
        return dict(
            v=1,
            session_id=r["sid"],
            seq=r["seq"],
            segment_id=r["seg"],
            event_id=r["eid"],
            rev=r["rev"],
            topic=r["topic"],
            track_id=r["track"],
            start_ms=r["t"],
            end_ms=r["u"],
            **self.chunks.read(r["sid"], r["payload"]),
        )

    def _encode(self, values):
        raw = pack(values)
        tag = hmac.digest(self.key, raw, "sha256")[:16]
        return base64.urlsafe_b64encode(tag + raw).decode().rstrip("=")

    def _decode(self, cursor):
        try:
            buf = base64.urlsafe_b64decode(cursor + "===")
            if not hmac.compare_digest(buf[:16], hmac.digest(self.key, buf[16:], "sha256")[:16]):
                raise ValueError
            return json.loads(buf[16:])
        except (ValueError, TypeError, UnicodeError) as exc:
            raise ServiceError("INVALID_CURSOR", "分页游标已失效，请从头读取。") from exc

    @staticmethod
    def _where(sid, q):
        where = ["e.sid=?"]
        args = [sid]
        if q.topics is not None:
            where.append("e.topic IN (" + ",".join("?" for _ in q.topics) + ")")
            args += q.topics
        if q.segment_id is not None:
            where.append("e.seg=?")
            args.append(q.segment_id)
        if q.track_id:
            where.append("e.track=?")
            args.append(q.track_id)
        return where, args

    def events(self, sid, q: Query, *, watermark=None):
        with self.lock:
            wm = self.session(sid)["watermark_seq"]
            if watermark is not None:
                wm = min(wm, watermark)
            digest = hashlib.sha256(pack([sid, q.model_dump(exclude={"cursor", "limit"})])).hexdigest()[
                :20
            ]
            t, key = -1, ""
            if q.cursor:
                bound, wm, t, key = self._decode(q.cursor)
                if digest != bound:
                    raise ServiceError("CURSOR_MISMATCH", "筛选条件与分页游标不一致。")
            where, args = self._where(sid, q)
            span = self.db.execute("SELECT duration FROM spans WHERE sid=?", (sid,)).fetchone()[0]
            where += [
                "e.seq<=?",
                "e.t>=?",
                "e.t<?",
                "(e.u>? OR (e.t=? AND e.u=e.t))",
                "(e.t,e.eid)>(?,?)",
                "NOT EXISTS (SELECT 1 FROM revisions n WHERE n.sid=e.sid AND n.eid=e.eid AND n.rev>e.rev AND n.seq<=?)",
            ]
            args += [
                wm,
                max(t, q.from_ms - span),
                q.to_ms if q.to_ms is not None else 2**62,
                q.from_ms,
                q.from_ms,
                t,
                key,
                wm,
            ]
            sql = " UNION ALL ".join(
                f"SELECT e.* FROM {table} AS e INDEXED BY {index} WHERE " + " AND ".join(where)
                for table, index in (("events", "evtime"), ("transient", "tmp_time"))
            )
            rows = self.db.execute(
                sql + " ORDER BY t,eid LIMIT ?", args + args + [q.limit + 1]
            ).fetchall()
            cursor = None
            if len(rows) > q.limit:
                rows.pop()
                cursor = self._encode([digest, wm, rows[-1]["t"], rows[-1]["eid"]])
            return {
                "data": [self.row(r) for r in rows],
                "meta": {"next_cursor": cursor, "watermark_seq": wm},
            }

    def add_temporal(self, sid, rows):
        """Decorate only desktop reads. Keep original events and external cursors unchanged."""
        from ..vision.temporal import legacy_expression, replay

        old = [r for r in rows if legacy_expression(r)]
        if not old:
            return
        with self.view_lock:
            cached = self.legacy_readings
            if not cached or cached[0] != sid or any(r["seq"] > cached[1] for r in old):
                info = self.session(sid)
                if info.get("kind") == "image":
                    return
                cached = (sid, info["watermark_seq"], replay(self, sid))
                with self.lock:
                    if (
                        not self._closed
                        and self.db.execute("SELECT 1 FROM sessions WHERE sid=?", (sid,)).fetchone()
                    ):
                        self.legacy_readings = cached
            for row in old:
                row["data"]["temporal"] = cached[2].get(row["seq"])

    def iterate(self, sid, q: Query, *, workbench=False, watermark=None):
        aliases = self.session(sid).get("face_aliases", {}) if workbench else {}
        while True:
            page = self.events(sid, q, watermark=watermark)
            if workbench:
                self.add_temporal(sid, page["data"])
                if aliases:
                    for row in page["data"]:
                        track = row.get("track_id")
                        if track in aliases and row["topic"].startswith(("face.", "body.", "state.")):
                            row["source_track_id"] = track
                            row["track_id"] = aliases[track]
            yield from page["data"]
            if not page["meta"]["next_cursor"]:
                break
            q = q.model_copy(update={"cursor": page["meta"]["next_cursor"]})

    def snapshot(self, sid, at_ms=None, topics=None, track_id=None, segment_id=None):
        with self.lock:
            info = self.session(sid)
            at = info["progress_ms"] if at_ms is None else at_ms
            seg = info["segment_id"] if segment_id is None else segment_id
            q = Query(
                from_ms=max(0, at - 5000),
                to_ms=at + 1,
                topics=topics,
                track_id=track_id,
                segment_id=seg,
                limit=1000,
            )
            current = snapshot(
                (SignalEvent.model_construct(**r) for r in self.iterate(sid, q)), at, seg
            )
            return {
                "data": [e.model_dump() for e in current],
                "meta": {"watermark_seq": info["watermark_seq"], "at_ms": at},
            }

    def stream(
        self, sid, after_seq, topics=None, limit=400, allow_reset=False, track_id=None, segment_id=None
    ):
        with self.lock:
            info = self.session(sid)
            wm = info["watermark_seq"]
            floor = self.db.execute("SELECT expired FROM sessions WHERE sid=?", (sid,)).fetchone()[0]
            policy = info["request"]["retention"]
            volatile = {"speech.text", "face.mesh"}
            if policy.get("transcript"):
                volatile.discard("speech.text")
            if policy.get("mesh"):
                volatile.discard("face.mesh")
            affected = not policy.get("signals", True) or bool(
                volatile.intersection(topics if topics is not None else info.get("modules", volatile))
            )
            if (after_seq < floor and not allow_reset and affected) or after_seq > wm or after_seq < 0:
                raise ServiceError("STREAM_EXPIRED", "订阅已过期，请重新读取快照和历史。", 410)
            where, args = self._where(
                sid, Query(topics=topics, track_id=track_id, segment_id=segment_id)
            )
            args += [after_seq, limit + 1]
            rows = self.db.execute(
                "SELECT * FROM journal e WHERE "
                + " AND ".join(where)
                + " AND e.seq>? ORDER BY e.seq LIMIT ?",
                args,
            ).fetchall()
            more = len(rows) > limit
            data = [self.row(r) for r in rows[:limit]]
            return {
                "data": data,
                "meta": {
                    "watermark_seq": wm,
                    "after_seq": data[-1]["seq"] if more else wm,
                    "more": more,
                },
            }

    def flush(self, sid):
        with self.lock:
            self.chunks.flush(True)
            self.chunks.close(sid)
