import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { appearance, previewTheme, restoreTheme, saveTheme } from './theme.svelte'

beforeEach(() => {
  vi.stubGlobal('document', { documentElement: { dataset: {} } })
  vi.stubGlobal('localStorage', {
    getItem: vi.fn().mockReturnValue('pine'),
    setItem: vi.fn(),
  })
})
afterEach(() => {
  previewTheme('studio')
  vi.unstubAllGlobals()
})

test('preview updates the page and home artwork without committing the selection', () => {
  restoreTheme()
  expect(appearance.theme).toBe('pine')
  previewTheme('coral')
  expect(document.documentElement.dataset.theme).toBe('coral')
  expect(appearance.theme).toBe('coral')
  expect(localStorage.setItem).not.toHaveBeenCalled()
  saveTheme(appearance.theme)
  expect(localStorage.setItem).toHaveBeenCalledWith('emotionscope.theme', 'coral')
})

test('unknown or unavailable preferences leave the default theme usable', () => {
  vi.mocked(localStorage.getItem).mockReturnValue('unknown')
  restoreTheme()
  expect(document.documentElement.dataset.theme).toBe('studio')
  vi.stubGlobal('localStorage', undefined)
  previewTheme('coral')
  restoreTheme()
  expect(appearance.theme).toBe('studio')
  expect(() => saveTheme('pine')).toThrow('主题未保存')
})
