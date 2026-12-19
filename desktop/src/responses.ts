// An episode has a shared media clock, not necessarily a shared identity.
export type Lane = 'face' | 'voice' | 'body'
export type PairKind = 'confirmed' | 'candidate' | 'exchange' | 'window'
export type Interval = { start_ms: number; end_ms: number }
export type TurnResponse = {
  id: string
  segment_id: number
  question_id: string
  answer_ids: string[]
  unattributed?: (Interval & { id: string; stamp?: string })[]
  pair_status: PairKind
  speaker_id: string
  question_speaker: string
  question_text: string
  answer_text: string
  from_ms: number
  question_ms: number
  question_end_ms: number
  answer_ms: number
  answer_end_ms: number
  to_ms: number
  gap_ms: number | null
  clipped?: boolean
  face: string | null
  linked: boolean // only a manually confirmed speaking interval
  title: string // concise finding
  onset_ms: number | null
  peak_ms: number | null
  recovery_ms: number | null
  lanes: Lane[] // channels contributing to this change
  status: 'change' | 'steady' | 'warming' | 'missing'
}
export type Deviation = Interval & {
  lane: Lane
  key: string
  name: string // Chinese, e.g. 音高
  unit: string // %, Hz, dB, ms, ° etc., values already converted to display units
  value: number
  baseline: number
  n: number // number of baseline units, NOT current
  basis: string // e.g. 同一人脸此前 14 秒 / 同一发言人此前 5 次回答
  at_ms: number // strongest sample
  changed: boolean
  supported?: boolean | null
  samples: number[] // reference sample times for click-through
}
export type Episode = TurnResponse & {
  smile_share?: { percent: number; visible_ms: number; prior_percent: number | null; prior_ms: number }
  others?: Perspective[]
  meaning: string // short human-readable description
  phases: (Interval & {
    key: 'before' | 'question' | 'gap' | 'overlap' | 'answer' | 'after'
    label: string
    summary: string
  })[]
  observations: (Interval & { lane: Lane; at_ms: number; label: string })[]
  transitions?: (Interval & { lane: Lane; label: string; key: string; at_ms: number; direction: number })[]
  deviations: Deviation[] // most relevant first, one per feature
  series: Record<Lane, (Interval & { ratio: number })[]> // missing = absent. ratio 0..3, ≥1 crosses that channel's reference threshold
  gaps: Interval[] // hard visual interruptions, e.g. cuts
  flags: string[] // compact Chinese observations e.g. 发言人与人脸尚未确认
}

export type Perspective = {
  face: string
  title: string
  at_ms: number
  changed: boolean
  episode: Episode
}

export function perspectiveOf(e: Episode, face?: string): Episode | undefined {
  if (!face || e.face === face) return e
  return e.others?.find(
    (o) =>
      o.face === face &&
      o.episode.face === face &&
      o.episode.segment_id === e.segment_id &&
      o.episode.id === e.id,
  )?.episode
}

export type ResponseCue = NonNullable<Episode['transitions']>[number] & {
  id: string
  row: Episode
  perspective?: string
  owner: string
}

// Different camera perspectives of one reply share its audio. Index by
// speaker for voice, by face for visual signals, never by the reply title.
export function responseCues(items: Episode[], includeOthers = true) {
  const cues = new Map<string, ResponseCue>()
  const inReply = (row: Episode, at: number) =>
    row.question_ms <= at && at < Math.max(row.question_end_ms, row.answer_end_ms)
  for (const row of items) {
    function collect(view: Episode, perspective?: string) {
      for (const t of view.transitions ?? []) {
        if (!(view.from_ms <= t.at_ms && t.at_ms < view.to_ms)) continue
        const owner = t.lane === 'voice' ? row.speaker_id : (view.face ?? '')
        const id = JSON.stringify([row.segment_id, t.at_ms, t.lane, owner, t.key])
        const prior = cues.get(id)
        // When two records overlap, prefer the reply itself over its padding.
        if (prior && (inReply(prior.row, t.at_ms) || !inReply(row, t.at_ms))) continue
        cues.set(id, { ...t, id, row, perspective, owner })
      }
    }
    collect(row)
    if (includeOthers)
      for (const other of row.others ?? [])
        if (perspectiveOf(row, other.face) === other.episode) collect(other.episode, other.face)
  }
  return [...cues.values()].sort((a, b) => a.at_ms - b.at_ms)
}

export function nearestCue<T extends { at_ms: number; segment?: number; row?: Episode }>(
  cues: T[],
  segment: number,
  ms: number,
) {
  let best: T | undefined
  for (const cue of cues) {
    if ((cue.segment ?? cue.row?.segment_id) !== segment) continue
    if (!best || Math.abs(cue.at_ms - ms) < Math.abs(best.at_ms - ms)) best = cue
  }
  return best
}

export type ResponsePage = {
  items: Episode[]
  moments?: import('./responseMoments').Moment[]
  segment: number
  from_ms: number
  to_ms: number
  left: number
  right: number
  watermark_seq: number
  edit_rev: number
  selected: string | null
}
export const pairLabels: Record<PairKind, string> = {
  confirmed: '已确认问答',
  candidate: '候选问答',
  exchange: '相邻发言',
  window: '变化片段',
}
export type ResponseFilter = 'all' | 'change' | 'pair'
const paired = (e: TurnResponse) => e.pair_status === 'candidate' || e.pair_status === 'confirmed'
const changed = (e: TurnResponse & Pick<Episode, 'others'>) =>
  e.status === 'change' || e.others?.some((other) => other.changed)
const priority = (e: TurnResponse) => (paired(e) ? 0 : changed(e) ? 1 : 2)

// The landing view puts questions first. Inside either filter the clock
// stays chronological so separate reactions can be compared in sequence.
export function responseRows<T extends TurnResponse>(items: T[], filter: ResponseFilter) {
  return items
    .filter((e) => filter === 'all' || (filter === 'pair' ? paired(e) : changed(e)))
    .sort((a, b) => (filter === 'all' ? priority(a) - priority(b) : 0) || a.question_ms - b.question_ms)
}

export function responseTime(e: TurnResponse) {
  return e.pair_status === 'window' ? (e.peak_ms ?? e.answer_ms) : e.question_ms
}

export function responseAt(rows: TurnResponse[], segment: number, ms: number) {
  // Ignore context padding if two episodes touch at the playhead.
  const overlaps = rows.filter((e) => e.segment_id === segment && e.from_ms <= ms && ms < e.to_ms)
  return (
    overlaps.find((e) => e.question_ms <= ms && ms < Math.max(e.question_end_ms, e.answer_end_ms)) ??
    overlaps[0]
  )
}

export function pageTime(page: ResponsePage, step: -1 | 1) {
  if (step === -1) return page.from_ms > page.left ? page.from_ms - 1 : undefined
  return page.to_ms < page.right ? page.to_ms : undefined
}

export function responseTailOpen(page: ResponsePage) {
  if (page.to_ms >= page.right) return true
  // Changes belong to the page containing their start. Its last observation
  // may need up to 999 ms of the next page to finish.
  return !!page.moments && page.right < (Math.floor((page.to_ms - 1) / 500) + 2) * 500
}

export function needsResponseRefresh(
  page: ResponsePage,
  segment: number,
  watermark: number,
  editRev: number,
) {
  if (editRev > page.edit_rev) return true
  // An advancing live watermark needn't rebuild every older ten-minute page.
  return page.segment === segment && responseTailOpen(page) && watermark > page.watermark_seq
}
