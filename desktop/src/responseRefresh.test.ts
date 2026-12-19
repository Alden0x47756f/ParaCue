import { expect, it, vi } from 'vitest'
import { responseCompletion } from './ResponseHistory.svelte'

vi.mock('@lucide/svelte', () => ({}))
vi.mock('./ResponseFlow.svelte', () => ({}))

it('正在分析的反应页在暂停或完成时立即核对一次，重复状态和计时器不会重新触发', () => {
  const check = responseCompletion()
  expect(check('running', false)).toBe(false)
  expect(check('paused', false)).toBe(true)
  expect(check('paused', true)).toBe(false)
  expect(check('paused', false)).toBe(false)
  expect(check('running', false)).toBe(false)
  expect(check('completed', false)).toBe(true)
  expect(check('completed', false)).toBe(false)
})

it('切换状态时正在读取，等其返回后再核对，不并发也不丢失结束通知', () => {
  const check = responseCompletion()
  expect(check('capturing', true)).toBe(false)
  expect(check('paused', true)).toBe(false)
  expect(check('completed', true)).toBe(false)
  expect(check('completed', false)).toBe(true)
  expect(check('completed', true)).toBe(false)
  expect(check('completed', false)).toBe(false)
})

it('直接打开历史记录和读完前已恢复的短暂停均不额外刷新', () => {
  const saved = responseCompletion()
  expect(saved('completed', true)).toBe(false)
  expect(saved('completed', false)).toBe(false)
  const live = responseCompletion()
  expect(live('running', false)).toBe(false)
  expect(live('paused', true)).toBe(false)
  expect(live('running', true)).toBe(false)
  expect(live('running', false)).toBe(false)
})
