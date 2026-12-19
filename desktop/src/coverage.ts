import { eventTime, type Overview, type Series } from './api'
import { bodyRecords, visibleBody } from './body'

export type Span = [number, number]

// Half-open source-time ranges. A seek changes the next starting point, never
// the already watched intervals. Overlaps on replay are a union, not duplicates.
export function include(ranges: Span[], from: number, to: number): Span[] {
  if (to <= from) return ranges
  const out: Span[] = []
  for (const [a, b] of ranges) {
    if (b < from) out.push([a, b])
    else if (a > to) {
      out.push([from, to])
      from = a
      to = b
    } else {
      from = Math.min(a, from)
      to = Math.max(b, to)
    }
  }
  out.push([from, to])
  return out
}

export function bounds(ranges: Span[], low: number, head: number): Span {
  const active = ranges.filter(([a, b]) => a < head && b > low)
  if (!active.length) return [low, low + 1]
  return [Math.max(low, active[0][0]), Math.min(head, active.at(-1)![1])]
}

export function intersects(ranges: Span[], start: number, end: number) {
  return ranges.some(([a, b]) => a < end && b > start)
}

export function covers(ranges: Span[], start: number, end: number) {
  return ranges.some(([a, b]) => a <= start && end <= b)
}

// A selection on the combined axis may belong to an earlier seek than the playhead.
export function segmentForRange(segments: Overview['segments'], range: Span | null, current: number) {
  if (!range || !segments) return current
  const ids = Object.entries(segments)
    .filter(([, [a, b]]) => a <= range[0] && b >= range[1])
    .map(([id]) => Number(id))
  return ids.includes(current) ? current : (ids.at(-1) ?? current)
}

// While following playback show the last completed analysis until the next
// window arrives. The result cannot jump a seek or reveal an unplayed answer.
export function nearby<T extends { from_ms: number; to_ms: number }>(
  parts: T[],
  at: number,
  ranges?: Span[],
) {
  const current = parts.find(
    (p) => p.from_ms <= at && at < p.to_ms && (!ranges || covers(ranges, p.from_ms, p.to_ms)),
  )
  if (current || !ranges) return current
  return parts.findLast(
    (p) => p.to_ms <= at && at - p.to_ms < p.to_ms - p.from_ms && covers(ranges, p.from_ms, at + 1),
  )
}

// Older sessions may have one stored segment for each seek, in either order.
export function segmentCoverage(segments: Overview['segments'], selected: number | null): Span[] {
  let result: Span[] = []
  for (const [key, [start, stop]] of Object.entries(segments ?? {})) {
    if (selected === null || Number(key) === selected) result = include(result, start, stop)
  }
  return result
}

// Never let a smoothed curve, VAD ribbon or expression band bridge a skipped section.
export function restrict(source: Overview, ranges: Span[]): Overview {
  const crop = <T extends unknown[]>(rows: [number, number, ...T][]) => {
    const out: [number, number, ...T][] = []
    for (const [start, end, ...values] of rows) {
      for (const [a, b] of ranges) {
        if (a >= end) break
        if (b > start) out.push([Math.max(a, start), Math.min(b, end), ...values])
      }
    }
    return out
  }
  const series: Overview['series'] = {}
  const events = source.events.filter(
    (r) => r.topic !== 'body.action' && ranges.some(([a, b]) => a <= eventTime(r) && eventTime(r) < b),
  )
  // A hand may already be near the face when playback resumes. Retain the
  // portion actually watched without drawing across a skipped interval.
  const actions = bodyRecords(source.events, '', null)
  for (const row of actions) {
    const shown = visibleBody(row, ranges)
    if (shown) events.push(shown)
  }
  if (actions.length) events.sort((a, b) => a.start_ms - b.start_ms || a.seq - b.seq)
  for (const [k, rows] of Object.entries(source.series)) {
    const line: Series = []
    let i = 0
    for (const [at, value] of rows) {
      while (i < ranges.length && at >= ranges[i][1]) {
        if (line.length && line.at(-1)![1] != null) line.push([ranges[i][1], null])
        i++
      }
      if (i === ranges.length) break
      if (at >= ranges[i][0]) line.push([at, value])
    }
    series[k] = line
  }
  return {
    ...source,
    transitions: source.transitions?.filter((r) => covers(ranges, r.start_ms, r.end_ms)),
    turns: source.turns?.filter((r) => covers(ranges, r.start_ms, r.end_ms)),
    series,
    emotions: crop(source.emotions ?? []),
    trend: source.trend ? crop(source.trend) : null,
    speech: crop(source.speech),
    gaps: crop(source.gaps),
    events,
    transcript: source.transcript.filter((r) => intersects(ranges, r.start_ms, r.end_ms)),
  }
}
