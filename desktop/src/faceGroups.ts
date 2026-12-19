import type { Signal } from './api'

// A display ID can span several independent tracks. Only the original ID
// identifies a continuous source for short-lived cues.
export function sourceTrack(row?: Pick<Signal, 'track_id' | 'source_track_id'>) {
  return row?.source_track_id ?? row?.track_id
}

export function atCurrentTrack(row: Signal | undefined, box: Signal | undefined) {
  if (
    row &&
    box?.track_id &&
    ((row.segment_id ?? 0) !== (box.segment_id ?? 0) || sourceTrack(row) !== sourceTrack(box))
  )
    return
  return row
}

type FaceTrack = { id: string; frames: number; start_ms: number; last_ms: number }

export function visibleChoices(
  tracks: FaceTrack[],
  confirmed: string[] | undefined,
  selected: string,
  visible: { id: string }[],
) {
  const known = new Set(confirmed)
  const verified = tracks.some((t) => known.has(t.id))
  if (!verified && tracks.length <= 4) return tracks
  const stable = tracks.filter(
    (t) =>
      t.id === selected ||
      visible.some((b) => b.id === t.id) ||
      (verified ? known.has(t.id) : t.frames >= 12 || (!t.frames && t.last_ms - t.start_ms >= 400)),
  )
  return stable.length ? stable : tracks
}

export function faceGroupRows(aliases?: Record<string, string>) {
  const map = new Map<string, string[]>()
  const byNumber = (a: string, b: string) => Number(a.slice(1)) - Number(b.slice(1))
  let merged = 0
  for (const [raw, display] of Object.entries(aliases ?? {})) {
    if (!raw || !display || display === raw) continue
    const sources = map.get(display) ?? []
    sources.push(raw.toUpperCase())
    map.set(display, sources)
    merged++
  }
  const groups = Array.from(map, ([id, sources]) => ({
    id: id.toUpperCase(),
    sources: sources.sort(byNumber),
  })).sort((a, b) => byNumber(a.id, b.id))
  return { merged, groups }
}

export function matchingGroups(groups: ReturnType<typeof faceGroupRows>['groups'], query: string) {
  const input = query.trim().toUpperCase()
  if (!input) return groups
  const key = /^\d+$/.test(input) ? 'F' + input : input
  return groups.flatMap((g) =>
    g.id === key ? [g] : g.sources.includes(key) ? [{ id: g.id, sources: [key] }] : [],
  )
}
