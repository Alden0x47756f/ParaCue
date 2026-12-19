type ConfirmOptions = { title: string; okLabel: string; cancelLabel: string }
type Choice = { name: string; extensions: string[] }
type OpenOptions = { directory?: boolean; multiple: boolean; filters?: Choice[] }
export type Picker = {
  kind: 'open' | 'folder' | 'save'
  multiple: boolean
  filter?: Choice
  name?: string
  resolve: (paths: string[] | null) => void
}
type Question = ConfirmOptions & {
  kind: 'confirm' | 'intro'
  message: string
  resolve: (ok: boolean) => void
}
export const prompts = $state<{ current: Question | Picker | null }>({ current: null })

export function dismiss() {
  const current = prompts.current
  if (!current) return
  if ('message' in current) current.resolve(false)
  else current.resolve(null)
}

export function confirm(message: string, options: ConfirmOptions, intro = false) {
  if (prompts.current) return Promise.resolve(false)
  return new Promise<boolean>((resolve) => {
    prompts.current = {
      kind: intro ? 'intro' : 'confirm',
      ...options,
      message,
      resolve: (ok: boolean) => {
        prompts.current = null
        resolve(ok)
      },
    }
  })
}

function choose(options: Omit<Picker, 'resolve'>) {
  if (prompts.current) return Promise.resolve(null)
  return new Promise<string[] | null>((resolve) => {
    prompts.current = {
      ...options,
      resolve: (paths: string[] | null) => {
        prompts.current = null
        resolve(paths)
      },
    }
  })
}

export function open(options: OpenOptions & { multiple: true }): Promise<string[] | null>
export function open(options: OpenOptions & { multiple: false }): Promise<string | null>
export async function open(options: OpenOptions) {
  const result = await choose({
    kind: options.directory ? 'folder' : 'open',
    multiple: options.multiple,
    filter: options.filters?.[0],
  })
  return options.multiple ? result : (result?.[0] ?? null)
}
export async function save(options: { defaultPath: string; filters: Choice[] }) {
  const result = await choose({
    kind: 'save',
    name: options.defaultPath,
    filter: options.filters[0],
    multiple: false,
  })
  return result?.[0] ?? null
}
