"""Incremental timeline. Keep one columnar projection and only return visible extrema."""

from __future__ import annotations

import math
from array import array
from bisect import bisect_right

import numpy as np

from .analysis.review import current_turns
from .analysis.turns import Conversation
from .contracts import ServiceError
from .vision.temporal import RECOVERY_MS, TRANSIENT, preferred

TOPICS = (
    "face.au",
    "face.action",
    "body.action",
    "body.motion",
    "face.expression",
    "audio.prosody",
    "audio.vad",
    "audio.expression",
    "user.marker",
    "speech.text",
    "system.quality",
)
NAN = float("nan")
# Wire order shared with desktop/src/expressionChart.ts. These are simultaneous
# scores, so selecting each channel's extrema separately would distort the mix.
EMOTIONS = ("neutral", "happy", "surprise", "sad", "angry", "fear", "disgust")


class Columns:
    """Append-only sampled values. A missing observation explicitly breaks a line."""

    def __init__(self):
        self.times = array("q")
        self.ends = array("q")
        self.values = {}
        self.ordered = True
        self.max_span = 0

    def append(self, t, u, values):
        if self.times and t < self.times[-1]:
            self.ordered = False
        self.max_span = max(self.max_span, u - t)
        for k in values:
            if k not in self.values:
                self.values[k] = array("d", [NAN]) * len(self.times)
        self.times.append(t)
        self.ends.append(u)
        for k, col in self.values.items():
            val = values.get(k)
            col.append(NAN if val is None else val)

    def order(self):
        if self.ordered:
            return
        indices = np.argsort(np.frombuffer(self.times, dtype=np.int64), kind="stable")
        for col in [self.times, self.ends, *self.values.values()]:
            data = np.frombuffer(col, dtype=np.int64 if col.typecode == "q" else np.float64)
            data[:] = data[indices]
        self.ordered = True
        return indices

    def absorb(self, other, offset=0):
        """Include a newly matched trajectory without rereading the journal."""
        n, m = len(self.times), len(other.times)
        for key in self.values.keys() | other.values.keys():
            if key not in self.values:
                self.values[key] = array("d", [NAN]) * n
            if key not in other.values:
                self.values[key].extend(array("d", [NAN]) * m)
            elif key == "_identity" and offset:
                self.values[key].extend(x + offset for x in other.values[key])
            else:
                self.values[key].extend(other.values[key])
        self.times.extend(other.times)
        self.ends.extend(other.ends)
        self.max_span = max(self.max_span, other.max_span)
        self.ordered = False

    def reduce(self, key, begin, end, pixels, smooth):
        self.order()
        times = np.frombuffer(self.times, dtype=np.int64)
        lo, hi = times.searchsorted((begin - self.max_span, end))
        if hi <= lo:
            return []
        vals = self.values.get(key)
        if not vals:
            return [[int(times[lo]), None]]
        t = times[lo:hi]
        u = np.frombuffer(self.ends, dtype=np.int64)[lo:hi]
        v = np.frombuffer(vals, dtype=np.float64)[lo:hi]
        mask = (t >= begin) | (u > begin)
        # Expression curves may contain multiple people, or a transition
        # between the warm-up and temporal classifier. Smooth within a run.
        identity = self.values.get("_identity") if smooth else None
        runs = np.frombuffer(identity, dtype=np.float64)[lo:hi][mask] if identity else None
        t, v = t[mask], v[mask]
        if not t.size:
            return []
        if len(t) > pixels * 2:
            # Keep both extrema in chronological order. One missing reading creates a visible break.
            group = (
                np.floor((t - begin) * (pixels / (end - begin))).astype(np.int32).clip(0, pixels - 1)
            )
            i = np.r_[0, np.nonzero(np.diff(group))[0] + 1]
            bins = group[i]
            low = np.full(pixels, NAN)
            high = np.full(pixels, NAN)
            low[bins] = np.minimum.reduceat(v, i)
            high[bins] = np.maximum.reduceat(v, i)
            missing = np.isnan(low[group])
            left = np.full(pixels, len(t))
            right = np.full(pixels, len(t))
            idx = np.arange(len(t))
            lo = (v == low[group]) | (missing & np.isnan(v))
            hi = v == high[group]
            np.minimum.at(left, group[lo], idx[lo])
            np.minimum.at(right, group[hi], idx[hi])
            selected = np.unique(np.r_[left, right])
            selected = selected[selected < len(t)]
            t, v = t[selected], v[selected]
            if runs is not None:
                runs = runs[selected]
        result = []
        prev = None
        for index, (stamp, num) in enumerate(zip(t.tolist(), v.tolist())):
            if math.isnan(num):
                prev = None
                num = None
            elif smooth:
                if prev and stamp - prev[0] < 400 and (runs is None or runs[index] == runs[index - 1]):
                    num = num * 0.36 + prev[1] * 0.64
                prev = (stamp, num)
            result.append([stamp, num])
        return result


class Bands(Columns):
    def __init__(self):
        super().__init__()
        self.names = []

    def distribution(self, begin, end, pixels):
        if "_identity" not in self.values:
            return []
        self.order()
        times = np.frombuffer(self.times, dtype=np.int64)
        left, right = times.searchsorted((begin, end))
        left = max(0, left - 1)
        if right <= left:
            return []
        starts = times[left:right]
        # A point describes the following sampling interval, within its TTL.
        stops = np.minimum(starts + 500, end)
        stops[:-1] = np.minimum(stops[:-1], starts[1:])
        if right == len(times):
            stops[-1] = min(stops[-1], max(starts[-1] + 1, self.ends[right - 1]))
        if stops[0] <= begin:
            starts, stops = starts[1:], stops[1:]
            left += 1
        if not len(starts):
            return []
        tracks = np.frombuffer(self.values["_identity"], dtype=np.float64)[left:right]
        temporal = np.frombuffer(self.values["_temporal"], dtype=np.float64)[left:right] == 1
        estimated = self.values.get("_estimated")
        trend = estimated is not None
        if trend:
            estimated = np.frombuffer(estimated, dtype=np.float64)[left:right] == 1
        scores = np.column_stack(
            [np.frombuffer(self.values[key], dtype=np.float64)[left:right] for key in EMOTIONS]
        )
        # Preserve the seven chart positions. The flag tells the client that the
        # surprise slot is unused, while the per-metric curve remains missing.
        scores[temporal, EMOTIONS.index("surprise")] = 0
        starts = np.maximum(starts, begin)
        if len(starts) > pixels:
            bins = (starts - begin) * pixels // (end - begin)
            boundary = (np.diff(bins) != 0) | np.diff(temporal)
            if trend:
                # A single missing sample must not erase several seconds of a
                # zoomed-out interview. Split on actual gaps and shot boundaries.
                run = np.nan_to_num(tracks, nan=-1)
                boundary |= (np.diff(run) != 0) | (starts[1:] > stops[:-1])
            first = np.r_[0, np.flatnonzero(boundary) + 1]
            last = np.r_[first[1:] - 1, len(starts) - 1]
            low = np.minimum.reduceat(tracks, first)
            high = np.maximum.reduceat(tracks, first)
            tracks = np.where(low == high, low, NAN)
            weights = (stops - starts).clip(min=1)
            scores = np.add.reduceat(scores * weights[:, None], first, axis=0)
            scores /= np.add.reduceat(weights, first)[:, None]
            # Never draw a continuous band across a missing time interval.
            breaks = np.r_[starts[1:] > stops[:-1], False]
            tracks[np.add.reduceat(breaks.astype(int), first) > breaks[last]] = NAN
            starts, stops = starts[first], stops[last]
            temporal = temporal[first]
            if trend:
                estimated = np.logical_or.reduceat(estimated, first)
        if trend:
            return [
                [t, u, None]
                if math.isnan(track)
                else [t, u, values, self.names[int(track)], used, int(track), filled]
                for t, u, values, track, used, filled in zip(
                    starts.tolist(),
                    stops.tolist(),
                    scores.round(6).tolist(),
                    tracks.tolist(),
                    temporal.tolist(),
                    estimated.tolist(),
                    strict=True,
                )
                if t < u
            ]
        return [
            [t, u, None]
            if math.isnan(track)
            else [t, u, values, self.names[int(track)], True]
            if used
            else [t, u, values, self.names[int(track)]]
            for t, u, values, track, used in zip(
                starts.tolist(),
                stops.tolist(),
                scores.round(6).tolist(),
                tracks.tolist(),
                temporal.tolist(),
            )
            if t < u
        ]


class Trend(Bands):
    """Display-only, incremental smoothing at capture cadence, before pixel binning."""

    def __init__(self):
        super().__init__()
        self.last = None
        self.missing_at = None
        self.pending = []

    def join(self, other):
        self.absorb(other, len(self.names))
        self.names.extend(other.names)
        self.last = self.missing_at = None
        self.pending.clear()

    def interrupt(self, segment, t, track=None):
        if self.last is None:
            return
        (last_segment, last_track), before = self.last[:2]
        if last_segment != segment or track not in (None, last_track) or before >= t:
            return
        # Multi-face cuts and capture drops may have a quality event only.
        self.last = self.missing_at = None
        self.pending.clear()
        if self.times[-1] < t:
            self.append(t, t, {})

    def order(self):
        # A later seek can append earlier media timestamps. Retain indices of
        # this run's missing samples only; never fill a different seek's rows.
        order = super().order()
        if order is not None and self.pending:
            self.pending = [int(np.flatnonzero(order == i)[0]) for i in self.pending]

    def sample(self, row, scores, temporal, speaking):
        t, u = row["start_ms"], row["end_ms"]
        key = (row["segment_id"], row["track_id"])
        if self.last and (self.last[0] != key or not 0 < t - self.last[1] <= RECOVERY_MS):
            self.last = self.missing_at = None
            self.pending.clear()
        if not scores:
            if self.last and row.get("reason") in TRANSIENT:
                if self.missing_at is None:
                    self.missing_at = t
                self.pending.append(len(self.times))
            else:
                self.last = self.missing_at = None
                self.pending.clear()
            self.append(t, u, {})
            return

        values = [float(scores.get(k, 0)) for k in EMOTIONS]
        if temporal:
            values[2] = 0.0
        total = sum(values)
        if not total > 0:
            self.last = self.missing_at = None
            self.pending.clear()
            self.append(t, u, {})
            return
        values = [v / total for v in values]
        gap = t - self.missing_at if self.missing_at is not None else 0
        if not self.last or gap > 200:
            self.names.append(key[1] or "")
        run = len(self.names) - 1
        if self.last:
            _, before, prior, was_temporal = self.last
            if temporal and not was_temporal:
                # Conv16 has no surprise class. Transfer only the relative
                # distribution of the six shared classes, never a seventh score.
                common = sum(prior) - prior[2]
                prior = (
                    [v / common if i != 2 else 0.0 for i, v in enumerate(prior)]
                    if common > 0.01
                    else values
                )
            quality = row.get("quality")
            trust = max(0.25, min(1.0, quality if quality is not None else 1.0))
            # Half-life in media time, independent of refresh and zoom. Damp
            # weak frames, articulation and the first frame after a dropout.
            half_life = 320 if temporal else 260
            if speaking:
                half_life *= 1.25
            dt = t - before
            if gap:
                dt = min(dt, 150)
            if gap > 200:
                trust *= 0.6
            alpha = 1 - 2 ** (-dt * trust / half_life)
            values = [a + alpha * (b - a) for a, b in zip(prior, values, strict=True)]
            if 0 < gap <= 200:
                # Require both endpoints; never extrapolate at the live edge.
                for i in self.pending:
                    if not before < self.times[i] < t:
                        continue
                    fraction = (self.times[i] - before) / (t - before)
                    for k, a, b in zip(EMOTIONS, prior, values, strict=True):
                        self.values[k][i] = a + fraction * (b - a)
                    self.values["_identity"][i] = run
                    self.values["_temporal"][i] = temporal
                    self.values["_estimated"][i] = 1
        self.append(
            t,
            u,
            dict(zip(EMOTIONS, values, strict=True), _identity=run, _temporal=temporal, _estimated=0),
        )
        self.last = key, t, values, temporal
        self.missing_at = None
        self.pending.clear()

    @staticmethod
    def curve(bands, metric):
        # Use the same bins for both charts. An alias may identify the same
        # person across two cuts, but the original runs must stay disconnected.
        index = EMOTIONS.index(metric)
        series = []
        previous = None
        for point in bands:
            t, u, scores = point[:3]
            if scores is None or (metric == "surprise" and point[4]):
                series.append([t, None])
                previous = None
                continue
            if previous and previous != (t, point[5]):
                series.append([previous[0], None])
            series.append([t, scores[index]])
            previous = u, point[5]
        return series


class Expressions(Bands):
    def __init__(self):
        super().__init__()
        self.tracks = {}
        self.trend = Trend()
        self.transitions = []
        self.previous = self.candidate = None
        self.since = self.seen = self.stable_at = -1
        self.identity = None

    def join(self, other):
        self.trend.join(other.trend)
        offset = len(self.names)
        self.absorb(other, offset)
        self.names.extend(other.names)
        self.tracks.update({k: v + offset for k, v in other.tracks.items()})
        self.transitions.extend(other.transitions)
        self.transitions.sort(key=lambda r: r["start_ms"])
        # The same person on the next shot is not a continuous expression.
        self.identity = None

    def transition(self, row, identity, top):
        # Decide on original samples, never on the downsampled chart. Require a
        # sustained new top label and a recent, stable previous one on this face.
        at = row["start_ms"]
        if not top or self.identity != identity or not 0 <= at - self.seen <= 500:
            self.previous = self.candidate = None
        self.identity, self.seen = identity, at
        if not top:
            return
        if self.candidate != top:
            self.candidate, self.since = top, at
        if at - self.since < 350:
            return
        if self.previous and self.previous != top and self.since - self.stable_at <= 500:
            self.transitions.append(
                dict(
                    segment_id=identity[0],
                    track_id=identity[1],
                    start_ms=self.since,
                    end_ms=at,
                    previous=self.previous,
                    name=top,
                    event_id=row["event_id"],
                    rev=row["rev"],
                )
            )
        self.previous, self.stable_at = top, at

    def sample(self, row, *, single_frame=False, speaking=False):
        d = row["data"]
        reading = d if single_frame else preferred(d)
        temporal = reading is not d
        identity = (row["segment_id"], row["track_id"], temporal)
        if identity not in self.tracks:
            self.tracks[identity] = len(self.names)
            self.names.append(row["track_id"] or "")
        scores = reading.get("scores") if row["status"] == "ok" else None
        self.trend.sample(row, scores, temporal, speaking)
        # A warm-up ending is not an expression change.
        self.transition(row, identity, reading.get("top") if scores else None)
        values = {}
        if scores:
            values = {key: scores.get(key, 0) for key in EMOTIONS}
            if temporal:
                values["surprise"] = None
            values.update(
                arousal=d.get("arousal"),
                valence=d.get("valence"),
                _identity=self.tracks[identity],
                _temporal=temporal,
            )
        self.append(row["start_ms"], row["end_ms"], values)


class Projection:
    """Keep high-rate curves compact. Never copy face geometry, audio or pixels."""

    def __init__(self, sid, segment, track, multi=False, confirmed=False):
        self.sid, self.segment, self.track = sid, segment, track
        self.multi = multi
        self.topics = (*TOPICS, "face.box") if multi else TOPICS
        self.faces = {}
        self.aliases = {}
        self.tracks = {}
        self.seq = 0
        self.au = Columns()
        self.expression = Expressions()
        self.single_frame = Expressions()
        self.sound = Columns()
        self.speech = []
        self.confirmed = confirmed and not multi
        self.voiced = {}
        self.gaps = []
        self.intervals = {}
        self.arm_spans = []
        self.last_arm = {}
        self.segments = {}
        self.conversation = Conversation()
        self.response_cache = None
        self.checked_version = None
        self.checked_faces = {}

    def group_faces(self, aliases):
        if aliases == self.aliases:
            return
        self.aliases = aliases
        self.checked_faces.clear()
        for src, root in aliases.items():
            source = self.tracks.pop(src, None)
            if source is not None:
                if root not in self.tracks:
                    self.tracks[root] = {**source, "id": root}
                else:
                    target = self.tracks[root]
                    target["frames"] += source["frames"]
                    target["start_ms"] = min(target["start_ms"], source["start_ms"])
                    target["last_ms"] = max(target["last_ms"], source["last_ms"])
            if src not in self.faces:
                continue
            part = self.faces.pop(src)
            if root not in self.faces:
                self.faces[root] = part
            else:
                au, exp, single = self.faces[root]
                au.absorb(part[0])
                exp.join(part[1])
                single.join(part[2])

    def append(self, row):
        topic, t, u, d = row["topic"], row["start_ms"], row["end_ms"], row["data"]
        self.conversation.append(row)
        if topic != "user.marker":
            span = self.segments.setdefault(row["segment_id"], [t, t + 1])
            span[0] = min(span[0], t)
            span[1] = max(span[1], u, t + 1)
        ok = row["status"] == "ok"
        au, expression, single = self.au, self.expression, self.single_frame
        if topic.startswith(("face.", "body.")):
            key = self.aliases.get(row["track_id"], row["track_id"])
            if self.multi and key:
                if ok:
                    item = self.tracks.setdefault(key, dict(id=key, start_ms=t, last_ms=t, frames=0))
                    item["last_ms"] = max(item["last_ms"], t)
                    if topic == "face.box":
                        item["frames"] += 1
                if key not in self.faces:
                    self.faces[key] = (Columns(), Expressions(), Expressions())
                au, expression, single = self.faces[key]
            elif self.track and key != self.track:
                return
        if topic == "body.motion" and ok and row["track_id"]:
            self._arm_movement(row)
        elif topic == "face.expression":
            spans = self.voiced.get(row["segment_id"], ())
            pos = bisect_right(spans, (t, math.inf))
            speaking = pos > 0 and t < spans[pos - 1][1]
            expression.sample(row, speaking=speaking)
            single.sample(row, single_frame=True, speaking=speaking)
        elif topic == "face.au":
            au.append(t, u, d.get("values", {}) if ok else {})
        elif topic == "audio.prosody":
            self.sound.append(t, u, dict(pitch=d.get("f0_hz"), energy=d.get("rms_dbfs")) if ok else {})
        elif topic == "audio.vad" and ok and d.get("speech"):
            if self.confirmed:
                spans = self.voiced.setdefault(row["segment_id"], [])
                if spans and spans[-1][0] <= t <= spans[-1][1] + 1:
                    spans[-1] = (spans[-1][0], max(spans[-1][1], u))
                else:
                    spans.insert(bisect_right(spans, (t, u)), (t, u))
            if self.speech and self.speech[-1][0] <= t <= self.speech[-1][1] + 1:
                self.speech[-1][1] = max(self.speech[-1][1], u)
            else:
                self.speech.append([t, u])
        elif topic == "system.quality" and row["status"] in ("gap", "unavailable", "ambiguous"):
            reason = row.get("reason")
            if reason in {
                "scene_cut",
                "face_uncertain",
                "frames_dropped",
                "late_frame",
                "track_changed",
            }:
                track = row.get("track_id") if reason == "track_changed" else None
                for _, preferred_view, frames in (
                    self.faces.values() if self.multi else [(au, expression, single)]
                ):
                    for source in (preferred_view, frames):
                        source.trend.interrupt(row["segment_id"], t, track)
            if (
                self.gaps
                and self.gaps[-1][2] == reason
                and self.gaps[-1][0] <= t <= self.gaps[-1][1] + 400
            ):
                self.gaps[-1][1] = max(self.gaps[-1][1], u)
            else:
                self.gaps.append([t, u, reason])
        elif topic in ("face.action", "body.action", "user.marker", "audio.expression", "speech.text"):
            prev = self.intervals.get(row["event_id"])
            if prev is None or row["rev"] > prev["rev"]:
                self.intervals[row["event_id"]] = row

    def _arm_movement(self, row):
        # Display only. Speed is measured in shoulder widths per second.
        # A rapid onset can continue at lower speed, never across a missing
        # sample, a camera cut, another raw track or another segment.
        data = row["data"]
        start, end = data["from_ms"], row["start_ms"]
        key = row["segment_id"], row["track_id"]
        last = self.last_arm.get(key)
        if not data.get("joints") or not 100 <= end - start <= 450:
            return
        distance = data["arm_speed"] * (end - start) / 1000
        if last and last["end_ms"] == start and distance >= 0.14:
            last["end_ms"] = end
        elif distance >= 0.30:
            span = {
                "segment_id": key[0],
                "track_id": key[1],
                "seq": row["seq"],
                "event_id": "arm-" + row["event_id"],
                "start_ms": start,
                "end_ms": end,
            }
            self.arm_spans.append(span)
            self.last_arm[key] = span

    def refresh(self, store, wm):
        if self.seq >= wm:
            return
        where = "sid=? AND seq>? AND seq<=? AND topic IN (" + ",".join("?" for _ in self.topics) + ")"
        if self.segment is not None:
            where += " AND seg=?"
        # Page by commit order. This also incorporates late transcript segments and manual marks.
        sql = " UNION ALL ".join(
            f"SELECT * FROM {table} NOT INDEXED WHERE {where}" for table in ("events", "transient")
        )
        while self.seq < wm:
            args = [self.sid, self.seq, wm, *self.topics]
            if self.segment is not None:
                args.append(self.segment)
            with store.lock:
                page = store.db.execute(sql + " ORDER BY seq LIMIT 512", args + args).fetchall()
                rows = [store.row(r) for r in page]
            store.add_temporal(self.sid, rows)
            for row in rows:
                self.append(row)
                self.seq = row["seq"]
            if len(page) < 512:
                self.seq = wm

    def view(self, begin, end, pixels, au, metric, smoothing, selected=None, single_frame=False):
        series = {}
        selected = self.aliases.get(selected, selected)
        if self.multi and selected not in self.tracks:
            selected = next(iter(self.tracks), None)
        units, preferred_view, single = self.faces.get(
            selected, (self.au, self.expression, self.single_frame)
        )
        expression = single if single_frame else preferred_view
        emotions = expression.distribution(begin, end, pixels)
        trend = expression.trend.distribution(begin, end, pixels) if smoothing else None
        for k, c, key in (
            ("au", units, au),
            ("expression", single if metric in ("valence", "arousal") else expression, metric),
            ("pitch", self.sound, "pitch"),
            ("energy", self.sound, "energy"),
        ):
            if k == "expression" and smoothing and key in EMOTIONS:
                pts = Trend.curve(trend, key)
            else:
                pts = c.reduce(key, begin, end, pixels, smoothing)
            if pts:
                series[k] = pts

        def visible(t, u):
            return t < end and (u > begin or t == u == begin)

        def person(row):
            track = row.get("track_id")
            if track in self.aliases:
                return {**row, "track_id": self.aliases[track], "source_track_id": track}
            return row

        transcript = []
        events = []
        marker_times = []
        for row in sorted(self.intervals.values(), key=lambda r: (r["start_ms"], r["event_id"])):
            row = person(row)
            # The player scrubber spans the entire file, including unanalysed gaps.
            if row["topic"] == "user.marker" and row["status"] == "ok":
                marker_times.append(row["start_ms"])
            if (
                self.multi
                and row["topic"] in ("face.action", "body.action")
                and row["track_id"] != selected
            ):
                continue
            if row["status"] == "ok" and visible(row["start_ms"], row["end_ms"]):
                (transcript if row["topic"] == "speech.text" else events).append(row)
        if self.aliases:
            for point in emotions + (trend or []):
                if len(point) > 3:
                    point[3] = self.aliases.get(point[3], point[3])
        return dict(
            series=series,
            segments=self.segments.copy(),
            face_track=selected,
            face_tracks=sorted(self.tracks.values(), key=lambda r: (r["start_ms"], r["id"])),
            emotions=emotions,
            trend=trend,
            transitions=[
                person(m)
                for m in expression.transitions
                if begin <= m["start_ms"] and m["end_ms"] <= end
            ],
            speech=[list(s) for s in self.speech if visible(s[0], s[1])],
            gaps=[list(s) for s in self.gaps if visible(s[0], s[1])],
            events=events,
            arm_movements=[
                person(span.copy())
                for span in self.arm_spans
                if visible(span["start_ms"], span["end_ms"])
                and (not self.multi or self.aliases.get(span["track_id"], span["track_id"]) == selected)
            ],
            marker_times=marker_times,
            transcript=transcript,
            watermark_seq=self.seq,
        )


def projection(store, info, segment, track=None):
    """Caller holds view_lock. One pass supplies the curves and conversation."""
    sid = info["id"]
    multi = info.get("request", {}).get("subject") == "multi"
    key = None if multi else track
    p = store.projection
    if p is None or (p.sid, p.segment, p.track) != (sid, segment, key):
        confirmed = info.get("request", {}).get("attribution") == "confirmed_single"
        p = store.projection = Projection(sid, segment, key, multi, confirmed)
    p.group_faces(info.get("face_aliases", {}))
    p.refresh(store, info["watermark_seq"])
    return p


def overview(
    store,
    sid,
    begin=0,
    end=None,
    pixels=1400,
    segment=None,
    track=None,
    au="AU12",
    metric="happy",
    smoothing=False,
    single_frame=False,
):
    with store.view_lock:
        info = store.session(sid)
        end = end if end is not None else max(info.get("duration_ms", 0), info["progress_ms"]) + 1
        pixels = max(32, min(4000, int(pixels)))
        if begin < 0 or end <= begin:
            raise ServiceError("INVALID_RANGE", "所选范围无效。", 422)
        p = projection(store, info, segment, track)
        view = p.view(begin, end, pixels, au, metric, smoothing, track, single_frame)
        edits = store.turn_edits(sid)
        view["turns"] = current_turns(store, p, begin, end, edits)
        view["edit_rev"] = edits["rev"]
        return view
