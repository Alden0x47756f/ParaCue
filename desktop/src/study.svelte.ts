import { tr, observation } from './i18n.svelte'
import { formatTime, zh, rpc } from './api'
import type { Profile } from './cloud.svelte'

export const relations = { support: '支持', conflict: '冲突', unclear: '暂无法核实' }
export const findings = {
  direct: '正面回应',
  conflict: '存在矛盾',
  evasive: '可能在回避问题',
  support: '有材料印证',
  open: '陈述解读',
  nonclaim: '表达意图',
}
export const priorities = { high: '高', medium: '中', low: '低' }
export const scanLabels = {
  deception: '欺骗指数',
  micro: '微表情候选',
  voice: '语音压力',
  stress: '压力水平',
  smile: '笑容真实性',
  gaze: '凝视稳定性',
  body: '肢体行为',
  heart: '心率记录',
}
const scoreKeys = ['deception', 'stress', 'smile', 'gaze'] as const
type Scores = Partial<Record<(typeof scoreKeys)[number], number>>
export function scoreRows(scores?: Scores) {
  return scoreKeys.flatMap((key) => {
    const score = scores?.[key]
    return typeof score === 'number' && score >= 0 && score <= 100
      ? [{ key, label: tr(scanLabels[key]), score }]
      : []
  })
}
export function findingTitle({ headline, kind }: { headline?: string; kind?: string }) {
  if (headline) return headline
  if (!kind) return tr('综合研判')
  return Object.hasOwn(findings, kind) ? findings[kind as keyof typeof findings] : kind
}
export const scanKeys = Object.keys(scanLabels) as (keyof typeof scanLabels)[]
export const times = { before: '陈述前', during: '陈述中', after: '陈述后' }
export const fields = { subject: '主体', action: '陈述', when: '时间', where: '地点', qualifiers: '限定' }
type Range = { from_ms: number; to_ms: number }
type Quote = Range & {
  manual?: boolean
  text: string
  speaker: string | null
  corrected?: string
  original_speaker?: string | null
}
type Line = Quote & { ref: string; question_ref?: string }
type Evidence = { source: string; date: string; text: string; relation: keyof typeof relations }
type Choice = {
  answer: string
  prior: string
  question: string
  face: string
  linked: boolean
  corrected: string
  context: boolean
  probes: boolean
  include_review: boolean
  response_id?: string
  speaker: string
  sources: Evidence[]
}
export type Observation = Range & {
  pitch_hz?: number
  dbfs?: number
  quality?: number
  frames?: number
  expressions?: Record<string, number>
  actions?: Record<string, number>
  body?: (Range & { kind: string })[]
  flags?: string[]
}
type Preview = {
  version: string
  stamp: string
  faces: string[]
  warnings: string[]
  verdict: string
  intent?: string
  data: {
    records: Record<string, Quote | Evidence>
    question?: string
    face?: string | null
    linked?: boolean
    emotion_review?: Pick<import('./cloud.svelte').Report, 'summary' | 'from_ms' | 'to_ms' | 'moments'>
    response?: Pick<
      import('./responses').Episode,
      'onset_ms' | 'peak_ms' | 'recovery_ms' | 'phases' | 'status'
    >
    interval_ms?: number
    voice_gap_ms?: number
    voice_overlap_ms?: number
    windows?: Record<keyof typeof times, Observation>
  }
}
type Analysis = {
  signals?: { decision: 'use' | 'ignore' | 'absent'; reason: string }
  finding?: {
    headline?: string
    priority?: keyof typeof priorities
    scan?: Partial<Record<keyof typeof scanLabels, string>>
    kind?: string
    scores?: Scores
    reason: string
    evidence: { ref: string; quote: string }[]
    reading: string
  }
  statements: ({ quote: string } & Record<keyof typeof fields, string>)[]
  checks: { refs: string[]; alternative: string; question: string }[]
  normalized?: boolean
}
type Target = { id: string; segment: number; grouped?: boolean } & Range
export type SavedStudy = {
  target: Target
  choice: Choice
  preview: Preview
  result?: Analysis & { model: string; protocol: string }
}

function blank(answer: string, face: string): Choice {
  return {
    answer,
    prior: '',
    question: '',
    face,
    linked: false,
    corrected: '',
    context: answer !== 'manual',
    probes: true,
    include_review: false,
    response_id: '',
    speaker: '',
    sources: [],
  }
}

export const decisions = { use: '采用部分观测', ignore: '未采用观测', absent: '无可用观测' }
export function speaker(id?: string | null) {
  return id?.toUpperCase() || tr('发言人待核')
}
export function counts(entries?: Record<string, number>, limit = 2) {
  return (
    Object.entries(entries ?? {})
      .sort((a, b) => b[1] - a[1])
      .slice(0, limit)
      .map(([key, n]) => zh(key) + ' × ' + n)
      .join(tr('、')) || '—'
  )
}
export function value(n: number | undefined, unit: string) {
  return n == null ? '—' : n + ' ' + unit
}
export function movements(w: Observation, limit = 2) {
  const actions = w.actions && Object.keys(w.actions).length ? counts(w.actions, limit) : ''
  const postures = new Map<string, number>()
  for (const p of w.body ?? []) {
    postures.set(p.kind, (postures.get(p.kind) ?? 0) + p.to_ms - p.from_ms)
  }
  return (
    [
      actions,
      ...Array.from(
        postures,
        ([k, ms]) => zh(k) + ' ' + (ms < 100 ? '<0.1' : (ms / 1000).toFixed(1)) + tr(' 秒'),
      ),
    ]
      .filter(Boolean)
      .join(tr('、')) || '—'
  )
}
export function lineTitle(line: Quote) {
  return [formatTime(line.from_ms), speaker(line.speaker), line.text].join('  ')
}
export class Study {
  target = $state.raw<Target>()
  lines = $state.raw<Line[]>([])
  faces = $state.raw<string[]>([])
  preview = $state.raw<Preview>()
  records = $derived(
    Object.entries(this.preview?.data.records ?? {}).sort(
      ([, a], [, b]) =>
        ('from_ms' in a ? a.from_ms : Number.MAX_SAFE_INTEGER) -
        ('from_ms' in b ? b.from_ms : Number.MAX_SAFE_INTEGER),
    ),
  )
  choice = $state<Choice>(blank('', 'auto'))
  result = $state.raw<Analysis & { model: string; protocol: string }>()
  speakers = $derived([...new Set(this.lines.map((l) => l.speaker).filter((v): v is string => !!v))])
  index = $derived(this.lines.findIndex((l) => l.ref === this.choice.answer))
  answer = $derived(this.lines[this.index])
  prior = $derived(this.lines.find((l) => l.ref === this.choice.prior))
  stale = $derived(
    !!this.target &&
      !!this.choice.answer &&
      (!this.answer || (!!this.choice.prior && !this.lines.some((l) => l.ref === this.choice.prior))),
  )
  // Keep the previous report until a new preview is requested.
  draft() {
    const copy = new Study()
    copy.target = this.target
    copy.lines = this.lines
    copy.faces = this.faces
    copy.choice = $state.snapshot(this.choice)
    return copy
  }
  async refreshLines() {
    const target = this.target
    if (!target || this.choice.answer === 'manual') return
    const lines = await rpc<Line[]>('cloud', { action: 'research_lines', ...target })
    if (target === this.target) this.lines = lines
  }
  async restore(saved: SavedStudy) {
    if (saved.choice.answer === 'manual') this.manual(saved.target, saved.choice.face)
    else this.lines = await rpc<Line[]>('cloud', { action: 'research_lines', ...saved.target })
    this.target = saved.target
    this.choice = { ...blank('', 'auto'), ...saved.choice }
    this.preview = saved.preview
    this.faces = saved.preview.faces
    this.result = saved.result ?? undefined
  }
  async load(target: Target, at: number, face: string) {
    const lines = await rpc<Line[]>('cloud', { action: 'research_lines', ...target })
    if (!lines.length) throw Error(tr('当前范围没有完整台词。'))
    const old = this.preview?.data.records.A
    const revised =
      this.stale && old && 'from_ms' in old
        ? lines.find((l) => l.from_ms === old.from_ms && l.to_ms === old.to_ms)
        : undefined
    const sources = this.choice.sources
    const nearest =
      lines.find((l) => at >= l.from_ms && at < l.to_ms) ??
      lines.find((l) => l.from_ms >= at) ??
      lines[lines.length - 1]
    this.lines = lines
    this.target = target
    // When a range begins at a question, prefer its in-range answer.
    const reply = nearest.question_ref ? undefined : lines.find((l) => l.question_ref === nearest.ref)
    this.select((revised ?? reply ?? nearest).ref, face)
    if (revised) this.choice.sources = sources.map((r) => ({ ...r, relation: 'unclear' }))
  }
  manual(target: Target, face: string) {
    const { from_ms, to_ms } = target
    const prior = this.choice
    this.lines = [{ ref: 'manual', from_ms, to_ms, speaker: null, text: '', manual: true }]
    this.target = target
    this.select('manual', face)
    if (prior.answer === 'manual') {
      this.choice.corrected = prior.corrected
      this.choice.sources = prior.sources
    }
  }
  select(answer: string, face: string) {
    this.faces = []
    this.choice = { ...blank(answer, face), probes: this.choice.probes, question: this.choice.question }
    this.choice.prior = this.lines.find((l) => l.ref === answer)?.question_ref ?? ''
    this.edit()
  }
  edit() {
    this.preview = undefined
    this.result = undefined
  }
  async prepare() {
    // Upgrade a re-edited older draft only when creating a new preview.
    this.choice.context = this.choice.answer !== 'manual'
    this.preview = await rpc<Preview>('cloud', {
      action: 'research_preview',
      ...this.target,
      choice: this.choice,
    })
    this.faces = this.preview.faces
  }
  async run(profile: Profile, ticket: string) {
    const report = await rpc<Analysis>('cloud', {
      action: 'research',
      ...this.target,
      choice: this.choice,
      stamp: this.preview?.stamp,
      consent: true,
      profile,
      ticket,
    })
    this.result = { ...report, model: profile.model, protocol: profile.protocol }
  }

  text() {
    const p = this.preview
    if (!p || !this.target) return ''
    const { windows, face, linked, interval_ms } = p.data
    const out = [
      tr('测谎模式(Beta) 陈述与证据复核'),
      tr('片段 ') +
        (this.target.segment + 1) +
        ' ' +
        formatTime(this.target.from_ms) +
        ' – ' +
        formatTime(this.target.to_ms),
      ...(this.choice.sources.length ? [tr('记录关系（人工标注）  ') + tr(p.verdict)] : []),
      ...(p.data.question ? [tr('复核问题  ') + p.data.question] : []),
      windows
        ? tr('声画关系  ') +
          (face
            ? face.toUpperCase() + (linked ? tr('，仅陈述期间经人工确认') : tr('，同时出现，归属未确认'))
            : tr('未选人脸'))
        : tr('仅原话与材料'),
      ...p.warnings,
      '',
    ]
    for (const [ref, r] of this.records) {
      if ('source' in r) {
        out.push(ref + ' ' + tr(relations[r.relation]) + ' ' + r.source + '  ' + r.date, r.text)
      } else {
        out.push(
          ref +
            ' ' +
            formatTime(r.from_ms) +
            ' – ' +
            formatTime(r.to_ms) +
            ' ' +
            (r.manual ? tr('手动录入') : speaker(r.speaker)),
          r.text,
        )
        if ('original_speaker' in r) out.push(tr('原发言人标注  ') + speaker(r.original_speaker))
        if (r.corrected) out.push(tr('人工校订  ') + r.corrected)
      }
    }
    if (interval_ms != null) out.push(tr('相邻字幕边界间隔  ') + interval_ms + ' ms')
    if (p.data.voice_gap_ms != null) out.push(tr('语音间隔  ') + p.data.voice_gap_ms + ' ms')
    if (p.data.voice_overlap_ms != null) out.push(tr('语音重叠  ') + p.data.voice_overlap_ms + ' ms')
    if (p.data.emotion_review) out.push(tr('情绪分析（仅作参考）'), p.data.emotion_review.summary)
    if (p.data.response)
      out.push(tr('本轮反应与个人统计'), ...p.data.response.phases.map((p) => tr(p.label) + ' ' + observation(p.summary)))
    if (windows) out.push('', tr('观测窗口　声音统计包含整条音轨，表情为采样计数'))
    for (const [k, w] of Object.entries(windows ?? {})) {
      out.push(
        [
          tr(times[k as keyof typeof times]),
          formatTime(w.from_ms) + ' – ' + formatTime(w.to_ms),
          value(w.pitch_hz, 'Hz'),
          value(w.dbfs, 'dBFS'),
          counts(w.expressions, 20),
          movements(w, 20),
          w.flags?.map(zh).join(tr('、')),
        ]
          .filter(Boolean)
          .join(' '),
      )
    }
    if (this.result) {
      out.push('', tr('模型辅助 ') + this.result.model + ' ' + this.result.protocol)
      if (this.result.signals)
        out.push(tr(decisions[this.result.signals.decision]) + ' ' + this.result.signals.reason)
      const finding = this.result.finding
      if (finding) {
        out.push(findingTitle(finding), finding.reason)
        const scores = scoreRows(finding.scores)
        if (scores.length) out.push(tr('模型研判（满分 100）'), ...scores.map((r) => r.label + '  ' + r.score))
        if (finding.priority) out.push(tr('核查优先级  ') + tr(priorities[finding.priority]))
        for (const key of scanKeys) {
          if (finding.scan?.[key]) out.push(tr(scanLabels[key]) + '  ' + finding.scan[key])
        }
        for (const { ref, quote } of finding.evidence) out.push(ref + ' “' + quote + '”')
        if (finding.reading) out.push(finding.reading)
      }
      for (const item of this.result.statements) {
        out.push('“' + item.quote + '”')
        for (const [k, label] of Object.entries(fields))
          if (item[k as keyof typeof fields]) out.push(label + '  ' + item[k as keyof typeof fields])
      }
      for (const item of this.result.checks) {
        const detail = [item.refs.join(tr('、')), item.alternative].filter(Boolean).join('  ')
        if (detail) out.push(detail)
        if (item.question) out.push(item.question)
      }
    }
    out.push('', p.version + ' SHA-256 ' + p.stamp)
    return out.join('\n')
  }
}
