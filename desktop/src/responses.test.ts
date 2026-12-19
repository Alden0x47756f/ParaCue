import { describe, expect, it } from 'vitest'
import {
  needsResponseRefresh,
  pageTime,
  perspectiveOf,
  responseAt,
  responseRows,
  responseTime,
  type ResponsePage,
  type Episode,
  type TurnResponse,
} from './responses'

function row(id: string, start: number, kind: TurnResponse['pair_status'], changed = true): TurnResponse {
  return {
    id,
    segment_id: 2,
    question_id: '',
    answer_ids: [],
    pair_status: kind,
    speaker_id: '',
    question_speaker: '',
    question_text: '',
    answer_text: '',
    from_ms: start - 500,
    question_ms: start,
    question_end_ms: start + 200,
    answer_ms: start + 300,
    answer_end_ms: start + 700,
    to_ms: start + 1000,
    gap_ms: null,
    face: null,
    linked: false,
    title: '',
    onset_ms: null,
    peak_ms: changed ? start + 420 : null,
    recovery_ms: null,
    lanes: [],
    status: changed ? 'change' : 'steady',
  }
}
const page: ResponsePage = {
  items: [],
  segment: 2,
  left: 30000,
  right: 1390000,
  from_ms: 630000,
  to_ms: 1230000,
  watermark_seq: 17,
  edit_rev: 6,
  selected: null,
}

describe('反应列表', () => {
  it('主视角平稳时，另一位人物明显变化仍可筛选，只返回同片段同连续段的那个人', () => {
    const main = { ...row('e', 1000, 'exchange', false), face: 'f1' } as Episode
    const alternate = { ...main, face: 'f7', status: 'change' as const, title: '笑容减弱' }
    const other = { face: 'f7', title: '笑容减弱', changed: true, at_ms: 1340, episode: alternate }
    const group = { ...main, others: [other] }
    expect(responseRows([group], 'change')).toEqual([group])
    expect(responseRows([{ ...group, others: [{ ...other, changed: false }] }], 'change')).toEqual([])
    expect(perspectiveOf(group)).toBe(group)
    expect(perspectiveOf(group, 'f1')).toBe(group)
    expect(perspectiveOf(group, 'f7')).toBe(alternate)
    expect(perspectiveOf(group, 'f8')).toBeUndefined()
    for (const patch of [{ segment_id: 3 }, { id: 'other' }, { face: 'f8' }]) {
      const mixed = { ...group, others: [{ ...other, episode: { ...alternate, ...patch } }] }
      expect(perspectiveOf(mixed, 'f7')).toBeUndefined()
    }
    expect(main.face).toBe('f1')
  })
  it('全部优先列问答，筛选时按时间顺序，独立变化和相邻发言不算问答', () => {
    const rows = [
      row('a', 3000, 'exchange', false),
      row('b', 6000, 'confirmed'),
      row('c', 1500, 'window'),
      row('d', 4500, 'candidate', false),
      row('e', 7500, 'exchange'),
    ]
    expect(responseRows(rows, 'all').map((e) => e.id)).toEqual(['d', 'b', 'c', 'e', 'a'])
    expect(responseRows(rows, 'change').map((e) => e.id)).toEqual(['c', 'b', 'e'])
    expect(responseRows(rows, 'pair').map((e) => e.id)).toEqual(['d', 'b'])
    expect(rows.map((e) => e.id)).toEqual(['a', 'b', 'c', 'd', 'e'])
  })
  it('问答定位到提问，独立片段优先跳峰值，包括零时刻', () => {
    expect(responseTime(row('a', 1000, 'candidate'))).toBe(1000)
    expect(responseTime(row('a', 1000, 'window'))).toBe(1420)
    expect(responseTime({ ...row('a', 1000, 'window'), peak_ms: 0 })).toBe(0)
    expect(responseTime(row('a', 1000, 'window', false))).toBe(1300)
  })
  it('相同时间只高亮当前连续段，优先命中正文，区间不包含终点', () => {
    const first = row('first', 1300, 'candidate')
    const second = row('second', 2100, 'window')
    expect(responseAt([first, second], 2, 2150)).toBe(second)
    expect(responseAt([first, second], 2, 2000)).toBe(first)
    expect(responseAt([first, second], 1, 2150)).toBeUndefined()
    expect(responseAt([first, second], 2, 3100)).toBeUndefined()
  })
  it('分页使用后端给出的连续段边界，含非零起点和不满十分钟的尾页', () => {
    expect(pageTime(page, -1)).toBe(629999)
    expect(pageTime(page, 1)).toBe(1230000)
    expect(pageTime({ ...page, from_ms: page.left }, -1)).toBeUndefined()
    expect(pageTime({ ...page, to_ms: page.right }, 1)).toBeUndefined()
  })
  it('实时水位只刷新当前段尾页，历史页仅在人工修订后更新', () => {
    const tail = { ...page, to_ms: page.right }
    expect(needsResponseRefresh(page, 2, 1000, 6)).toBe(false)
    expect(needsResponseRefresh(tail, 2, 17, 6)).toBe(false)
    expect(needsResponseRefresh(tail, 3, 42, 6)).toBe(false)
    expect(needsResponseRefresh(tail, 2, 18, 6)).toBe(true)
    expect(needsResponseRefresh(page, 3, 17, 7)).toBe(true)
  })
})
