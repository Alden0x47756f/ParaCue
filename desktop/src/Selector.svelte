<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount } from 'svelte'
  import { getCurrentWindow } from '@tauri-apps/api/window'
  import { host } from './api'
  let start = $state<number[]>([]),
    end = $state<number[]>([])
  let selecting = $state(false)
  let hint = $state(tr('在屏幕上拖动框选，按 Esc 取消'))
  let dpr = $state(window.devicePixelRatio)
  let x = $derived(Math.min(start[0] || 0, end[0] || 0)),
    y = $derived(Math.min(start[1] || 0, end[1] || 0))
  let w = $derived(Math.abs((start[0] || 0) - (end[0] || 0))),
    h = $derived(Math.abs((start[1] || 0) - (end[1] || 0)))
  async function submit(e: PointerEvent) {
    if (!selecting) return
    selecting = false
    end = [e.clientX, e.clientY]
    if (w * dpr < 48 || h * dpr < 48) {
      hint = tr('选区过小，请重新拖动')
      start = []
      end = []
      return
    }
    await host('finish_region', {
      rect: {
        x: Math.round(x * dpr),
        y: Math.round(y * dpr),
        w: Math.floor(w * dpr),
        h: Math.floor(h * dpr),
      },
    })
  }
  onMount(() => {
    document.body.classList.add('selector')
    document.documentElement.classList.add('selector')
    void getCurrentWindow()
      .scaleFactor()
      .then((f) => (dpr = f))
  })
</script>

<svelte:window
  onkeydown={(e) => {
    if (e.key === 'Escape') void host('finish_region', { rect: null })
  }}
/>
<div
  class="target"
  role="application"
  onpointerdown={(e) => {
    e.currentTarget.setPointerCapture(e.pointerId)
    selecting = true
    start = end = [e.clientX, e.clientY]
  }}
  onpointermove={(e) => {
    if (selecting)
      end = [Math.min(innerWidth, Math.max(0, e.clientX)), Math.min(innerHeight, Math.max(0, e.clientY))]
  }}
  onpointerup={submit}
>
  <div
    class="cutout"
    style:left={x + 'px'}
    style:top={y + 'px'}
    style:width={w + 'px'}
    style:height={h + 'px'}
  ></div>
  <span>{selecting ? Math.round(w * dpr) + ' × ' + Math.round(h * dpr) + ' px' : hint}</span>
</div>

<style>
  :global(html.selector),
  :global(body.selector) {
    background: transparent !important;
  }
  .target {
    position: absolute;
    inset: 0;
    cursor: crosshair;
    user-select: none;
    overflow: hidden;
    background: #00000001;
  }
  .cutout {
    position: absolute;
    box-shadow: 0 0 0 10000px #0006;
    outline: 2px solid white;
    pointer-events: none;
  }
  span {
    position: absolute;
    left: 50%;
    top: 24px;
    transform: translateX(-50%);
    padding: 12px 22px;
    background: #111d;
    color: white;
    border-radius: 999px;
    font-size: 15px;
    pointer-events: none;
  }
</style>
