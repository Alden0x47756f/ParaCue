import { tr } from './i18n.svelte'
import { rpc, problem } from './api'
import { confirm } from './prompts.svelte'

export const protocols = {
  openai: 'OpenAI Chat Completions',
  responses: 'OpenAI Responses',
  anthropic: 'Anthropic Messages',
}
export type Protocol = keyof typeof protocols
export type Profile = {
  protocol: Protocol
  base_url: string
  model: string
  slot?: string
  label?: string
  anonymous?: boolean
}
type Profiles = { active: string | null; profiles: Record<string, Profile> }

export function isLocal(address: string) {
  try {
    return ['localhost', '127.0.0.1', '[::1]'].includes(new URL(address).hostname)
  } catch {
    return false
  }
}
export type Report = {
  summary: string
  speech_count?: number
  moments: { from_ms: number; to_ms: number; observation: string; interpretation: string; segment?: number }[]
  segment: number
  from_ms: number
  to_ms: number
  model: string
}
export type Part = {
  segment?: number
  from_ms: number
  to_ms: number
  summary?: string
  observation?: string
  interpretation?: string
  skipped?: boolean
  error?: string
}
export type Behavior = {
  from_ms: number
  to_ms: number
  segment: number
  face: string
  faces: string[]
  linked: boolean
  notes: string[]
  windows: import('./study.svelte').Observation[]
  peaks: { at_ms: number; unit: string; median: number; peak: number }[]
  pose?: { at_ms: number; name: string; degrees: number }[]
  pitch_peak?: { at_ms: number; hz: number }
  marks: { at_ms: number; duration_ms: number; kind: string; strength?: number }[]
  voice: Record<string, number>
  total: number
}
export type SavedReport = { stamp: number } & (
  | { kind: 'interval'; body: Part }
  | { kind: 'review' | 'global'; body: Report }
  | { kind: 'behavior'; body: Behavior }
  | { kind: 'study'; body: import('./study.svelte').SavedStudy }
)
function defaults(protocol: Protocol): Profile {
  return {
    protocol,
    base_url: protocol === 'anthropic' ? 'https://api.anthropic.com/v1' : 'https://api.openai.com/v1',
    model: '',
  }
}
export function cancelCloud(ticket: string) {
  if (ticket) void rpc('cloud', { action: 'cancel', ticket }).catch(() => {})
}

export class CloudEditor {
  saved = $state<Profiles>()
  draft = $state<Profile>(defaults('openai'))
  clearKey = $state(false)
  key = $state('')
  ticket = $state('')
  message = $state('')
  success = $state(false)
  invalid = $state(false)
  active = $derived(this.saved?.active ? this.saved.profiles[this.saved.active] : undefined)
  slot = $derived(this.draft.slot || this.draft.protocol)
  previous = $derived(this.saved?.profiles[this.slot])
  local = $derived(isLocal(this.draft.base_url))
  sameEndpoint = $derived(
    this.previous?.protocol === this.draft.protocol &&
      this.previous?.base_url === this.draft.base_url.trim().replace(/\/+$/, ''),
  )
  reuseKey = $derived(this.sameEndpoint && !this.previous?.anonymous && !this.clearKey)
  dirty = $derived(
    !!this.saved &&
      (!!this.key ||
        !!this.draft.slot ||
        !!this.draft.model ||
        !!this.previous ||
        !!this.active ||
        this.draft.base_url !== defaults(this.draft.protocol).base_url) &&
      (this.slot !== this.saved.active ||
        !!this.key ||
        this.clearKey ||
        !this.sameEndpoint ||
        this.draft.label !== this.previous?.label ||
        this.draft.model !== this.previous?.model),
  )

  async load() {
    try {
      this.saved = await rpc<Profiles>('cloud', { action: 'profiles' })
      this.invalid = false
      this.choose(this.saved.active || 'openai')
    } catch (e) {
      this.invalid = true
      this.message = problem(e).message
    }
  }

  choose(slot: string) {
    if (slot === 'new') {
      this.draft = {
        protocol: 'openai',
        slot: 'custom-' + crypto.randomUUID(),
        label: '',
        base_url: '',
        model: '',
      }
    } else {
      this.draft = { ...(this.saved?.profiles[slot] ?? defaults(slot as Protocol)) }
    }
    this.clearKey = false
    this.key = this.message = ''
    this.success = false
  }

  protocol(protocol: Protocol) {
    if (!this.draft.slot) return this.choose(protocol)
    this.draft.protocol = protocol
    this.key = this.message = ''
    this.clearKey = this.success = false
  }

  async save() {
    if (!this.dirty) return
    this.success = false
    this.message = ''
    await rpc('cloud', {
      action: 'save',
      profile: { ...this.draft, key: this.key, clear_key: this.clearKey },
    })
    this.key = ''
  }

  async remove() {
    const ok = await confirm(
      this.invalid ? tr('清除本机保存的全部模型配置？') : tr('清除所选配置的地址、模型和密钥？'),
      { title: tr('清除模型配置'), okLabel: tr('清除'), cancelLabel: tr('取消') },
    )
    if (!ok) return
    try {
      await rpc('cloud', { action: this.invalid ? 'reset' : 'remove', slot: this.slot })
      await this.load()
    } catch (e) {
      this.message = problem(e).message
    }
  }

  async test() {
    if (this.ticket) return
    this.ticket = crypto.randomUUID()
    this.message = ''
    this.success = false
    try {
      await rpc('cloud', {
        action: 'test',
        ticket: this.ticket,
        consent: true,
        profile: { ...this.draft, key: this.key, clear_key: this.clearKey },
      })
      this.success = true
      this.message = tr('连接正常')
    } catch (e) {
      if (problem(e).code !== 'CANCELLED') this.message = problem(e).message
    } finally {
      this.ticket = ''
    }
  }
}
