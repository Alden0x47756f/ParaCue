"""Derive complete local turns from committed events without changing the transcript."""

from __future__ import annotations

import hashlib
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict

from .voice import History, Samples


def join_text(parts):
    result = ""
    for p in parts:
        text = p["text"].strip()
        if result and re.search(r"[a-zA-Z0-9.!?,'’]$", result) and re.match(r"[\w]", text, re.ASCII):
            result += " "
        result += text
    return result


def question(text):
    return bool(re.search(r"[?？][”’\"']?$|[吗么呢][。！]?$", text.strip()))


def signature(rows):
    return hashlib.sha256("\n".join(f"{r['event_id']}@{r['rev']}" for r in rows).encode()).hexdigest()[
        :20
    ]


def utterances(rows):
    """Coalesce the two observation channels of one ASR result only on exact bounds."""
    groups = {}
    for row in rows:
        data = row["data"]
        if row["status"] != "ok" or row["end_ms"] <= row["start_ms"]:
            continue
        speech = row["topic"] == "speech.text"
        if speech and (not data.get("final") or not data.get("text", "").strip()):
            continue
        if not speech and not data.get("speaker_id") and data.get("events") and not data.get("solo_ms"):
            # Standalone music / laughter remains an event, not a line of dialogue.
            continue
        key = row["start_ms"], row["end_ms"], row["track_id"]
        groups.setdefault(key, {})[row["topic"]] = row
    items = []
    for (a, b, track), pair in groups.items():
        caption, voice = pair.get("speech.text"), pair.get("audio.expression")
        row = caption or voice
        d = row["data"]
        vd = voice["data"] if voice else {}
        items.append(
            dict(
                id=row["event_id"],
                start_ms=a,
                end_ms=b,
                track_id=track,
                text=d.get("text", ""),
                speaker_id=d.get("speaker_id"),
                label=vd.get("label"),
                solo=vd.get("solo_ms"),
                refs=[r for r in (caption, voice) if r],
            )
        )
    return sorted(items, key=lambda r: (r["start_ms"], r["end_ms"], r["id"]))


def group(items, broken, protected):
    groups = []
    for part in items:
        prev = groups[-1][-1] if groups else None
        if (
            prev
            and part["id"] not in protected
            and part["end_ms"] <= protected.get(groups[-1][0]["id"], 2**62)
            and part["speaker_id"]
            and prev["speaker_id"] == part["speaker_id"]
            and prev["track_id"] == part["track_id"]
            and bool(prev["text"]) == bool(part["text"])
            and 0 <= part["start_ms"] - prev["end_ms"] <= 650
            and not broken(prev["start_ms"], part["end_ms"])
            and not question(prev["text"])
        ):
            groups[-1].append(part)
        else:
            groups.append([part])
    return groups


def make_turn(parts, segment, edits):
    refs = [r for part in parts for r in part["refs"]]
    raw = join_text(parts)
    speaker = parts[0]["speaker_id"]
    stamp = signature(refs)
    key = parts[0]["id"]
    changes = edits.get(f"{segment}/{key}", [])
    edit = changes[-1] if changes and changes[-1]["stamp"] == stamp else {}
    item = dict(
        id=key,
        segment_id=segment,
        stamp=stamp,
        start_ms=parts[0]["start_ms"],
        end_ms=parts[-1]["end_ms"],
        speaker_id=edit.get("speaker_id", speaker),
        text=edit.get("text", raw),
        members=[
            dict(id=r["event_id"], rev=r["rev"], start_ms=r["start_ms"], end_ms=r["end_ms"])
            for r in refs
        ],
        metrics={},
        latency_ms=None,
        overlap_ms=None,
        question_id=None,
        pair_status=None,
    )
    if edit:
        item.update(
            original=raw, original_speaker=speaker, edited=True, manual_pair="question_id" in edit
        )
        if edit.get("face_id"):
            item.update(
                face_id=edit["face_id"],
                face_ranges=edit["face_ranges"],
                face_range=edit.get("face_range"),
            )
    elif changes:
        item["stale"] = True
    return item, edit


def link(item, prior, edit, lookup, broken):
    adjacent = prior
    if "question_id" in edit:
        prior = lookup.get(edit["question_id"])
        if not prior:
            if edit["question_id"]:
                item["stale"] = True
            return
        if (
            prior["stamp"] != edit["question_stamp"]
            or prior["text"] != edit["question_text"]
            or prior["speaker_id"] != edit["question_speaker"]
        ):
            item["stale"] = True
            return
        status = "confirmed"
    elif prior and question(prior["text"]) and item["start_ms"] - prior["end_ms"] <= 8000:
        status = "candidate"
    else:
        return
    if (
        not item["speaker_id"]
        or not prior["speaker_id"]
        or prior["speaker_id"] == item["speaker_id"]
        or prior["start_ms"] >= item["start_ms"]
        or broken(prior["start_ms"], item["end_ms"])
    ):
        if status == "confirmed":
            item["stale"] = True
        return
    item.update(question_id=prior["id"], pair_status=status)
    # A manual link may refer back past another utterance. It supplies
    # context, but that intervening speech is not a response delay.
    if adjacent is not prior or not prior.get("speech_ms") or not item.get("speech_ms"):
        return
    delta = item["speech_ms"][0] - prior["speech_ms"][1]
    if delta < 0:
        item["overlap_ms"] = -delta
    else:
        item["latency_ms"] = delta
        item["metrics"]["response"] = dict(value=delta, valid_ms=0, coverage=1.0, personal=True)


class Segment:
    def __init__(self):
        self.samples = Samples()
        self.cuts = set()
        self.rows = {}
        self.last = 0
        self.cache = None
        self.measured = {}
        self.dirty_from = None
        self.disjoint = False

    def broken(self, start, end):
        return any(start < t < end for t in self.cuts)

    def append(self, row):
        topic = row["topic"]
        if topic in ("audio.prosody", "audio.vad"):
            self.samples.put(row)
            if row["start_ms"] < self.last:
                self.cache = None
                if self.measured:
                    self.dirty_from = min(
                        self.dirty_from if self.dirty_from is not None else self.last, row["start_ms"]
                    )
        elif topic == "system.quality":
            if row.get("reason") in {"audio_gap", "capture_gap", "resume", "recording_slow"} or (
                row["status"] == "gap" and row["data"].get("module") in ("audio", "capture")
            ):
                self.cuts.add(row["start_ms"])
                self.cache = None
        else:
            prev = self.rows.get(row["event_id"])
            if prev and prev["rev"] >= row["rev"]:
                return
            self.rows[row["event_id"]] = row
            self.last = max(self.last, row["end_ms"])
            self.cache = None

    def measure(self, item, spans, solo, mixed):
        # A revision can change a later comparison without changing its audio.
        # Cache only the measurements, never the speaker's reference history.
        key = item["id"]
        stamp = (item["stamp"], item["text"], mixed)
        cached = self.measured.get(key)
        if not cached or cached[1] != stamp:
            self.samples.measure(item, spans, solo, mixed)
            self.measured[key] = (
                item["end_ms"],
                stamp,
                item["metrics"],
                {k: item[k] for k in ("speech_ms", "contour") if k in item},
            )
        else:
            item.update(cached[3])
        item["metrics"] = {k: v.copy() for k, v in self.measured[key][2].items()}

    def read(self, segment, end, edits):
        # Cache the most recent read including the exact prefix when pre-decoding
        # ahead of the player. A later fragment must not complete an earlier quote.
        if self.cache:
            low, high, rev, result = self.cache
            if low <= end < high and rev == edits["rev"]:
                return result
            if rev == edits["rev"] and end < low and self.disjoint:
                # History uses only the past. On a backward seek a complete
                # prefix is exact unless the boundary cuts a merged turn.
                n = bisect_right(result, end, key=lambda t: t["end_ms"])
                if n == len(result) or result[n]["members"][0]["end_ms"] > end:
                    return result[:n]
        if self.dirty_from is not None:
            self.measured = {k: v for k, v in self.measured.items() if v[0] <= self.dirty_from}
            self.dirty_from = None
        rows = [r for r in self.rows.values() if r["end_ms"] <= end]
        low = max((r["end_ms"] for r in rows), default=0)
        high = min((r["end_ms"] for r in self.rows.values() if r["end_ms"] > end), default=float("inf"))
        cuts = sorted(self.cuts)

        def broken(a, b):
            return bisect_right(cuts, a) != bisect_left(cuts, b)

        # Old or delayed ASR results must not absorb an edited line under a
        # different id. Undoing the last edit releases its boundaries again.
        protected = {}
        for name, history_rows in edits["items"].items():
            if not history_rows or not name.startswith(f"{segment}/"):
                continue
            entry = history_rows[-1]
            protected[name.split("/", 1)[1]] = entry.get("end_ms", 2**62)
            if entry.get("question_id") and "question_end" in entry:
                protected.setdefault(entry["question_id"], entry["question_end"])
        grouped = group(utterances(rows), broken, protected)
        lookup = {}
        history = History()
        last = None
        result = []
        latest_end = 0
        self.disjoint = True
        for i, parts in enumerate(grouped):
            item, edit = make_turn(parts, segment, edits["items"])
            start, stop = item["start_ms"], item["end_ms"]
            if last and broken(last["start_ms"], stop):
                history = History()
            solo = all(p["solo"] is not None for p in parts)
            spans = [
                (max(p["start_ms"], a), min(p["end_ms"], b))
                for p in parts
                for a, b in (p["solo"] if p["solo"] is not None else [[p["start_ms"], p["end_ms"]]])
                if a < b
            ]
            mixed = latest_end > start or (
                i + 1 < len(grouped) and grouped[i + 1][0]["start_ms"] < stop
            )
            latest_end = max(latest_end, stop)
            self.disjoint &= not mixed
            if not broken(start, stop):
                self.measure(item, spans, solo, mixed)
                link(item, last, edit, lookup, broken)
                history.compare(item)
            elif edit.get("question_id"):
                item["stale"] = True
            result.append(item)
            lookup[item["id"]] = item
            last = item
        self.cache = (low, high, edits["rev"], result)
        return result


class Conversation:
    def __init__(self):
        self.segments = defaultdict(Segment)

    def append(self, row):
        if row["topic"] in (
            "audio.vad",
            "audio.prosody",
            "audio.expression",
            "speech.text",
            "system.quality",
        ):
            self.segments[row["segment_id"]].append(row)

    def read(self, begin, end, edits):
        turns = [
            r
            for seg, stream in self.segments.items()
            for r in stream.read(seg, end, edits)
            if r["end_ms"] > begin
        ]
        return sorted(turns, key=lambda r: (r["start_ms"], r["segment_id"], r["id"]))
