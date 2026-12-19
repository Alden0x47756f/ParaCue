import { untrack } from 'svelte'
import { problem, rpc } from './api'
import { studio as s } from './studio.svelte'
import type { Comparison, requestSignals } from './contrast'

type Request = ReturnType<typeof requestSignals>

// One instance per visible sentence / selection. Refresh revisions in place,
// but never display a previous person's or sentence's result while switching.
export class SignalReader {
  result = $state.raw<Comparison | null>(null)
  error = $state('')
  loading = $state(false)

  constructor(read: () => Request | null) {
    const key = $derived(JSON.stringify(read()))
    const edit = $derived(s.allView.edit_rev)
    const watermark = $derived(s.allView.watermark_seq)
    let current = ''
    $effect(() => {
      const next = key
      const query = untrack(read)
      if (next !== current) {
        this.result = null
        this.error = ''
        current = next
      }
      this.loading = !!query
      if (!query) return
      // A sentence can receive an action revision or a final transcript late.
      const rev = edit
      const seq = watermark
      let active = true
      const timer = setTimeout(async () => {
        try {
          const report = await rpc<Comparison>('compare_segment', query)
          if (
            active &&
            query.id === s.item?.id &&
            (report.watermark_seq ?? 0) >= (seq ?? 0) &&
            (report.edit_rev ?? 0) >= (rev ?? 0)
          ) {
            this.result = report
            this.error = ''
          }
        } catch (err) {
          if (active) {
            this.result = null
            this.error = problem(err).message
          }
        } finally {
          if (active) this.loading = false
        }
      }, 70)
      return () => {
        active = false
        clearTimeout(timer)
      }
    })
  }
}
