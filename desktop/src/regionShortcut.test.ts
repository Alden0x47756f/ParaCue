import { expect, it } from 'vitest'
import { Studio } from './studio.svelte'

function configured() {
  const s = new Studio()
  s.settings = { shortcuts: { region: 'Ctrl+Alt+R' } } as unknown as Studio['settings']
  return s
}

it('框选快捷键传递按键时的目标窗口', async () => {
  const s = configured()
  s.captureKind = 'roi'
  s.dialog = 'capture'
  expect(s.regionRequest).toBeNull()
  await s.shortcut('region', 'window:abc')
  expect(s.regionRequest).toEqual({ target: 'window:abc' })
  s.regionRequest = null
  await s.shortcut('region')
  expect(s.regionRequest).toEqual({ target: null })
})

it('在其他窗口使用快捷键后切回，重复按键不覆盖加载中的目标', async () => {
  const s = configured()
  await s.shortcut('region', 'window:1')
  await s.shortcut('region', 'window:2')
  expect([s.dialog, s.captureKind, s.regionRequest]).toEqual(['capture', 'roi', { target: 'window:1' }])
})

it('禁用、注册冲突、已有分析或其他弹窗时不抢占窗口', async () => {
  const s = configured()
  s.settings!.shortcuts.region = ''
  await s.shortcut('region')
  expect(s.regionRequest).toBeNull()
  s.settings!.shortcuts.region = 'Ctrl+Alt+R'
  s.failedKeys = ['Ctrl+Alt+R']
  await s.shortcut('region')
  expect(s.regionRequest).toBeNull()
  s.failedKeys = []
  s.jobs = [{ status: 'running' }] as Studio['jobs']
  await s.shortcut('region')
  expect(s.dialog).toBe('none')
  s.jobs = []
  s.captureKind = 'camera'
  s.dialog = 'capture'
  await s.shortcut('region')
  expect(s.captureKind).toBe('camera')
  expect(s.regionRequest).toBeNull()
})
