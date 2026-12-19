import { expect, test } from 'vitest'
import { render } from 'svelte/server'
import { type Session } from './api'
import { CloudEditor } from './cloud.svelte'
import Research from './Research.svelte'
import { studio } from './studio.svelte'
import { Study, findingTitle, scoreRows } from './study.svelte'

test('复核页和复制报告使用同一组独立分值，零分与缺失分开', () => {
  studio.clear()
  studio.item = { id: 'sample', request: { retention: {} } } as Session
  const study = new Study()
  const target = { id: 'sample', segment: 0, from_ms: 0, to_ms: 15000 }
  study.target = target
  study.preview = {
    version: 'statement-6',
    stamp: 'preview',
    data: {
      question: '对方是否回答了日期？',
      records: { A: { ...target, text: '我不记得了', speaker: 's1' } },
    },
    warnings: [],
    verdict: '',
    faces: [],
  }
  study.result = {
    model: 'fixture',
    protocol: 'openai',
    finding: {
      headline: '更像是在避开具体时间',
      reason: '连续两次绕开日期。',
      scores: { deception: 67, stress: 0, gaze: 82 },
      scan: { body: '短暂抬手', deception: '前后的时间顺序不一致。' },
      reading: '重点看第二次追问。',
      evidence: [],
    },
    checks: [],
    statements: [],
  }
  const html = render(Research, {
    props: {
      study,
      entry: { ...target, origin: 'selection' },
      segment: 0,
      editor: new CloudEditor(),
      ticket: '',
      begin: '00:00.000',
      finish: '00:15.000',
      validation: '',
      jump: () => {},
      close: () => {},
      configure: () => {},
    },
  }).body
  const report = study.text()
  expect(html).toContain('对方是否回答了日期？')
  expect(report).toContain('对方是否回答了日期？')
  for (const value of ['欺骗指数', '67', '压力水平', '凝视稳定性', '短暂抬手', '更像是在避开具体时间']) {
    expect(html).toContain(value)
    expect(report).toContain(value)
  }
  expect(report).toContain('压力水平  0')
  for (const value of ['笑容真实性', '核查优先级', 'undefined']) {
    expect(html).not.toContain(value)
    expect(report).not.toContain(value)
  }
})

test('兼容旧复核标题，允许自由研判，分值不作优先级映射', () => {
  expect(findingTitle({ kind: 'direct' })).toBe('正面回应')
  expect(findingTitle({ kind: '提前准备的回答' })).toBe('提前准备的回答')
  expect(findingTitle({})).toBe('综合研判')
  expect(scoreRows({ deception: 100, smile: 0, stress: -1, gaze: NaN }).map((r) => r.score)).toEqual([100, 0])
})
