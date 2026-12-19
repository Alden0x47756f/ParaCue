import { beforeEach, expect, it } from 'vitest'
import { render } from 'svelte/server'
import CloudReview from './CloudReview.svelte'
import { studio as s } from './studio.svelte'
import type { Session } from './api'
import type { Report } from './cloud.svelte'

const draw = () => render(CloudReview, { props: { close: () => {} } }).body
const first = { from_ms: 0, to_ms: 5000 }
const last = { from_ms: 10000, to_ms: 15000 }
const empty: Report = {
  from_ms: 0,
  to_ms: 15000,
  model: 'test',
  segment: 0,
  summary: '',
  moments: [],
}
const selected: Report = {
  ...empty,
  summary: '语气变了',
  moments: [{ ...last, interpretation: '他在催对方表态', observation: '连续追问了三次' }],
}

beforeEach(() => {
  s.clear()
  s.dialog = 'cloud'
  s.reportPage = 'intervals'
  s.item = {
    id: 'sample',
    status: 'completed',
    segment_id: 0,
    duration_ms: 15000,
    progress_ms: 15000,
    request: { mode: 'batch', source: { kind: 'asset' }, range: { from_ms: 0, to_ms: 15000 } },
    model_run: { state: 'running', interval: 5, done: 2, total: 3, model: 'test', failed: 0, skipped: 0 },
  } as Session
  s.parts = [{ ...first, summary: '略显迟疑', observation: '答话前停了一拍' }]
})

it('初判只显示选中的片段，跳过和失败只在进度下汇总', () => {
  s.parts = [...s.parts, { from_ms: 5000, to_ms: 10000, skipped: true }, { ...last, error: '超时' }]
  Object.assign(s.item!.model_run!, { failed: 1, skipped: 1 })
  const html = draw()
  expect(html.match(/请酌情参考/g)).toHaveLength(1)
  expect(html.match(/class="result\b/g)).toHaveLength(1)
  expect(html).toContain('略显迟疑')
  expect(html).toContain('超时')
  expect(html).not.toContain('该时段没有')
})

it('整体核对替换初判，未入选的旧判断不在视频旁出现', () => {
  s.position = 2000
  expect(s.currentInsight).toBe('略显迟疑')
  s.item!.model_run!.state = 'completed'
  s.global = selected
  expect(s.currentInsight).toBeUndefined()
  s.position = 12000
  expect(s.currentInsight).toBe('他在催对方表态')
  const html = draw()
  expect(html).not.toContain('略显迟疑')
  expect(html).toContain('查看分段初判')
  expect(html).toContain('他在催对方表态')
  expect(html.indexOf('连续追问了三次')).toBeGreaterThan(html.indexOf('他在催对方表态'))
  expect(html.match(/请酌情参考/g)).toHaveLength(1)
})

it('整体核对和手动概览均能显示空结果，平淡时不逐段占位', () => {
  s.item!.model_run!.state = 'completed'
  s.global = empty
  expect(draw()).not.toContain('请酌情参考')
  expect(s.currentInsight).toBeUndefined()
  s.parts = []
  s.review = empty
  for (const page of ['intervals', 'review'] as const) {
    s.reportPage = page
    const html = draw()
    expect(html.match(/没有筛出值得回看的片段/g)).toHaveLength(1)
    expect(html).not.toContain('请酌情参考')
    expect(html).not.toContain('分段初判')
  }
})

it('手动选区只有一个判断时，主线不重复该判断，依据紧跟在后', () => {
  s.reportPage = 'review'
  s.review = { ...selected, summary: selected.moments[0].interpretation }
  const html = draw()
  expect(html.match(/他在催对方表态/g)).toHaveLength(1)
  expect(html.match(/请酌情参考/g)).toHaveLength(1)
  expect(html.indexOf('连续追问了三次')).toBeGreaterThan(html.indexOf('他在催对方表态'))
})
