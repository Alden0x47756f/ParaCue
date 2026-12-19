"""Read-only response review. One page per projection, no background journal writer."""

from __future__ import annotations

import itertools
from bisect import bisect_right
from collections import defaultdict

from pydantic import Field

from ..contracts import Id, Input, Query, ServiceError, Time
from ..views import projection
from . import exchanges, gesture_samples, perspectives, review
from .contrast import bounds
from .observations import merge
from .response_features import STEP, acoustic, visual
from .response_model import WINDOW
from .response_story import dominant, episode
from .response_voice import blocks

PAGE = 600_000
CLIP = 20_000
VISUAL = ["face.expression", "face.au", "face.shape", "face.pose", "body.motion", "system.quality"]
AUDIO = ["audio.vad", "audio.prosody", "audio.expression", "system.quality"]
ACTIONS = ["face.action", "body.action"]


class Request(Input):
    segment: Time
    perspectives: bool = False
    forecast: bool = False
    at_ms: Time | None = None
    turn_id: Id | None = None
    face: str | None = Field(default=None, pattern=r"^f[1-9]\d{0,8}$")


def _slots(pairs, cuts, left, right):
    """Offer independent change points only where there is no paired reaction."""
    covered = merge(
        (max(left, w["question_ms"]), min(right, w["to_ms"]))
        for w in pairs
        if w["question_ms"] < right and w["to_ms"] > left
    )
    cursor = left
    for a, b in [*covered, (right, right)]:
        if a > cursor:
            points = [cursor, *(c for c in cuts if cursor < c < a), a]
            for lo, hi in itertools.pairwise(points):
                for t in range(lo, hi, CLIP):
                    end = min(hi, t + CLIP)
                    if t == lo == left and end >= t + 11000:
                        # A long unpaired segment can start comparing after
                        # ten seconds, without borrowing from the future.
                        yield t, t + 10000
                        t += 10000
                    if end - t >= 1000:
                        yield t, end
        cursor = max(cursor, b)


def _fragment(lo, hi, series, earliest):
    speaker = dominant(s for s in series if s.lane == "voice" and lo <= s.start and s.end <= hi)
    return {
        "id": "w" + str(lo),
        "answer_ids": [],
        "question_id": "",
        "question_text": "",
        "answer_text": "",
        "speaker_id": speaker or "",
        "question_speaker": "",
        "pair_status": "window",
        "from_ms": max(earliest, lo - 2000),
        "question_ms": lo,
        "question_end_ms": lo,
        "answer_ms": lo,
        "answer_end_ms": hi,
        "to_ms": hi,
        "gap_ms": None,
        "clipped": False,
    }


def _load(store, sid, seg, seq, turns, start, end, modules, aliases):
    # Resolve aliases at the same watermark for every modality. The raw
    # journal and the identifiers used for continuity are never rewritten.
    def rows(topics):
        q = Query(segment_id=seg, topics=topics, from_ms=start, to_ms=end, limit=1000)
        for r in store.iterate(sid, q, watermark=seq):
            raw = r.get("track_id")
            if raw in aliases and r["topic"].startswith(("face.", "body.", "system.")):
                r["source_track_id"] = raw
                r["track_id"] = aliases[raw]
            yield r

    series = []
    gestures = defaultdict(list)
    if any(m in modules for m in VISUAL[:-1]):
        series.extend(visual(gesture_samples.collect(rows(VISUAL), gestures), start, end))
    if turns and "audio.prosody" in modules:
        series.extend(acoustic(blocks(turns, rows(AUDIO), start, end, track_solo=True)))
    actions = [r for r in rows(ACTIONS) if r["status"] == "ok"]
    actions.extend(gesture_samples.derived(gestures, start, end, actions))
    actions.sort(key=lambda r: r["start_ms"])
    series.sort(key=lambda s: s.start)
    return series, actions


def _page(sid, store, info, p, turns, edits, cuts, seg, left, right, req):
    pairs = exchanges.build(turns, cuts, left, right)
    target = None
    known_turn = False
    clip_id = None
    at = req.at_ms if req.at_ms is not None else right - 1
    if req.turn_id:
        found = next((t for t in turns if req.turn_id == t["id"]), None)
        if found:
            # Links point to the last clause, but every caption in the
            # question must navigate to the same complete response.
            candidates = [
                w
                for w in pairs
                if req.turn_id in w["answer_ids"]
                or any(req.turn_id == frag["id"] for frag in w.get("unattributed", ()))
                or req.turn_id == w["question_id"]
                or (
                    found.get("speaker_id") == w["question_speaker"]
                    and w["question_ms"] <= found["start_ms"] < w["question_end_ms"]
                )
            ]
            target = min(
                candidates,
                key=lambda w: (
                    {"confirmed": 0, "candidate": 1, "exchange": 2}[w["pair_status"]],
                    req.turn_id not in w["answer_ids"],
                ),
                default=None,
            )
        if target:
            at = target["answer_ms"]
        elif found:
            at = found["start_ms"]
            known_turn = True
        elif req.turn_id.startswith("w") and req.turn_id[1:].isdigit():
            clip_id = req.turn_id
            at = int(clip_id[1:])
    lo = left + (max(0, min(at, right - 1) - left) // PAGE) * PAGE
    hi = min(right, lo + PAGE)
    active = [w for w in pairs if lo <= w["answer_ms"] < hi]
    start = max(left, min([lo - 2000] + [w["from_ms"] for w in active]) - WINDOW)
    end = max([hi] + [w["to_ms"] for w in active])
    face = info.get("face_aliases", {}).get(req.face, req.face)
    key = (
        sid,
        seg,
        info["watermark_seq"],
        edits,
        lo,
        hi,
        start,
        end,
        tuple(sorted(info.get("face_aliases", {}).items())),
    )
    result = {
        "segment": seg,
        "from_ms": lo,
        "to_ms": hi,
        "left": left,
        "right": right,
        "watermark_seq": info["watermark_seq"],
        "edit_rev": edits,
        "items": [],
        "selected": target["id"] if target else None,
    }
    if start >= end:
        return result
    cached = p.response_cache
    if cached and cached[0] == key:
        series, actions = cached[1:]
    else:
        series, actions = _load(
            store,
            sid,
            seg,
            info["watermark_seq"],
            turns,
            start,
            end,
            info["request"]["modules"],
            info.get("face_aliases", {}),
        )
        # Cache compact numeric bins and action points only. Deleting a session
        # drops its projection. No text, media, or embedding goes in this cache.
        if info["request"]["retention"].get("signals", True):
            with store.view_lock:
                if store.projection is p and p.seq == info["watermark_seq"]:
                    p.response_cache = (key, series, actions)
    edges = sorted({left, *cuts})

    def prior(t):
        return edges[bisect_right(edges, t) - 1]

    def make(w):
        earliest = prior(w["from_ms"])
        result = episode(w, turns, series, pairs, actions, face, earliest, seg)
        if req.perspectives:
            perspectives.enrich(result, w, turns, series, pairs, actions, face, earliest, seg)
        return result

    items = [make(w) for w in active]
    clips = []
    for a, b in _slots(pairs, cuts, lo, hi):
        if not active or b - a >= 3000 or a <= at < b:
            w = _fragment(a, b, series, prior(a))
            clip = make(w)
            if (known_turn and a <= at < b) or w["id"] == clip_id:
                result["selected"] = w["id"]
            has_posture = any(m["lane"] == "body" and m["start_ms"] >= a for m in clip["observations"])
            if (
                clip["status"] == "change"
                or result["selected"] == w["id"]
                or has_posture
                or (req.perspectives and perspectives.show_clip(clip))
            ):
                items.append(clip)
            elif clip["status"] != "missing":
                clips.append(clip)
    # Stable behavior and early smiles stay observable even if no paired
    # answer or outlier exists. Avoid filling the list with duplicate rows.
    if not items and clips:
        items.append(next((c for c in clips if c["answer_ms"] <= at < c["to_ms"]), clips[-1]))
    result["items"] = sorted(items, key=lambda w: w["question_ms"])
    if req.forecast:
        from .response_moments import collect

        # Keep these readings out of episodes, including other perspectives:
        # a review, export or user correction must not consume them implicitly.
        lower = min([lo] + [w["from_ms"] for w in result["items"]])
        # A one-second window can start at the very end of this page. Read
        # just its missing cells, without changing the episode snapshot.
        stop = max(end, min(right, ((hi - 1) // STEP + 2) * STEP))
        samples = series
        if stop > end and "face.au" in info["request"]["modules"]:
            tail, _ = _load(
                store,
                sid,
                seg,
                info["watermark_seq"],
                [],
                end // STEP * STEP,
                stop,
                ["face.au"],
                info.get("face_aliases", {}),
            )
            samples = itertools.chain(series, tail)
        if "audio.prosody" in info["request"]["modules"]:
            # A completed utterance may straddle the page boundary. The old
            # episode reader deliberately rejects the entire truncated turn.
            # Recover only the missing solo cells for the read-only index.
            across = {t["id"]: t for t in turns if t["start_ms"] < stop and end < t["end_ms"] <= right}
            if across:
                a = max(start, min(t["start_ms"] for t in across.values()) // STEP * STEP)
                b = max(t["end_ms"] for t in across.values())
                q = Query(segment_id=seg, topics=AUDIO, from_ms=a, to_ms=b, limit=1000)
                rows = store.iterate(sid, q, watermark=info["watermark_seq"])
                extra = acoustic(blocks(turns, rows, a, b, track_solo=True))
                samples = itertools.chain(
                    samples, (s for s in extra if s.run in across and s.end <= stop)
                )
        result["moments"] = collect(samples, cuts, lower, stop, face)
    return result


def read(store, sid, args):
    req = Request.model_validate({k: v for k, v in args.items() if k != "id"})
    seg = req.segment
    with store.view_lock:
        info = store.session(sid)
        if seg > info["segment_id"]:
            raise ServiceError("NO_SEGMENT", "未找到这个连续段。", 404)
        left, right = bounds(store, info, seg)
        if seg == info["segment_id"] and info["status"] != "completed":
            right = min(right, info["progress_ms"])
        previous = store.projection
        scope = seg
        track = None
        if previous and previous.sid == sid and previous.segment in (None, seg):
            scope, track = previous.segment, previous.track
        p = projection(store, info, scope, track)
        edits = store.turn_edits(sid)
        turns = [
            t for t in review.current_turns(store, p, left, right, edits) if t["segment_id"] == seg
        ]
        source = p.conversation.segments.get(seg)
        cuts = sorted(c for c in source.cuts if left < c < right) if source else []
    return _page(sid, store, info, p, turns, edits["rev"], cuts, seg, left, right, req)
