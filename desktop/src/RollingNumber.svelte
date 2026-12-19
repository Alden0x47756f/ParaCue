<script lang="ts">
  let { value }: { value: string } = $props()
  // Align by place value so adding a leading digit leaves unchanged digits still.
  function roll(node: HTMLElement, digit: string) {
    let previous = digit
    let motion: Animation | undefined
    return {
      update(next: string) {
        if (previous === next) return
        const old = previous
        previous = next
        motion?.cancel()
        if (!/^[0-9]{2}$/.test(old + next) || matchMedia('(prefers-reduced-motion: reduce)').matches) return
        node.dataset.old = old
        motion = node.animate([{ transform: 'translateY(100%)' }, { transform: 'translateY(0)' }], {
          duration: 360,
          easing: 'cubic-bezier(.2,.78,.22,1)',
        })
      },
      destroy() {
        motion?.cancel()
      },
    }
  }
</script>

<span class="digits"
  >{#each Array.from(value) as digit, i (value.length - i)}<span use:roll={digit}>{digit}</span>{/each}</span
>

<style>
  .digits {
    display: inline-flex;
    vertical-align: bottom;
    overflow: hidden;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  .digits span {
    position: relative;
    display: inline-block;
  }
  .digits span::before {
    content: attr(data-old);
    position: absolute;
    left: 0;
    bottom: 100%;
    height: 100%;
  }
</style>
