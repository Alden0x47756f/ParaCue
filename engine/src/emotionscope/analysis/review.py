"""Read one conversation snapshot. Desktop corrections stay separate from the raw journal."""

from __future__ import annotations

from pydantic import Field

from ..contracts import Id, Input, Query, ServiceError, SpeakerId, Time
from .voice import VERSION


class Edit(Input):
    segment_id: Time
    turn_id: Id
    stamp: str
    expected_rev: Time
    undo: bool = False
    text: str | None = Field(default=None, max_length=3600)
    speaker_id: SpeakerId | None = None
    question_id: str | None = Field(default=None, max_length=128)
    question_stamp: str | None = None
    face_id: str | None = Field(default=None, pattern=r"^f[1-9]\d{0,8}$")
    face_range: list[Time] | None = Field(default=None, min_length=2, max_length=2)


class Read(Input):
    segment_id: Time = 0
    from_ms: Time = 0
    to_ms: Time | None = None
    limit: int = Field(default=100, ge=1, le=500)
    cursor: str | None = None


class Hint(Input):
    segment_id: Time
    turn_id: Id
    stamp: str
    expected_rev: Time


def snapshot(store, sid, segment, end=None):
    from ..views import projection

    # The caller serializes reads with edits under view_lock.
    info = store.session(sid)
    if segment > info["segment_id"]:
        raise ServiceError("NO_SEGMENT", "未找到这个片段。", 404)
    p = projection(store, info, segment)
    edits = store.turn_edits(sid)
    cut = end if end is not None else 2**62
    return current_turns(store, p, 0, cut, edits), edits, p


def read(store, sid, query, cap):
    cap.require_turns(sid)
    q = Read.model_validate(query)
    if q.to_ms is not None and q.from_ms >= q.to_ms:
        raise ServiceError("INVALID_RANGE", "所选范围无效。", 422)
    with store.view_lock:
        turns, edits, p = snapshot(store, sid, q.segment_id, q.to_ms)
        rows = [row for row in turns if row["end_ms"] > q.from_ms]
        key = ["turns", cap.label, sid, q.segment_id, q.from_ms, q.to_ms, p.seq, edits["rev"]]
        index = 0
        if q.cursor:
            value = store._decode(q.cursor)
            if len(value) != len(key) + 1 or value[:-1] != key:
                raise ServiceError("STALE", "结果已更新，请重新读取。", 410)
            index = value[-1]
        after = index + q.limit
        cap.require_turns(sid)
        return {
            "data": rows[index:after],
            "meta": {
                "watermark_seq": p.seq,
                "edit_rev": edits["rev"],
                "algorithm": VERSION,
                "next_cursor": store._encode([*key, after]) if after < len(rows) else None,
            },
        }


def visible_ranges(store, sid, item, face, region, *, required=True):
    """A selected track can cover part of a reply. Never bridge a cut or a missing box."""
    a, b = item["start_ms"], item["end_ms"]
    if region is not None:
        if not a <= region[0] < region[1] <= b:
            raise ServiceError("RANGE", "人脸范围需要在这句台词内。")
        a, b = region
    q = Query(
        segment_id=item["segment_id"],
        topics=["face.box", "system.quality"],
        from_ms=max(0, a - 220),
        to_ms=b,
        limit=1000,
    )
    ranges = []
    last = None
    face = store.session(sid).get("face_aliases", {}).get(face, face)
    raw = None
    for row in store.iterate(sid, q, workbench=True):
        t = row["start_ms"]
        if row["topic"] == "face.box":
            if row.get("track_id") not in (face, None):
                continue
            valid = row["track_id"] == face and row["status"] == "ok"
            if valid:
                key = row.get("source_track_id", face)
                if raw and raw != key:
                    if t <= a:
                        # The 220 ms look-behind may point at a different
                        # original trajectory that ended before this range.
                        last = None
                        raw = key
                    elif last is not None:
                        valid = False
                    else:
                        raw = key
                else:
                    raw = key
        elif row.get("reason") in {"scene_cut", "face_lost", "audio_gap", "capture_gap", "dropped"}:
            valid = False
        else:
            continue
        if last is not None and t > last:
            lo, hi = max(last, a), min(t, last + 220, b)
            if hi > lo:
                if ranges and ranges[-1][1] == lo:
                    ranges[-1][1] = hi
                else:
                    ranges.append([lo, hi])
        if ranges and (not valid or (last is not None and t > last + 220)):
            # A track number may reappear after a cut. Confirmation covers
            # only the uninterrupted run that the user actually picked.
            last = None
            break
        last = t if valid else None
        if not valid:
            raw = None
    if last is not None and b > max(last, a) and last + 220 > a:
        lo, hi = max(last, a), min(b, last + 220)
        if ranges and ranges[-1][1] == lo:
            ranges[-1][1] = hi
        else:
            ranges.append([lo, hi])
    if required and not ranges:
        raise ServiceError("FACE", "这段时间没有该人脸，请调整范围。")
    return ranges


def current_turns(store, p, begin, end, edits):
    rows = p.conversation.read(begin, end, edits)
    if not edits["items"]:
        return rows
    # Recheck a selected face at the current watermark. Delayed tracking and
    # cut events may narrow an old confirmation but may never extend it.
    version = (p.seq, edits["rev"])
    if p.checked_version != version:
        p.checked_version = version
        p.checked_faces.clear()
    for idx, row in enumerate(rows):
        if not row.get("face_id"):
            continue
        if row["face_id"] in p.aliases:
            row = rows[idx] = {**row, "face_id": p.aliases[row["face_id"]]}
        original = row["face_ranges"][0]
        key = row["segment_id"], row["id"]
        if key not in p.checked_faces:
            ranges = visible_ranges(store, p.sid, row, row["face_id"], original, required=False)
            p.checked_faces[key] = ranges if ranges and ranges[0][0] == original[0] else []
        valid = p.checked_faces[key]
        if valid != row["face_ranges"]:
            current = dict(row, face_changed=True)
            if valid:
                current.update(face_ranges=valid, face_range=valid[0])
            else:
                for k in ("face_id", "face_range", "face_ranges"):
                    current.pop(k, None)
            rows[idx] = current
    return rows


def question_hint(store, sid, query):
    """Private, read-only editor suggestion. No auto-link or vote on existing answers."""
    from . import exchanges
    from .question_hint import suggest

    q = Hint.model_validate(query)
    with store.view_lock:
        turns, edits, p = snapshot(store, sid, q.segment_id)
        if edits["rev"] != q.expected_rev:
            return None
        rows = [t for t in turns if t["segment_id"] == q.segment_id]
        index = next((i for i, t in enumerate(rows) if t["id"] == q.turn_id), None)
        if not index:
            return None
        item = rows[index]
        if (
            item["stamp"] != q.stamp
            or item.get("question_id")
            or item.get("pair_status")
            or item.get("manual_pair")
            or item.get("stale")
            or not item.get("speaker_id")
        ):
            return None
        stream = p.conversation.segments[q.segment_id]
        cuts = sorted(stream.cuts)
        pairs = exchanges.build(rows, cuts, 0, max(t["end_ms"] for t in rows))
        if any(w["pair_status"] != "exchange" and q.turn_id in w["answer_ids"] for w in pairs):
            return None
        context = rows[max(0, index - 8) : index + 1]
        blocked = set()
        for t in context:
            previous = edits["items"].get(f"{q.segment_id}/{t['id']}", [])
            if (
                stream.broken(t["start_ms"], item["end_ms"])
                or t["end_ms"] > item["end_ms"]
                or (previous and previous[-1].get("question_id") == "")
            ):
                blocked.add(t["id"])
    # Inference consumes a snapshot, without holding the playback lock.
    hint = suggest(context, q.turn_id, blocked=blocked)
    if not hint or hint["answer_id"] != q.turn_id:
        return None
    prior = next((t for t in context if t["id"] == hint["question_id"]), None)
    if (
        not prior
        or prior["id"] in blocked
        or prior["start_ms"] >= item["start_ms"]
        or prior.get("speaker_id") == item["speaker_id"]
        or not prior.get("speaker_id")
    ):
        return None
    return {**hint, "question_stamp": prior["stamp"]}


def correction(store, sid, q, item, turns, stream):
    speaker = q.speaker_id
    if speaker and not any(t.get("original_speaker", t["speaker_id"]) == speaker for t in turns):
        raise ServiceError("SPEAKER", "请选择这段对话中的发言人。")
    text = (q.text if q.text is not None else item["text"]).strip()
    if not text:
        raise ServiceError("TEXT", "台词不能为空。")
    entry = {"stamp": item["stamp"], "speaker_id": speaker, "text": text, "end_ms": item["end_ms"]}
    if q.question_id is not None:
        entry["question_id"] = q.question_id
        if q.question_id:
            prior = next((row for row in turns if row["id"] == q.question_id), None)
            if q.question_stamp is not None and (not prior or prior["stamp"] != q.question_stamp):
                raise ServiceError("STALE", "提问已更新，请重新选择。", 409)
            if (
                not prior
                or prior["start_ms"] >= item["start_ms"]
                or not prior["text"]
                or not prior["speaker_id"]
                or not speaker
                or prior["speaker_id"] == speaker
            ):
                raise ServiceError("QUESTION", "请先核对问答双方的发言人。")
            if stream.broken(prior["start_ms"], item["end_ms"]):
                raise ServiceError("QUESTION", "问答之间有音频缺口，请另选提问。")
            entry.update(
                question_stamp=prior["stamp"],
                question_end=prior["end_ms"],
                question_text=prior["text"],
                question_speaker=prior["speaker_id"],
            )
    if q.face_id:
        if not speaker:
            raise ServiceError("FACE", "请先选发言人。")
        entry.update(
            face_id=q.face_id, face_ranges=visible_ranges(store, sid, item, q.face_id, q.face_range)
        )
        if q.face_range:
            entry["face_range"] = q.face_range
    return entry


def edit(store, sid, edit):
    q = Edit.model_validate(edit)
    with store.view_lock:
        turns, edits, p = snapshot(store, sid, q.segment_id)
        item = next((t for t in turns if t["id"] == q.turn_id), None)
        if not item or not item["text"] or edits["rev"] != q.expected_rev or item["stamp"] != q.stamp:
            raise ServiceError("STALE", "台词已更新，请重新选择。", 409)
        key = f"{q.segment_id}/{q.turn_id}"
        history = edits["items"].setdefault(key, [])
        if q.undo:
            if not history:
                raise ServiceError("STALE", "没有可撤销的校订。", 409)
            history.pop()
        else:
            entry = correction(store, sid, q, item, turns, p.conversation.segments[q.segment_id])
            if history and history[-1] == entry:
                return edits["rev"]
            history.append(entry)
        edits["rev"] += 1
        with store.lock:
            if p.seq != store.session(sid)["watermark_seq"]:
                raise ServiceError("STALE", "信号已更新，请再次保存。", 409)
            store.save_report(sid, "turn_edits", edits)
        return edits["rev"]
