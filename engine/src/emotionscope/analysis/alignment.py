"""On-demand desktop readout. Resolve revisions before matching time, speaker and face."""

from __future__ import annotations

import re
from collections import defaultdict

from ..contracts import Query, ServiceError
from ..views import projection
from . import observations, personal, valence
from .contrast import bounds
from .observations import duration, intersection, merge
from .review import current_turns

TOPICS = [
    "face.box",
    "face.expression",
    "face.au",
    "body.action",
    "audio.vad",
    "audio.prosody",
    "audio.expression",
    "speech.text",
    "state.expression",
    "system.quality",
]
VERSION = "aligned-1"


def _turns(turns, lo, hi):
    clipped = []
    for t in sorted(turns, key=lambda t: t["start_ms"]):
        window = intersection(lo, hi, t["start_ms"], t["end_ms"])
        if window is None:
            continue
        ranges = (
            []
            if t.get("stale")
            else [v for a, b in t.get("face_ranges", []) if (v := intersection(*window, a, b))]
        )
        clipped.append(
            {
                "id": t["id"],
                "start_ms": window[0],
                "end_ms": window[1],
                "speaker_id": t.get("speaker_id"),
                "face_id": t.get("face_id") if ranges else None,
                "face_ranges": ranges,
                "restricted": bool(t.get("face_id") or t.get("face_changed") or t.get("stale")),
                "edited": bool(t.get("edited")),
                "members": t["members"],
            }
        )
    return clipped


def _bindings(rows, turns, face):
    """Manual ranges have precedence. A session setting alone is not an association."""
    by_voice = defaultdict(list)
    boundaries = []
    for r in rows:
        d = r["data"]
        if r.get("reason") in observations.VISION_BREAKS or (
            r["topic"] == "face.box" and r["status"] != "ok" and r["track_id"] in (face, None)
        ):
            boundaries.append(r["start_ms"])
        if (
            r["topic"] == "state.expression"
            and r["track_id"] == face
            and r["status"] in ("ok", "ambiguous")
            and d.get("attribution") == "confirmed_single"
        ):
            for ref in d.get("basis", []):
                by_voice[ref].append(r["start_ms"])
    latest = 0
    overlaps = []
    ids = set()
    confirmed = 0
    other = mixed = False
    links = []
    for t in turns:
        a, b = t["start_ms"], t["end_ms"]
        if a < latest:
            mixed = True
            overlaps.append([a, min(latest, b)])
        latest = max(latest, b)
        if t["speaker_id"]:
            ids.add(t["speaker_id"])
        intervals = []
        if t["face_id"]:
            if t["face_id"] != face:
                other = True
            else:
                intervals = t["face_ranges"]
        elif not t.get("restricted"):
            # Confirmed single-person evidence is a point reading. Limit its
            # validity by the exact speech member, next loss and face-box TTL.
            for member in t["members"]:
                for ms in by_voice.get(member["id"], []):
                    if a <= ms < b and member["start_ms"] <= ms < member["end_ms"]:
                        stop = next((at for at in boundaries if at > ms), ms + 220)
                        intervals.append([ms, min(b, member["end_ms"], ms + 220, stop)])
        for left_ms, right_ms in merge(intervals):
            confirmed += right_ms - left_ms
            links.append(
                {
                    "turn_id": t["id"],
                    "speaker_id": t["speaker_id"],
                    "start_ms": left_ms,
                    "end_ms": right_ms,
                    "source": "manual" if t["face_id"] else "confirmed_single",
                }
            )
    # Never attach the simultaneous part of two utterances to either person.
    # Keep non-overlapping, explicitly identified parts available for review.
    if overlaps:
        shared = merge(overlaps)
        clean = []
        for link in links:
            start, end = link["start_ms"], link["end_ms"]
            for a, b in shared:
                if a >= end:
                    break
                if b <= start:
                    continue
                if a > start:
                    clean.append({**link, "start_ms": start, "end_ms": a})
                start = max(start, b)
            if start < end:
                clean.append({**link, "start_ms": start})
        links = clean
    mixed |= len(ids) > 1
    total = sum(t["end_ms"] - t["start_ms"] for t in turns)
    if mixed:
        relation = "mixed"
    elif other:
        relation = "other"
    elif confirmed:
        relation = "confirmed" if confirmed == total else "partial"
    else:
        relation = "unknown"
    return relation, links, sorted(ids)


def _actions(rows, face, lo, hi, links, smiles, negative):
    result = []
    for r in rows:
        if r["topic"] != "body.action" or r["status"] != "ok" or not face or r["track_id"] != face:
            continue
        clip = intersection(lo, hi, r["start_ms"], r["end_ms"])
        if not clip:
            continue
        # A continuous action keeps its single ID even when it spans replies.
        owners = []
        for link in links:
            if span := intersection(*clip, link["start_ms"], link["end_ms"]):
                owners.append({**link, "start_ms": span[0], "end_ms": span[1]})
        result.append(
            {
                "event_id": r["event_id"],
                "rev": r["rev"],
                "source": r["source"],
                "track_id": face,
                "kind": r["data"]["kind"],
                "samples": r["data"]["samples"],
                "start_ms": clip[0],
                "end_ms": clip[1],
                "source_range": [r["start_ms"], r["end_ms"]],
                "links": owners,
                "smile_ms": duration(v for a, b in smiles if (v := intersection(*clip, a, b))),
                "negative_ms": duration(v for a, b in negative if (v := intersection(*clip, a, b))),
            }
        )
    return result


def summarize(info, segment, lo, hi, rows, turns, selected, edit_rev):
    clipped = _turns(turns, lo, hi)
    faces, face, contested = observations.tracks(rows, clipped, selected)
    visual, detail = observations.visual(rows, face, lo, hi, len(faces) > 1)
    audio, sound = observations.audio(rows, turns, lo, hi)
    relation, links, speakers = _bindings(rows, clipped, face)
    if sound["gap"]:
        relation, links = "gap", []
    # One face and unknown speech may describe a scene, never an individual.
    # Multiple speakers and conflicting verified owners stay side by side.
    separate = relation in ("mixed", "other", "partial", "gap")
    if contested and relation != "confirmed":
        separate = True
    # The Chinese text weights did not transfer to English. Preserve the
    # individual readings for inspection, without offering a combined verdict.
    sound["unsupported"] = any(
        code.lower().split("-")[0] not in ("zh", "yue", "cmn", "chinese", "auto", "unknown")
        for code in sound["languages"]
    )
    if sound["unsupported"]:
        separate = True
    result = valence.score(**visual, **audio, combine=not separate)
    actions = _actions(rows, face, lo, hi, links, detail["smiles"], sound["negative"])
    runtime = info.get("backend", {}).get("body", {})
    body_state = "off"
    if "body.action" in info.get("modules", []):
        body_state = "unavailable" if runtime.get("backend") == "off" else "on"
    return dict(
        **result,
        segment=segment,
        from_ms=lo,
        to_ms=hi,
        version=VERSION,
        track=info["request"]["source"].get("audio_track", 0),
        watermark_seq=info["watermark_seq"],
        edit_rev=edit_rev,
        alignment={
            "face_id": face,
            "faces": faces,
            "speakers": speakers,
            "relation": relation,
            "contested": contested,
            "links": links,
            "turns": clipped,
            "visual": detail,
            "sound": sound,
            "body_state": body_state,
            "actions": actions,
        },
    )


def compare(store, sid, params):
    """Use the same committed view and checked corrections as the transcript.

    Rebuild on demand instead of caching stale results after a delayed voice
    event, an action revision, or a transcript edit. No new persistent text.
    """
    seg, lo, hi = (params.get(k) for k in ("segment", "from_ms", "to_ms"))
    selected = params.get("face_id")
    if selected is not None and (
        not isinstance(selected, str) or not re.fullmatch(r"f[1-9]\d{0,8}", selected)
    ):
        raise ServiceError("FACE", "请选择有效的人脸轨迹。", 422)
    with store.view_lock:
        info = store.session(sid)
        selected = info.get("face_aliases", {}).get(selected, selected)
        req = info["request"]
        if not {"visual", "audio"}.issubset(req["channels"]) or info["kind"] == "image":
            raise ServiceError("SOURCE", "请选择包含画面和声音的会话。", 422)
        if any(type(n) is not int for n in (lo, hi, seg)) or not 0 <= seg <= info["segment_id"]:
            raise ServiceError("RANGE", "选区无效。", 422)
        start, end = bounds(store, info, seg)
        if not start <= lo < hi <= end or not 500 <= hi - lo <= 30000:
            raise ServiceError("RANGE", "请在当前片段内选择 0.5 到 30 秒。", 422)
        if seg == info["segment_id"] and info["status"] != "completed" and hi > info["progress_ms"]:
            raise ServiceError("PENDING", "该选区还没有分析完。", 409)
        # A combined timeline can already hold the current segment, so reuse it.
        cached = store.projection
        key = None if cached and cached.sid == sid and cached.segment is None else seg
        view = projection(store, info, key)
        edits = store.turn_edits(sid)
        turns = [
            t
            for t in current_turns(store, view, lo, 2**62, edits)
            if t["segment_id"] == seg and t["start_ms"] < hi and t["end_ms"] > lo
        ]
        if params.get("turn_id") is not None and not any(
            t["id"] == params["turn_id"]
            and t["stamp"] == params.get("stamp")
            and t["start_ms"] == lo
            and t["end_ms"] == hi
            for t in turns
        ):
            raise ServiceError("STALE", "台词已更新，请重新选择。", 409)
        # Store.events resolves the highest revision at this watermark BEFORE
        # range/track filtering, even if the latest revision moved out of range.
        q = Query(topics=TOPICS, segment_id=seg, from_ms=lo, to_ms=hi, limit=1000)
        rows = list(store.iterate(sid, q, workbench=True, watermark=view.seq))
    report = summarize(info, seg, lo, hi, rows, turns, selected, edits["rev"])
    alignment = report["alignment"]
    face = alignment["face_id"]
    if face and report["vision_model"]:
        history = personal.preceding(store, sid, seg, lo, report["watermark_seq"])
        alignment["personal"] = personal.for_slice(rows, face, lo, hi, history)
    return report
