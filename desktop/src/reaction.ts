import { tr, observation } from './i18n.svelte'
import { formatTime, zh } from './api'
import type { Episode } from './responses'

export type Inspection = {
  segment: number
  face?: string
  from_ms: number
  to_ms: number
  origin: 'line' | 'selection' | 'position' | 'response'
  episode?: Episode
}
export type Personal = {
  n: number
  from_ms: number | null
  to_ms: number | null
  center: Record<string, number>
  current: Record<string, number>
  changes: { key: string; from: number; to: number; delta: number }[]
}
export type Mark = {
  from_ms: number
  to_ms: number
  at_ms: number
  kind: string
  channel: 'face' | 'body' | 'audio'
  continued: boolean
  brief: boolean
  highlight?: boolean
  tip: string
}
export type Reaction = Pick<Inspection, 'segment' | 'from_ms' | 'to_ms'> & {
  watermark_seq: number
  face: string | null
  faces: string[]
  speakers: string[]
  flags: string[]
  phases: {
    from_ms: number
    to_ms: number
    n: number
    scores: Record<string, number>
    pitch_hz: number | null
  }[]
  marks: Mark[]
  counts: Partial<Record<Mark['channel'], number>>
  personal: Personal | null
  title: string
  meaning: string
}

export const channelNames = { face: '面部', body: '肢体', audio: '全音轨' }
export const periodNames = ['之前', '选段', '之后']
export const cueName = (key: string) => (key === 'smile' ? tr('笑容') : zh(key))
export function timeSpan(from: number, to: number) {
  return formatTime(from) + ' – ' + formatTime(to)
}
export function currentSpan(position: number, low: number, high: number): [number, number] {
  const at = Math.max(low, Math.min(high, Math.round(position)))
  return [Math.max(low, at - 4000), Math.max(low, Math.min(high, at + 2000))]
}
export function topPair(scores: Record<string, number>) {
  return (
    Object.entries(scores)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 2)
      .map(([k, v]) => cueName(k) + ' ' + Math.round(100 * v) + '%')
      .join(' ') || '—'
  )
}
export function changeLabel(c: { key: string; from: number; to: number }) {
  return cueName(c.key) + ' ' + Math.round(100 * c.from) + '% → ' + Math.round(100 * c.to) + '%'
}
export function durationLabel(m: Mark) {
  const n = m.to_ms - m.from_ms
  return n <= 1 ? tr('瞬时') : n < 1000 ? n + ' ms' : (n / 1000).toFixed(1) + tr(' 秒')
}
export function observationText(data: Reaction) {
  const out = [
    tr('本地观察 片段 ') + (data.segment + 1) + ' ' + timeSpan(data.from_ms, data.to_ms),
    data.face ? tr('观察轨迹 ') + data.face.toUpperCase() : tr('未指定人脸'),
    observation(data.title),
    observation(data.meaning),
  ]
  data.phases.forEach((p, i) => {
    if (p.from_ms === p.to_ms) return
    out.push(
      [
        tr(periodNames[i]),
        timeSpan(p.from_ms, p.to_ms),
        topPair(p.scores),
        p.pitch_hz ? tr('全音轨 ') + p.pitch_hz + ' Hz' : '',
      ]
        .filter(Boolean)
        .join(tr('　')),
    )
  })
  const base = data.personal
  if (base?.n && Object.keys(base.center).length) {
    out.push(tr('同一轨迹此前 ') + base.n + tr(' 个有效秒的中位数与选段均值'))
    for (const [key, from] of Object.entries(base.center)) {
      if (base.current[key] != null) out.push(changeLabel({ key, from, to: base.current[key] }))
    }
  } else if (data.face) out.push(tr('同一轨迹的连续样本不足，未作个人对照。'))
  for (const r of data.marks)
    out.push(
      [
        timeSpan(r.from_ms, r.to_ms),
        tr(channelNames[r.channel]),
        cueName(r.kind),
        r.continued ? tr('延续') : '',
        r.brief ? tr('短时') : '',
        tr(r.tip),
      ]
        .filter(Boolean)
        .join(tr('　')),
    )
  return out.join('\n')
}
