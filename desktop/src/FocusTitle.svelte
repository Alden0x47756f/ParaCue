<script lang="ts">
  import { onMount } from 'svelte'
  let { text }: { text: string } = $props()
  let revealing = $state(false)
  onMount(() => {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches || text.length > 48) return
    revealing = true
    // Keep normal text shaping, line breaks and selection after the short reveal.
    const timer = setTimeout(() => (revealing = false), 560)
    return () => clearTimeout(timer)
  })
</script>

{#if revealing}<span
    >{#each Array.from(text) as char, i}<span style:animation-delay={Math.min(i, 8) * 30 + 'ms'}>{char}</span
      >{/each}</span
  >{:else}{text}{/if}

<style>
  @media (prefers-reduced-motion: no-preference) {
    span span {
      display: inline-block;
      animation: focus 310ms cubic-bezier(0.2, 0.72, 0.3, 1) both;
    }
    @keyframes focus {
      from {
        opacity: 0;
        filter: blur(6px);
        transform: translateY(0.22em);
      }
      to {
        opacity: 1;
        filter: blur(0);
        transform: none;
      }
    }
  }
</style>
