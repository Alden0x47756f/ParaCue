import { tr } from './i18n.svelte'
export const themes = [
  { id: 'studio', name: '清简' },
  { id: 'coral', name: '珊瑚' },
  { id: 'pine', name: '松墨' },
] as const
export type Theme = (typeof themes)[number]['id']

const key = 'emotionscope.theme'
export const appearance = $state<{ theme: Theme }>({ theme: 'studio' })

export function previewTheme(theme: Theme) {
  appearance.theme = theme
  document.documentElement.dataset.theme = theme
}

export function restoreTheme() {
  let saved: string | null = null
  try {
    saved = localStorage.getItem(key)
  } catch {
    // A read-only WebView profile can still use the default theme.
  }
  previewTheme(themes.find(({ id }) => id === saved)?.id ?? 'studio')
}

export function saveTheme(theme: Theme) {
  try {
    localStorage.setItem(key, theme)
  } catch {
    throw new Error(tr('主题未保存，请检查程序目录是否可写。'))
  }
}
