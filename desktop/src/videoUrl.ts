export function videoUrl(input: string): string {
  const value = input.trim()
  if (!value || /[\s\\]/.test(value)) return ''
  const explicit = /^https?:\/\//i.test(value)
  if (!explicit && /^[a-z][\w+.-]*:(?!\d+([/?#]|$))/i.test(value)) return ''
  try {
    const url = new URL(explicit ? value : 'https://' + value.replace(/^\/\//, ''))
    if (url.username || url.password || !url.hostname.includes('.')) return ''
    // Only expand known aliases. Short links and CDN hosts must stay untouched.
    if (/^(bilibili\.com|youtube\.com|douyin\.com|tiktok\.com)$/.test(url.hostname))
      url.hostname = 'www.' + url.hostname
    return url.href
  } catch {
    return ''
  }
}
