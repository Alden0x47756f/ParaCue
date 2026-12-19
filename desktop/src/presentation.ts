import { tr } from './i18n.svelte'
import type { Signal, Topic, Turn } from './api'
import { expressionKeys, type ExpressionBin } from './expressionChart'

type Readings = Partial<Record<Topic, Signal>>

export function temporalFor(face: Signal | undefined, singleFrame: boolean) {
  const window = face?.data.temporal
  if (!singleFrame && face?.status === 'ok' && window && window.to_ms === face.start_ms) return window
}

function expressionReading(face: Signal, singleFrame: boolean) {
  const window = temporalFor(face, singleFrame)
  return window ? { ...face, data: { ...face.data, top: window.top, scores: window.scores } } : face
}

// Prefer a local sample to a coarse averaged pixel when inspecting the loaded
// playback window. Stay on the selected face and never carry across a gap.
export function expressionAt(rows: Signal[], now: number, segment: number, singleFrame: boolean) {
  for (let i = rows.length - 1; i >= 0; i--) {
    const r = rows[i]
    if (r.start_ms > now || r.segment_id !== segment) continue
    if (now - r.start_ms > 500 || r.reason === 'scene_cut') break
    if (r.topic !== 'face.expression') continue
    if (r.status !== 'ok') break
    return expressionReading(r, singleFrame)
  }
}

// UI-only tolerance for a late audio packet. Never borrow the next word or
// cross a seek, an explicitly missing block or a discontinuity.
export function displayReadings(
  rows: Signal[],
  exact: Readings,
  now: number,
  segment: number,
  capture = false,
  singleFrame = false,
) {
  const display = { ...exact }
  let pitch: number | undefined
  for (let i = rows.length - 1; i >= 0; --i) {
    const r = rows[i]
    if (r.start_ms > now || r.segment_id !== segment) continue
    if (r.start_ms < now - 600 || r.reason === 'audio_gap') break
    if (r.status !== 'ok') continue
    if (r.topic === 'audio.vad' || r.topic === 'audio.prosody') {
      if (!display[r.topic] && now - r.end_ms <= 155) display[r.topic] = r
      if (r.topic === 'audio.prosody' && r.data.f0_hz && now - r.end_ms <= 155) pitch ??= r.data.f0_hz
    }
  }
  const prosody = display['audio.prosody']
  if (prosody?.status === 'ok' && !prosody.data.f0_hz && pitch && display['audio.vad']?.data.speech) {
    display['audio.prosody'] = { ...prosody, data: { ...prosody.data, f0_hz: pitch } }
  }
  if (capture && !display['audio.expression']) {
    const recent = rows.findLast(
      (r) =>
        r.segment_id === segment &&
        r.start_ms <= now &&
        (r.topic === 'audio.expression' || r.reason === 'audio_gap'),
    )
    if (recent?.topic === 'audio.expression' && recent.status === 'ok' && now - recent.end_ms < 2600)
      display['audio.expression'] = recent
  }
  const box = display['face.box']
  const face = display['face.expression']
  if (face && box && (box.status !== 'ok' || face.track_id !== box.track_id))
    delete display['face.expression']
  // A single missed frame must not clear a whole card. A cut or a change of
  // subject, however, must never inherit the previous person's expression.
  if (
    (face?.reason === 'low_quality' || face?.reason === 'face_lost') &&
    (!box || box.track_id === face.track_id)
  ) {
    for (let i = rows.length - 1; i >= 0; --i) {
      const r = rows[i]
      if (r.start_ms > now || r.segment_id !== segment) continue
      if (r.start_ms < now - 210) break
      if (r.topic !== 'face.expression' && r.topic !== 'face.box') continue
      if (r.track_id !== face.track_id || (r.reason && !['face_lost', 'low_quality'].includes(r.reason)))
        break
      if (r.topic === 'face.expression' && r.status === 'ok') {
        display['face.expression'] = r
        break
      }
    }
  }
  // Keep the journal and exact point intact. Only the expression distribution
  // changes. Valence, arousal, AU and pose always come from the current frame.
  const selected = display['face.expression']
  if (selected) display['face.expression'] = expressionReading(selected, singleFrame)
  const state = display['state.expression']
  const speech = display['audio.expression']
  const reading = display['face.expression']
  if (
    state?.data.attribution === 'confirmed_single' &&
    reading?.status === 'ok' &&
    speech?.status === 'ok' &&
    speech.data.label &&
    state.data.basis?.includes(reading.event_id) &&
    state.data.basis.includes(speech.event_id)
  ) {
    const conflict = reading.data.top !== speech.data.label
    display['state.expression'] = {
      ...state,
      status: conflict ? 'ambiguous' : 'ok',
      reason: conflict ? 'source_conflict' : null,
      data: {
        ...state.data,
        conflict,
        top: conflict ? null : reading.data.top,
        scores: conflict ? {} : reading.data.scores,
      },
    }
  }
  return display
}

type Cue = { start: number; text: string }
const cues = new WeakMap<Signal, Cue[]>()

// Keep the recognizer's original text (including normalized numbers). Use
// aligned token times when available and proportional timing as a fallback.
export function splitCaption(row: Signal): Cue[] {
  const cached = cues.get(row)
  if (cached) return cached
  const text = row.data.text?.trim() || ''
  const { tokens = [], timestamps_ms: times = [] } = row.data
  const duration = row.end_ms - row.start_ms
  const offsets = new Map<number, number>()
  let at = 0
  for (let i = 0; i < Math.min(tokens.length, times.length); i++) {
    const token = tokens[i].replaceAll('▁', '').trim()
    if (!token || token.startsWith('<|')) continue
    const p = text.indexOf(token, at)
    if (p < at || times[i] < row.start_ms || times[i] >= row.end_ms) continue
    offsets.set(p, times[i])
    at = p + token.length
  }
  const result: Cue[] = []
  const boundary = /[。！？!?；;，,、\s]/
  let begin = 0
  while (begin < text.length) {
    let end = begin,
      preferred = -1,
      length = 0
    for (const ch of text.slice(begin)) {
      length += /[\x00-\x7f]/.test(ch) ? 0.5 : 1
      end += ch.length
      if (length >= 9 && boundary.test(ch)) preferred = end
      if (length >= 12 && /[。！？!?]/.test(ch) && text.length - end > 5) break
      if (length >= 26 && text.length - end > 4) {
        if (preferred > begin) end = preferred
        break
      }
    }
    const word = text.slice(begin, end).trim()
    const estimated = row.start_ms + Math.round((duration * begin) / text.length)
    const aligned = offsets.get(begin + text.slice(begin, end).search(/\S/))
    const start = !begin
      ? row.start_ms
      : aligned && Math.abs(aligned - estimated) < 1600
        ? aligned
        : estimated
    const last = result.at(-1)
    if (last && (start - last.start < 850 || row.end_ms - start < 700))
      last.text += (/\s/.test(text[begin - 1]) ? ' ' : '') + word
    else if (word) result.push({ start, text: word })
    begin = end
  }
  cues.set(row, result)
  return result
}

export function speakerLabel(id: string, names?: Record<string, string>) {
  return names?.[id] || tr('发言人 ') + id.slice(1)
}

export function speakerIds(...lists: Signal[][]) {
  const ids = new Set<string>()
  for (const list of lists) {
    for (const row of list) if (row.data.speaker_id) ids.add(row.data.speaker_id)
  }
  return [...ids].sort((a, b) => Number(a.slice(1)) - Number(b.slice(1)))
}

// Render a corrected sentence once, even when it spans several ASR events.
// For a speaker-only edit the original token timings remain valid.
export function editedMembers(lines: Turn[] = []) {
  const index = new Map<string, Turn>()
  for (const t of lines) {
    if (t.edited) for (const m of t.members) index.set(m.id, t)
  }
  return index
}

export function playbackRows(rows: Signal[], edits: Map<string, Turn>) {
  if (!edits.size) return rows
  const displayed = new Set<string>()
  const out: Signal[] = []
  for (const r of rows) {
    const t = edits.get(r.event_id)
    if (!t || r.segment_id !== t.segment_id || r.topic !== 'speech.text') {
      out.push(r)
      continue
    }
    const speaker_id = t.speaker_id ?? undefined
    if (t.text === t.original) out.push({ ...r, data: { ...r.data, speaker_id } })
    else if (!displayed.has(t.id)) {
      displayed.add(t.id)
      out.push({ ...r, start_ms: t.start_ms, end_ms: t.end_ms, data: { text: t.text, speaker_id } })
    }
  }
  return out
}

export function captionAt(
  rows: Signal[],
  now: number,
  segment: number,
  capture: boolean,
  names?: Record<string, string>,
  multiple = false,
) {
  const row = rows.findLast(
    (r) =>
      r.segment_id === segment &&
      r.start_ms <= now &&
      (r.reason === 'audio_gap' || (r.topic === 'speech.text' && r.status === 'ok' && r.data.text)),
  )
  if (!row || row.reason === 'audio_gap') return ''
  const end = capture ? row.end_ms + 2600 : Math.max(row.end_ms + 360, row.start_ms + 1100)
  if (now >= end) return ''
  const text =
    capture && now >= row.end_ms
      ? row.data.text?.trim()
      : splitCaption(row).findLast((c) => c.start <= now)?.text
  if (!text) return ''
  const id = row.data.speaker_id
  return id && (multiple || names?.[id]) ? speakerLabel(id, names) + tr('　') + text : text
}

export type Change = {
  start_ms: number
  end_ms: number
  event_id: string
  name: string
  previous?: string
  score: number
}

// Show sustained changes as readable intervals. Dropped or ambiguous frames
// break the chain, even when the next face happens to share the same label.
export function changes(bins: ExpressionBin[]): Change[] {
  const result: Change[] = []
  let last: Change | undefined, track: string | undefined
  let temporal = false
  let priorRun: number | undefined
  let run: Change | undefined
  function finish() {
    if (!run) return
    const duration = run.end_ms - run.start_ms
    if (duration >= 300) {
      run.score /= duration
      if (last && last.name === run.name && run.start_ms - last.end_ms < 300) {
        const prior = last.end_ms - last.start_ms
        last.score = (last.score * prior + run.score * duration) / (prior + duration)
        last.end_ms = run.end_ms
      } else {
        if (last && run.start_ms - last.end_ms < 300) run.previous = last.name
        result.push(run)
        last = run
      }
    }
    run = undefined
  }
  for (const [t, end, scores, id, used = false, runId] of bins) {
    if (!scores || priorRun !== runId || track !== id || temporal !== used || (run && run.end_ms < t)) {
      finish()
      last = undefined
    }
    track = id
    priorRun = runId
    temporal = used
    if (!scores || end <= t) continue
    const score = Math.max(...scores),
      name = expressionKeys[scores.indexOf(score)]
    if (name !== run?.name) finish()
    run ??= { name, score: 0, start_ms: t, end_ms: end, event_id: 'mix-' + t }
    run.end_ms = end
    run.score += score * (end - t)
  }
  finish()
  return result
}
