import { tr } from './i18n.svelte'
import { describe, formatTime, type Session, type Signal, type Overview } from './api'
import type { Span } from './coverage'
import { merge } from './events'
import { sourceTrack } from './faceGroups'

// A display-only projection of one committed body.action. Do not invent another
// event id when a seek divides the watched part of one hold into two spans.
export type BodyRow = Signal & { shownSpans?: Span[] }
export type BodyStatus = 'off' | 'unavailable' | 'on'

// Local view only. Keep measured movement separate from named poses in the
// persisted events, reports and exports. Clip it like any other visible interval.
export function withArmMovements(view: Overview, session_id: string): Overview {
  const { arm_movements, ...base } = view
  if (!arm_movements?.length) return base
  const movement = arm_movements.map((span): Signal => ({
    ...span,
    session_id,
    topic: 'body.action',
    status: 'ok',
    source: 'display/arm-speed',
    quality: null,
    data: { kind: 'arm_movement' },
  }))
  return { ...base, events: merge(base.events, movement) }
}

export function bodyStatus(session: Session): BodyStatus {
  if (!session.request.modules.includes('body.action')) return 'off'
  return session.backend?.body?.backend === 'off' ||
    session.failures?.some(([, reason]) => reason === 'body_unavailable')
    ? 'unavailable'
    : 'on'
}

export function visibleBody(row: BodyRow, ranges: Span[]): BodyRow | undefined {
  const shownSpans: Span[] = []
  for (const [a, b] of row.shownSpans ?? [[row.start_ms, row.end_ms]]) {
    for (const [from, to] of ranges) {
      if (from >= b) break
      if (to <= a) continue
      const start = Math.max(a, from),
        end = Math.min(b, to)
      if (start < end) shownSpans.push([start, end])
    }
  }
  if (!shownSpans.length) return
  // The general events/changes lists show the first visible onset. The body
  // history and ribbon retain every visible interval under the same revision.
  const [start_ms, end_ms] = shownSpans[0]
  if (shownSpans.length === 1 && start_ms === row.start_ms && end_ms === row.end_ms && !row.shownSpans)
    return row
  return { ...row, start_ms, end_ms, shownSpans }
}

export function bodyRecords(events: Signal[], face: string, segment: number | null): BodyRow[] {
  const actions = events.filter((e) => e.topic === 'body.action')
  return merge([], actions).filter(
    (e) =>
      e.status === 'ok' &&
      !!e.data.kind &&
      e.end_ms > e.start_ms &&
      (segment === null || (e.segment_id ?? 0) === segment) &&
      (!face || e.track_id === face),
  )
}

export function spansOf(row: BodyRow): Span[] {
  return row.shownSpans ?? [[row.start_ms, row.end_ms]]
}

export function bodyAt(rows: BodyRow[], ms: number, segment: number, rawTrack?: string | null) {
  return rows.findLastIndex(
    (row) =>
      (row.segment_id ?? 0) === segment &&
      (!rawTrack || sourceTrack(row) === rawTrack) &&
      row.start_ms <= ms &&
      spansOf(row).some(([a, b]) => a <= ms && ms < b),
  )
}

// The posture recognizer revises its endpoint at 4 Hz. A live playhead
// is normally already past that point. Never extend the actual interval.
export function bodyReadout(
  rows: BodyRow[],
  ms: number,
  segment: number,
  rawTrack?: string | null,
  live = true,
) {
  const index = bodyAt(rows, ms, segment, rawTrack)
  if (index !== -1) {
    const row = rows[index]
    const interval = row.shownSpans?.find(([a, b]) => a <= ms && ms < b)
    return {
      row: interval ? { ...row, start_ms: interval[0], end_ms: interval[1] } : row,
      recent: false,
    }
  }
  if (!live || !rawTrack) return
  const row = rows.findLast(
    (e) =>
      (e.segment_id ?? 0) === segment &&
      rawTrack === sourceTrack(e) &&
      e.end_ms <= ms &&
      ms - e.end_ms <= 600,
  )
  return row ? { row, recent: true } : undefined
}

export function durationText(start: number, end: number) {
  const ms = end - start
  return ms < 10 ? ms + tr(' 毫秒') : (ms / 1000).toFixed(2) + tr(' 秒')
}

export function bodyTitle(row: Signal, start = row.start_ms, end = row.end_ms) {
  return [
    row.track_id?.toUpperCase(),
    row.source_track_id && row.source_track_id !== row.track_id
      ? tr('原 ') + row.source_track_id.toUpperCase()
      : undefined,
    describe(row),
    formatTime(start) + ' – ' + formatTime(end),
    durationText(start, end),
  ]
    .filter(Boolean)
    .join(' ')
}

export type Block = {
  row: BodyRow
  start: number
  end: number
}

export function bodyBlocks(rows: BodyRow[], low: number, high: number): Block[] {
  return rows
    .flatMap((row) =>
      spansOf(row).flatMap(([start, end]) => (start < high && end > low ? [{ row, start, end }] : [])),
    )
    .sort((a, b) => a.start - b.start || a.end - b.end)
}
