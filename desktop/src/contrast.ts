import { tr, locale } from './i18n.svelte'
import type { Turn } from './api'
import type { Span } from './coverage'

export type Scores = [number, number, number]
export interface Comparison {
  segment: number
  from_ms: number
  to_ms: number
  track: number
  baseline: Scores | null
  adjusted: Scores | null
  voice_share: number | null
  branches: Partial<Record<'V' | 'A' | 'T' | 'AT', Scores>>
  smile: boolean | null
  cue: boolean
  tone_known?: boolean
  visual: 'ok' | 'multiple' | 'fragmented' | 'short' | 'absent'
  alignment?: Alignment
  vision_model?: 'V1' | 'V0' | null
  conflict?: boolean | null
  watermark_seq?: number
  edit_rev?: number
}

interface Link {
  start_ms: number
  end_ms: number
  turn_id: string
  speaker_id: string | null
  source: 'manual' | 'confirmed_single'
}
export interface AlignedAction {
  event_id: string
  rev: number
  kind: string
  start_ms: number
  end_ms: number
  source_range: Span
  track_id: string
  samples: number
  source: string
  links: Link[]
  smile_ms: number
  negative_ms: number
}
export interface Alignment {
  personal?: import('./reaction').Personal | null
  face_id: string | null
  faces: string[]
  speakers: string[]
  relation: 'confirmed' | 'partial' | 'other' | 'unknown' | 'mixed' | 'gap'
  contested: boolean
  links: Link[]
  turns: Pick<
    Turn,
    'id' | 'start_ms' | 'end_ms' | 'speaker_id' | 'face_id' | 'face_ranges' | 'edited' | 'members'
  >[]
  visual: {
    samples: number
    window: Span | null
    history_ms: number
    smiles: Span[]
    change: { from: string; to: string; at_ms: number } | null
  }
  sound: {
    edited: boolean
    partial: boolean
    languages: string[]
    gap: boolean
    negative: Span[]
    blocks: number
    sufficient: boolean
    unsupported: boolean
  }
  body_state: 'on' | 'off' | 'unavailable'
  actions: AlignedAction[]
}

export function requestSignals(
  id: string,
  segment: number,
  from_ms: number,
  to_ms: number,
  face_id?: string,
  turn?: Turn,
) {
  return {
    action: 'signals',
    id,
    segment,
    from_ms,
    to_ms,
    ...(face_id ? { face_id } : {}),
    ...(turn && turn.segment_id === segment && from_ms === turn.start_ms && to_ms === turn.end_ms
      ? { turn_id: turn.id, stamp: turn.stamp }
      : {}),
  }
}

export function attribution(a: Alignment) {
  switch (a.relation) {
    case 'confirmed':
      return tr('声画已确认')
    case 'partial':
      return tr('仅部分时段已确认')
    case 'other':
      return tr('发言人对应另一张脸')
    case 'mixed':
      return tr('多位发言人或语音重叠')
    case 'gap':
      return tr('声音有缺口')
    default:
      return a.face_id ? tr('声画归属未确认') : a.faces.length ? tr('选择画面人物') : tr('无可用人脸')
  }
}

export function evidenceText(r: Comparison) {
  const parts = r.branches
  const other = parts.AT ?? parts.A ?? parts.T
  const separator = locale.language === 'en' ? ' ' : ''
  const name = parts.AT ? tr('声文') : parts.A ? tr('声音') : tr('转写')
  // A transcript can reverse the voice-only judgement in the AT branch.
  const voice =
    parts.V && parts.A && parts.AT && label(parts.AT) !== label(parts.A) && label(parts.V) !== label(parts.A)
      ? tr('声音') + separator + label(parts.A)
      : ''
  return [parts.V && tr('画面') + separator + label(parts.V), voice, other && name + separator + label(other)].filter(Boolean).join(tr('，'))
}

export function overlapText(event: AlignedAction) {
  const seconds = (n: number) => (n / 1000).toFixed(2) + tr(' 秒')
  return [
    event.smile_ms > 0 && tr('与笑容重叠 ') + seconds(event.smile_ms),
    event.negative_ms > 0 && tr('与生气或悲伤语气重叠 ') + seconds(event.negative_ms),
  ]
    .filter(Boolean)
    .join(tr('，'))
}

export const preference = 'emotionscope.contrast.voice.v1'

export function around(at: number, low: number, high: number): [number, number] {
  const start = Math.max(low, Math.min(Math.round(at) - 2500, high - 5000))
  return [start, Math.min(high, start + 5000)]
}

export function fits(lo: number, hi: number, from: number, to: number) {
  return (
    Number.isInteger(from) &&
    Number.isInteger(to) &&
    lo <= from &&
    to <= hi &&
    to - from >= 500 &&
    to - from <= 30000
  )
}

export function label(scores: Scores) {
  return [tr('负向'), tr('中性'), tr('正向')][scores.indexOf(Math.max(...scores))]
}

export function summary(r: Comparison, voice: boolean) {
  const values = voice ? r.adjusted : r.baseline
  const branch = r.branches
  const why = !branch.V
    ? r.visual === 'multiple'
      ? tr('多人画面，未选定主脸')
      : r.visual === 'fragmented'
        ? tr('人脸轨迹不连续')
        : r.visual === 'short'
          ? tr('连续表情不足 8 帧')
          : tr('缺少连续人脸')
    : !branch.A
      ? tr('未检测到有效语音')
      : !branch.T
        ? tr('没有可用转写')
        : ''
  const weight = r.voice_share === null ? null : voice ? r.voice_share : 0.5
  const source = branch.V
    ? branch.A
      ? tr('画面与声音')
      : branch.T
        ? tr('画面与转写')
        : tr('仅画面')
    : branch.AT
      ? tr('仅声文')
      : branch.A
        ? tr('仅声音')
        : tr('仅转写')
  const reason =
    branch.V && branch.AT && label(branch.V) === label(branch.AT)
      ? tr('画面和声文判断一致')
      : r.tone_known === false
        ? tr('没有识别出明确语气')
        : branch.AT && label(branch.AT) !== tr('负向')
          ? tr('声文判断未偏负')
          : tr('生气或悲伤的语气线索不足')
  const separate = Boolean(!values && Object.keys(branch).length)
  const title = values ? label(values) : separate ? tr('分路显示') : tr('读数不足')
  return {
    values,
    weight,
    why,
    source,
    reason,
    title,
    separate,
    previous: r.baseline ? label(r.baseline) : '',
  }
}
