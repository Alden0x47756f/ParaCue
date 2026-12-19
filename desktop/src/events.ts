import type { Signal, Topic } from './api'

export function merge(rows: Signal[], next: Signal[]) {
  const ids = new Map<string, Signal>()
  for (const item of [...rows, ...next]) {
    const old = ids.get(item.event_id)
    if (
      !old ||
      (item.rev ?? 1) > (old.rev ?? 1) ||
      ((item.rev ?? 1) === (old.rev ?? 1) && item.seq > old.seq)
    )
      ids.set(item.event_id, item)
  }
  return [...ids.values()].sort((a, b) => a.start_ms - b.start_ms || a.seq - b.seq)
}

export function current(rows: Signal[], now: number) {
  const map: Partial<Record<Topic, Signal>> = {}
  for (const row of rows) {
    if (row.start_ms > now) break
    const point = row.start_ms === row.end_ms
    const ttl =
      row.topic === 'system.quality'
        ? 5000
        : ['face.expression', 'state.expression', 'face.au'].includes(row.topic)
          ? 500
          : ['user.marker', 'speech.text', 'audio.expression', 'face.action', 'body.action'].includes(
                row.topic,
              )
            ? 0
            : 220
    if ((point && now - row.start_ms > ttl) || (!point && row.end_ms <= now)) continue
    map[row.topic] = row
  }
  return map
}

export function groupFaces(rows: Signal[], aliases?: Record<string, string>) {
  if (!aliases || !Object.keys(aliases).length) return rows
  return rows.map((row) => {
    const raw = row.source_track_id ?? row.track_id
    if (
      !raw ||
      !aliases[raw] ||
      !(row.topic.startsWith('face.') || row.topic.startsWith('body.') || row.topic === 'state.expression')
    )
      return row
    return { ...row, track_id: aliases[raw], source_track_id: raw }
  })
}

export function forFace(rows: Signal[], track: string) {
  if (!track) return rows
  return rows.filter(
    (r) =>
      (!r.topic.startsWith('face.') && !r.topic.startsWith('body.') && r.topic !== 'state.expression') ||
      r.track_id === track,
  )
}

export function faceBoxes(rows: Signal[], now: number) {
  const boxes = new Map<string, number[]>()
  for (const r of rows) {
    if (r.start_ms > now) break
    if (r.topic !== 'face.box' || !r.track_id || now - r.start_ms > 220) continue
    if (r.status === 'ok' && r.data.xywh) boxes.set(r.track_id, r.data.xywh)
    else boxes.delete(r.track_id)
  }
  return [...boxes].map(([id, rect]) => ({ id, rect }))
}

export function visible(rows: Signal[], start: number, end: number) {
  return rows.filter(
    (r) => r.start_ms < end && (r.end_ms > start || (r.start_ms === r.end_ms && r.start_ms === start)),
  )
}
