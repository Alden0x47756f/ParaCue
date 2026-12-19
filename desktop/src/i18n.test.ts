import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { describe as describeSignal, zh, type Signal } from './api'
import { locale, observation, restoreLanguage, setLanguage, tr } from './i18n.svelte'
import english from './en.json'

beforeEach(() => {
  const storage = new Map<string, string>()
  vi.stubGlobal('document', { documentElement: { lang: 'zh-CN' } })
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => storage.get(key),
    setItem: (key: string, value: string) => storage.set(key, value),
  })
})

afterEach(() => {
  locale.language = 'zh-CN'
  vi.unstubAllGlobals()
})

it('defaults to Chinese and remembers the selected language', () => {
  restoreLanguage()
  expect(tr('新建分析')).toBe('新建分析')
  setLanguage('en')
  locale.language = 'zh-CN'
  restoreLanguage()
  expect(document.documentElement.lang).toBe('en')
  expect(tr('新建分析')).toBe('New analysis')
  expect(zh('completed')).toBe('Completed')
  setLanguage('zh-CN')
  expect(document.documentElement.lang).toBe('zh-CN')
  expect(zh('completed')).toBe('已完成')
})

it('translates formatted messages and observations without translating dialogue', () => {
  setLanguage('en')
  expect(tr('请求失败 {0} 段', 3)).toBe('Failed requests: 3')
  expect(tr('还需约 12 秒')).toBe('About 12 s left')
  expect(observation('提问中 音高升高')).toBe('During question: Pitch rose')
  expect(describeSignal({ topic: 'speech.text', data: { text: '新建分析' } } as Signal)).toBe('新建分析')
  expect(tr('访谈片段.mp4')).toBe('访谈片段.mp4')
  expect(tr('constructor')).toBe('constructor')
})

it('can switch even if storage is unavailable', () => {
  vi.stubGlobal('localStorage', undefined)
  restoreLanguage()
  setLanguage('en')
  expect(tr('新建分析')).toBe('New analysis')
})

it('preserves all placeholders in the English catalog', () => {
  const slots = (s: string) => s.match(/\{\d*\}/g)?.sort() ?? []
  for (const [source, translation] of Object.entries(english)) {
    expect(source.trim() ? translation.trim() : translation, source).not.toBe('')
    expect(slots(translation), source).toEqual(slots(source))
  }
})
