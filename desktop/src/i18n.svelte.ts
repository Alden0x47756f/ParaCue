import english from './en.json'

type Language = 'zh-CN' | 'en'
const key = 'emotionscope.language'
export const locale = $state<{ language: Language }>({ language: 'zh-CN' })
const messages: Record<string, string> = Object.assign(Object.create(null), english)

// Interpolate the engine's formatted messages only at display time. Raw
// sessions, quoted dialogue and model inputs keep their original values.
const templates = Object.entries(messages)
  .filter(([key]) => key.includes('{}'))
  .sort(([a], [b]) => b.length - a.length)
  .map(([key, value]) => {
    const pattern = key.split('{}').map(part => part.replace(/[.*+?^$()|[\]\\]/g, '\\$&')).join('(.+?)')
    return { pattern: new RegExp('^' + pattern + '$'), value }
  })

function formatted(source: string) {
  if (!/[\u3400-\u9fff]/.test(source)) return source
  for (const { pattern, value } of templates) {
    const match = pattern.exec(source)
    if (match) {
      let i = 0
      return value.replace(/\{\}/g, () => {
        const part = match[++i]
        return messages[part] ?? part
      })
    }
  }
  return source
}

export function tr(source: string | null | undefined, ...values: unknown[]): string {
  if (!source) return ''
  const text = locale.language === 'en' ? (messages[source] ?? formatted(source)) : source
  return values.length ? text.replace(/\{(\d+)\}/g, (_, index) => String(values[index])) : text
}

// Local observations combine a phase, metric, direction and optional duration.
// This vocabulary is specific to reaction.py and response_story.py.
const qualifiers = /^(提问中|回答中|问前|答后|此前|此后|前句|后句|重叠|间隔|交接|片段) (.+)$/
const suffixes = /^(.+?)( 从选段前延续| 相对本人|（截尾）|（延续）|变长|缩短|加快|增强|减弱|升高|降低|上升|下降|分数)$/

export function observation(source: string): string {
  if (!source || locale.language !== 'en' || !/[\u3400-\u9fff]/.test(source)) return source
  if (messages[source]) return messages[source]
  const sentences = source.match(/[^。]+。?/g)
  if (sentences && sentences.length > 1) return sentences.map(observation).join(' ')
  for (const prefix of ['附近还可见', '同一时段还记录到', '此前可比读数为']) {
    if (source.startsWith(prefix) && source.endsWith('。')) return tr(prefix) + observation(source.slice(prefix.length, -1)) + '.'
  }
  if (source.includes('、')) return source.split('、').map(observation).join(', ')
  const phase = qualifiers.exec(source)
  if (phase) return tr(phase[1]) + ': ' + observation(phase[2])
  const suffix = suffixes.exec(source)
  if (suffix) return observation(suffix[1]) + tr(suffix[2])
  return tr(source)
}

export function setLanguage(language: Language) {
  locale.language = language
  document.documentElement.lang = language
  try {
    localStorage.setItem(key, language)
  } catch {
    // Keep the in-memory selection in read-only WebView profiles.
  }
}

export function restoreLanguage() {
  try {
    if (localStorage.getItem(key) === 'en') setLanguage('en')
  } catch {
    // The default markup and locale are both Chinese.
  }
}
