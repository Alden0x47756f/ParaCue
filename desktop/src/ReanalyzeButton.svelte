<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onDestroy } from 'svelte'

  let { status, onclick }: { status: string; onclick: () => void } = $props()
  const statusId = $props.id()
  const action = $derived(tr('重新分析'))
  // Only the unresolved suffix changes, even if the pointer has left.
  const steps = [
    [40, 0],
    [95, 0],
    [150, 1],
    [205, 1],
    [260, 2],
    [315, 2],
    [365, 3],
    [405, 4],
  ] as const
  const duration = 450
  let phase = $state<'status' | 'revealing' | 'ready'>('status')
  let resolved = $state(0)
  let tail = $state('')
  let dwell: ReturnType<typeof setTimeout> | undefined
  let timer: ReturnType<typeof setTimeout> | undefined

  function cancelDwell() {
    clearTimeout(dwell)
    dwell = undefined
  }
  function reveal() {
    dwell = undefined
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      phase = 'ready'
      return
    }
    phase = 'revealing'
    const symbols = Array.from('|@#/$%^&*\\!?+=~<>:;[]-_')
    const start = performance.now()
    let index = 0
    function advance() {
      const elapsed = performance.now() - start
      if (elapsed >= duration) {
        phase = 'ready'
        return
      }
      // Skip stale frames after a busy render instead of slowing down the reveal.
      while (index < steps.length && steps[index][0] <= elapsed) {
        resolved = Math.round((steps[index++][1] / 4) * action.length)
        tail = Array.from(
          { length: action.length - resolved },
          () => symbols.splice(Math.floor(Math.random() * symbols.length), 1)[0],
        ).join('')
      }
      timer = setTimeout(advance, Math.ceil((steps[index]?.[0] ?? duration) - elapsed))
    }
    advance()
  }
  function hover() {
    if (phase === 'status' && dwell === undefined) dwell = setTimeout(reveal, 100)
  }
  onDestroy(() => {
    cancelDwell()
    clearTimeout(timer)
  })
</script>

<button
  class="secondary compact"
  class:changing={phase === 'revealing'}
  aria-label={action}
  aria-describedby={statusId}
  onpointerenter={hover}
  onpointerleave={cancelDwell}
  onfocus={(e) => {
    if (phase === 'status' && e.currentTarget.matches(':focus-visible')) {
      cancelDwell()
      phase = 'ready'
    }
  }}
  {onclick}
>
  <span id={statusId} hidden={phase === 'ready'}>{status}</span>
  {#if phase === 'revealing'}
    <span class="slots" aria-hidden="true">
      {#each Array.from(action) as char, i}
        {#if i < resolved}
          <span class="letter">{char}</span>
        {:else}
          <span class="symbol">{tail[i - resolved] ?? ''}</span>
        {/if}
      {/each}
    </span>
  {:else if phase === 'ready'}
    <span aria-hidden="true">{action}</span>
  {/if}
</button>

<style>
  button {
    position: relative;
    width: 84px;
    color: var(--slate);
  }
  button:hover,
  button:focus-visible {
    color: var(--ink);
  }
  .changing > span:first-child {
    position: absolute;
    animation: fade-out 45ms ease-out forwards;
  }
  .slots {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: 1em;
    text-align: center;
  }
  :global(html[lang='en']) button {
    width: 104px;
  }
  :global(html[lang='en']) .slots {
    grid-auto-columns: 0.62em;
  }
  .symbol {
    font-family: Consolas, monospace;
    color: var(--steel);
  }
  .letter {
    animation: resolve 45ms ease-out;
  }
  @keyframes fade-out {
    to {
      opacity: 0;
    }
  }
  @keyframes resolve {
    from {
      opacity: 0.55;
    }
  }
</style>
