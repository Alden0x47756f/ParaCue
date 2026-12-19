<script lang="ts">
  import { onDestroy } from 'svelte'
  import logo from './mark.svg'

  const name = 'EmotionScope'
  const rest = 10_000
  const spring = 260
  let lockup: HTMLSpanElement
  let phase = $state<'idle' | 'tilted' | 'falling' | 'gone' | 'returning'>('idle')
  let clicks = 0
  let angles = $state<number[]>([])
  let timeout: ReturnType<typeof setTimeout>
  let bounce: Animation | undefined
  let drops: Animation[] = []

  function reset() {
    angles = []
    clicks = 0
    phase = 'idle'
  }

  function drop(piece: HTMLElement, center: number) {
    const drift = (Math.random() - 0.35) * 42
    const spin = (Math.random() < 0.5 ? -1 : 1) * (75 + Math.random() * 160)
    const bottom = center + Math.hypot(piece.offsetHeight, piece.offsetWidth) / 2
    const at = (fraction: number, lift = 0) =>
      `translate(${drift * fraction}px, calc(100dvh - ${bottom + lift}px)) rotate(${spin * fraction}deg)`
    return piece.animate(
      [
        { transform: 'translate(0,0) rotate(0deg)', offset: 0, easing: 'cubic-bezier(.36,0,.75,.36)' },
        { transform: at(0.82), offset: 0.52, easing: 'ease-out' },
        { transform: at(0.91, 18 + Math.random() * 32), offset: 0.61, easing: 'ease-in' },
        { transform: at(0.98), offset: 0.7, opacity: 1 },
        { transform: at(1, 5), offset: 0.74, opacity: 1 },
        { transform: at(1), offset: 0.78, opacity: 1 },
        { transform: at(1), opacity: 0 },
      ],
      { duration: 1100 + Math.random() * 140, delay: spring + Math.random() * 135, fill: 'forwards' },
    )
  }

  function click() {
    if (phase === 'gone') return
    if (phase === 'falling' || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    clearTimeout(timeout)
    bounce?.cancel()
    const parts = Array.from(lockup.querySelectorAll<HTMLElement>('.piece'))
    const center = lockup.getBoundingClientRect().top + lockup.offsetHeight / 2
    phase = 'tilted'
    const candidates = parts.map((_, i) => i).filter((i) => !angles[i])
    const count = Math.min(candidates.length, 2 + Math.floor(Math.random() * 4))
    for (let i = 0; i < count; i++) {
      const index = candidates.splice(Math.floor(Math.random() * candidates.length), 1)[0]
      angles[index] = (Math.random() < 0.5 ? -1 : 1) * (10 + Math.random() * 16)
    }
    bounce = lockup.animate(
      [
        { transform: 'scale(1)' },
        { transform: 'scale(1.045,.81) translateY(2px)', offset: 0.21 },
        { transform: 'scale(.975,1.16) translateY(-2px)', offset: 0.47 },
        { transform: 'scale(1.012,.94)', offset: 0.72 },
        { transform: 'scale(1)' },
      ],
      { duration: spring, easing: 'ease-out' },
    )
    if (++clicks < 3) {
      timeout = setTimeout(reset, rest)
      return
    }
    phase = 'falling'
    drops = parts.map((piece) => drop(piece, center))
    // Start the countdown at the last fade, including any stagger or rendering delay.
    void Promise.all(drops.map((d) => d.finished)).then(
      () => {
        phase = 'gone'
        angles = []
        clicks = 0
        for (const d of drops) d.cancel()
        drops = []
        timeout = setTimeout(() => {
          phase = 'returning'
          timeout = setTimeout(reset, 670)
        }, rest)
      },
      () => {
        /* Unmounted before the fall finished. */
      },
    )
  }

  onDestroy(() => {
    clearTimeout(timeout)
    bounce?.cancel()
    for (const d of drops) d.cancel()
  })
</script>

<button
  class="logo"
  class:gone={phase === 'gone'}
  class:returning={phase === 'returning'}
  class:straightening={phase === 'idle'}
  disabled={phase === 'gone'}
  aria-label="EmotionScope"
  onclick={click}
>
  <span class="lockup" aria-hidden="true" bind:this={lockup}>
    <span class="piece"
      ><img src={logo} width="33" height="33" alt="" style:rotate={(angles[0] || 0) + 'deg'} /></span
    >
    <span class="word"
      >{#each Array.from(name) as letter, i}<span class="piece"
          ><span style:rotate={(angles[i + 1] || 0) + 'deg'}>{letter}</span></span
        >{/each}</span
    >
  </span>
  {#if phase === 'returning'}
    {#each ['red', 'cyan'] as color}
      <span aria-hidden="true" class={'slice ' + color}
        ><img src={logo} width="33" height="33" alt="" />{name}</span
      >
    {/each}
  {/if}
</button>

<style>
  .logo {
    position: relative;
    border-radius: 9px;
    font-size: 21px;
    font-weight: 700;
    letter-spacing: -0.92px;
    margin-right: clamp(35px, 4.8vw, 88px);
  }
  .logo:active:not(:disabled) {
    transform: none;
  }
  .logo.gone {
    visibility: hidden;
  }
  .lockup,
  .slice {
    display: flex;
    align-items: center;
    gap: 9px;
    pointer-events: none;
  }
  .word {
    display: flex;
  }
  .piece,
  .piece > * {
    display: block;
  }
  .piece > * {
    transition: rotate 260ms cubic-bezier(0.25, 1.75, 0.5, 1);
  }
  .straightening .piece > * {
    transition: rotate 540ms cubic-bezier(0.22, 0.8, 0.2, 1);
  }
  .returning .lockup {
    animation: sync 640ms ease-out both;
  }
  .slice {
    position: absolute;
    inset: 0;
    animation: tear 640ms steps(1, end) both;
  }
  .red {
    --offset: -4px;
    color: #ff365e;
    filter: drop-shadow(-1px 0 #ff365e);
  }
  .cyan {
    --offset: 4px;
    color: #00bfd4;
    filter: drop-shadow(1px 0 #00bfd4);
    animation-delay: 27ms;
    animation-direction: reverse;
  }
  @keyframes sync {
    from {
      opacity: 0;
      clip-path: inset(45% 0 45%);
    }
    22% {
      opacity: 0.78;
      clip-path: inset(0);
    }
    50% {
      opacity: 1;
    }
    to {
      opacity: 1;
      clip-path: inset(0);
    }
  }
  @keyframes tear {
    0%,
    100% {
      opacity: 0;
    }
    6% {
      opacity: 1;
      clip-path: inset(23% 0 57%);
      translate: var(--offset);
    }
    15% {
      clip-path: inset(56% 0 28%);
      translate: calc(var(--offset) * 1.6);
    }
    25% {
      clip-path: inset(30% 0 63%);
      translate: var(--offset);
    }
    36%,
    75% {
      opacity: 0;
    }
    56% {
      opacity: 0.85;
      clip-path: inset(63% 0 24%);
      translate: var(--offset);
    }
    66% {
      clip-path: inset(20% 0 73%);
      translate: calc(var(--offset) * 0.5);
    }
  }
  @media (max-width: 990px) {
    .logo {
      margin-right: 22px;
    }
  }
</style>
