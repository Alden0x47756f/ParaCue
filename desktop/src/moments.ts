import { tr } from './i18n.svelte'
import { describe, eventTime, zh, type MetricKey, type Overview, type Turn } from './api'
import type { Span } from './coverage'
import { bodyRecords } from './body'
import { sourceTrack } from './faceGroups'
import { editedMembers, playbackRows, splitCaption } from './presentation'

export type Cue = {
  id: string
  segment: number
  at: number
  start: number
  end: number
  face?: string
  source?: string
  body?: boolean
  kind: 'action' | 'expression' | 'marker' | 'sound'
  text: string
  minor?: boolean
  strength?: number
}

export type Moment = {
  id: string
  segment: number
  at: number
  start: number
  end: number
  title: string
  quote?: string
  cues: Cue[]
  turn?: Turn
  question?: Turn
  previous?: Turn
  next?: Turn
}

export const metricName: Record<MetricKey, string> = {
  pitch: '音高',
  energy: '音量',
  rate: '语速',
  response: '回答间隔',
}
export function measure(key: MetricKey, v: number, delta = false) {
  const sign = delta && v > 0 ? '+' : ''
  if (key === 'response') return sign + (v / 1000).toFixed(2) + tr(' 秒')
  if (key === 'energy') return sign + v.toFixed(1) + (delta ? ' dB' : ' dBFS')
  if (key === 'rate') return sign + v.toFixed(1) + tr(' 字/秒')
  return sign + Math.round(v) + ' Hz'
}
export function voiceChange(t: Turn) {
  for (const k of ['response', 'pitch', 'energy', 'rate'] as const) {
    const v = t.metrics[k]
    if (v?.changed && v.delta != null) return tr(metricName[k]) + ' ' + measure(k, v.delta, true)
  }
  const m = t.contour
  if (!m) return ''
  return m.key === 'pitch'
    ? m.to > m.from
      ? tr('音高上扬')
      : tr('音高下降')
    : m.to > m.from
      ? tr('声音变响')
      : tr('声音变轻')
}

export function turnPause(t: Turn) {
  if (t.overlap_ms != null) return tr('重叠 ') + measure('response', t.overlap_ms)
  if (t.latency_ms != null) return tr('间隔 ') + measure('response', t.latency_ms)
  return ''
}

export function boundFace(turn: Turn, cue: Cue) {
  return (
    cue.face &&
    !turn.stale &&
    turn.face_id === cue.face &&
    turn.face_ranges?.some(([a, b]) =>
      cue.body ? a <= cue.start && cue.end <= b : a <= cue.at && cue.at < b,
    )
  )
}

function row(id: string, segment: number, at: number, start: number, end: number): Moment {
  return { id, segment, at, start, end, title: '', cues: [] }
}
function describeMoment(m: Moment, includeVoice = true) {
  const events = m.cues.filter((c) => !c.minor)
  const faces = new Set(events.flatMap((c) => (c.face ? [c.face] : [])))
  const unique = [
    ...new Set(events.map((c) => (c.face && faces.size > 1 ? c.face.toUpperCase() + ' ' + c.text : c.text))),
  ]
  const sound = includeVoice && m.turn && voiceChange(m.turn)
  if (m.question) {
    m.title = m.question.text
    m.at = m.turn!.start_ms
  } else if (unique.length) {
    // Keep short reversals and simultaneous audio legible in one line.
    const first = events[0],
      second = events[1]
    if (
      first.kind === 'expression' &&
      second?.kind === 'expression' &&
      first.face === second.face &&
      first.source === second.source &&
      first.text.split(' → ').reverse().join(' → ') === second.text
    ) {
      m.title =
        first.text.split(' → ')[0] + ' → ' + first.text.split(' → ')[1] + ' → ' + first.text.split(' → ')[0]
    } else if (sound && first.face && unique.length === 1) {
      m.title = unique[0] + tr('、') + sound
    } else m.title = unique.slice(0, 2).join(tr('、'))
    m.at = events[0].at
  } else if (sound) {
    m.title = sound
    m.at = m.turn?.contour?.at_ms ?? m.start
  } else if (m.cues.length > 1) {
    m.title = tr('眨眼 × ') + m.cues.length
  }
  return m
}

export function collectMoments(view: Overview, ranges?: Span[]) {
  const all: Moment[] = []
  const turns = new Map<string, Moment>()
  const perSegment = new Map<number, Moment[]>()
  for (const t of view.turns ?? []) {
    const m = row(t.id, t.segment_id, t.start_ms, t.start_ms, t.end_ms)
    m.turn = t
    const list = perSegment.get(t.segment_id) ?? []
    const previous = list.at(-1)
    if (
      previous &&
      t.start_ms - previous.end <= 8000 &&
      (!ranges || ranges.some(([a, b]) => a <= previous.start && t.end_ms <= b))
    ) {
      previous.next = t
      m.previous = previous.turn
    }
    list.push(m)
    perSegment.set(t.segment_id, list)
    if (t.question_id) {
      const other = turns.get(t.question_id)
      if (
        other?.segment === m.segment &&
        (!ranges || ranges.some(([a, b]) => a <= other.start && m.end <= b))
      )
        m.question = other.turn
    }
    turns.set(t.id, m)
    all.push(m)
  }
  const cues: Cue[] = []
  // A revised hold is one observation, including in a grouped moment and
  // its turn details. Keep the overview's order for simultaneous cues.
  const actions = new Set(bodyRecords(view.events, view.face_track ?? '', null))
  for (const ev of view.events) {
    if (ev.topic === 'body.action' && !actions.delete(ev)) continue
    const { event_id: id, segment_id: segment = 0, start_ms: start, end_ms: end } = ev
    if (ev.topic === 'user.marker') {
      const stamp = row(id, segment, start, start, Math.max(end, start + 1))
      stamp.cues.push({ id, segment, at: start, start, end, kind: 'marker', text: describe(ev) || tr('标记') })
      all.push(stamp)
    } else if (ev.topic === 'face.action' || ev.topic === 'body.action') {
      cues.push({
        id,
        segment,
        at: eventTime(ev),
        start,
        end,
        kind: 'action',
        body: ev.topic === 'body.action',
        text: zh(ev.data.kind),
        face: ev.track_id ?? undefined,
        source: sourceTrack(ev) ?? undefined,
        minor: ev.data.kind === 'blink',
        strength: ev.data.strength,
      })
    } else if (ev.topic === 'audio.expression') {
      const label = describe(ev)
      if (label && label !== zh('neutral'))
        cues.push({ id, segment, at: start, start, end, kind: 'sound', text: label })
    }
  }
  for (const shift of view.transitions ?? []) {
    cues.push({
      id: 'shift-' + shift.event_id,
      segment: shift.segment_id,
      at: shift.start_ms,
      start: shift.start_ms,
      end: shift.end_ms,
      kind: 'expression',
      text: zh(shift.previous) + ' → ' + zh(shift.name),
      face: shift.track_id,
      source: sourceTrack(shift) ?? undefined,
    })
  }
  // A conversation turn can grow for minutes. Keep its edit identity intact,
  // but group changes by the same timed subtitle fragments as the player.
  const captions = new Map<number, { start: number; end: number; text: string }[]>()
  for (const r of playbackRows(view.transcript, editedMembers(view.turns))) {
    if (r.status !== 'ok' || !r.data.text) continue
    const seg = r.segment_id ?? 0
    const list = captions.get(seg) ?? []
    const parts = splitCaption(r)
    for (const [i, part] of parts.entries()) {
      const end = parts[i + 1]?.start ?? r.end_ms
      if (!ranges || ranges.some(([a, b]) => a <= part.start && part.start < b)) list.push({ ...part, end })
    }
    captions.set(seg, list)
  }
  for (const list of captions.values()) list.sort((a, b) => a.start - b.start)
  function caption(segment: number, at: number) {
    const list = captions.get(segment)
    if (!list) return
    let lo = 0,
      hi = list.length
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (list[mid].start <= at) lo = mid + 1
      else hi = mid
    }
    const part = list[lo - 1]
    if (
      part &&
      at < Math.max(part.end + 360, part.start + 1100) &&
      (!ranges || ranges.some(([a, b]) => a <= part.start && at < b))
    )
      return part
  }
  const splitTurns = new Set<Moment>()
  const rest = new Map<string, Moment>()
  const offset = new Map<number, number>()
  for (const c of cues.sort((a, b) => a.at - b.at)) {
    const list = perSegment.get(c.segment) ?? []
    let i = offset.get(c.segment) ?? 0
    while (i < list.length && list[i].end <= c.at) i++
    offset.set(c.segment, i)
    const here = list[i]
    const attached = here && here.start <= c.at && (!list[i + 1] || list[i + 1].start > c.at)
    if (attached) {
      here.cues.push(c)
      if (
        here.end - here.start <= 1250 &&
        caption(c.segment, here.start) === caption(c.segment, here.end - 1)
      )
        continue
      splitTurns.add(here)
    }
    // Grouped IDs label the same person, never a continuous motion across
    // a new track. Turns still retain each individual cue and its interval.
    const part = caption(c.segment, c.at)
    const key = [c.segment, attached ? here.id : '', c.source || c.face || 'sound'].join('/')
    let nearby = rest.get(key)
    if (
      !nearby ||
      c.at - nearby.cues[0].at > 1250 ||
      (!c.minor &&
        new Set(
          nearby.cues
            .filter((v) => !v.minor)
            .map((v) => v.text)
            .concat(c.text),
        ).size > 2) ||
      caption(c.segment, nearby.cues[0].at) !== part ||
      (ranges && !ranges.some(([a, b]) => a <= nearby!.at && c.at < b))
    ) {
      nearby = row('change-' + c.id, c.segment, c.at, c.start, c.end)
      if (attached) {
        nearby.turn = here.turn
        nearby.previous = here.previous
        nearby.next = here.next
      }
      rest.set(key, nearby)
      all.push(nearby)
    }
    nearby.start = Math.min(nearby.start, c.start)
    nearby.end = Math.max(nearby.end, c.end)
    nearby.cues.push(c)
  }
  const changes: Moment[] = []
  const byId = new Map<string, Moment>()
  for (const m of all) {
    const canonical = turns.get(m.id) === m
    if (splitTurns.has(m)) {
      // The text tab keeps every cue. Only the turn's own question or
      // vocal change should produce an additional entry in the change feed.
      const summary = describeMoment({ ...m, cues: [] })
      m.at = summary.at
      m.title = summary.title
    } else describeMoment(m, canonical)
    byId.set(m.id, m)
    if (canonical) for (const member of m.turn!.members) byId.set(member.id, m)
    for (const c of m.cues) byId.set(c.id, m)
    if (!m.title) continue
    const part = caption(m.segment, m.at)
    m.quote = part?.text ?? (!captions.has(m.segment) ? m.turn?.text : undefined)
    changes.push(m)
  }
  changes.sort((a, b) => a.at - b.at)
  const lines = [...turns.values()].filter((m) => m.turn!.text)
  return { changes, lines, byId }
}

export function replayBounds(m: Moment, low: number, high: number, watched?: Span[]): Span {
  const range = watched?.find(([a, b]) => a <= m.at && m.at < b)
  const from = m.question?.start_ms ?? m.start
  return [Math.max(low, range?.[0] ?? 0, from - 400), Math.min(high, range?.[1] ?? high, m.end + 550)]
}

export function quoteBounds(turns: Turn[], segment: number, start: number, end: number): Span {
  let from = start,
    to = end
  for (const t of turns) {
    if (t.segment_id !== segment || !t.text || t.start_ms >= end || t.end_ms <= start) continue
    from = Math.min(from, t.start_ms)
    to = Math.max(to, t.end_ms)
  }
  return to - from <= 600000 ? [from, to] : [start, end]
}
