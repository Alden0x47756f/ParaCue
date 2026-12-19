<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount } from 'svelte'
  import type { Rect } from './api'
  let {
    frame,
    cancel,
    confirm,
  }: {
    frame: ArrayBuffer
    cancel: () => void
    confirm: (rect: Rect, size: [number, number]) => void
  } = $props()
  const [width, height, pw, ph] = $derived(new Uint32Array(frame, 0, 4))
  let canvas: HTMLCanvasElement
  let drag = $state<{ id: number; x: number; y: number }>()
  let rect = $state<Rect>()
  const valid = $derived(rect && rect.w >= 48 && rect.h >= 48)
  onMount(() => {
    const pixels = new Uint8ClampedArray(frame, 16)
    canvas.getContext('2d')!.putImageData(new ImageData(pixels, pw, ph), 0, 0)
  })
  function point(e: PointerEvent) {
    const b = canvas.getBoundingClientRect()
    return {
      x: Math.min(width, Math.max(0, Math.round(((e.clientX - b.left) * width) / b.width))),
      y: Math.min(height, Math.max(0, Math.round(((e.clientY - b.top) * height) / b.height))),
    }
  }
  function move(e: PointerEvent) {
    if (!drag || drag.id !== e.pointerId) return
    const { x, y } = point(e)
    rect = {
      x: Math.min(x, drag.x),
      y: Math.min(y, drag.y),
      w: Math.abs(x - drag.x),
      h: Math.abs(y - drag.y),
    }
  }
  function submit() {
    if (rect && valid && !drag) confirm(rect, [width, height])
  }
</script>

<svelte:window
  onkeydown={(e) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      cancel()
    }
  }}
/>
<div class="window-crop" style:width={'min(100%, ' + pw + 'px, (88vh - 175px) * ' + pw / ph + ')'}>
  <canvas
    bind:this={canvas}
    width={pw}
    height={ph}
    aria-label={tr("拖动框选窗口里的画面")}
    onpointerdown={(e) => {
      if (e.button !== 0 || drag) return
      canvas.setPointerCapture(e.pointerId)
      drag = { id: e.pointerId, ...point(e) }
      rect = undefined
    }}
    onpointermove={move}
    onpointerup={(e) => {
      if (drag?.id === e.pointerId) {
        move(e)
        drag = undefined
      }
    }}
    onpointercancel={() => {
      drag = undefined
      rect = undefined
    }}
  ></canvas>
  {#if rect}
    <div
      class="bounds"
      style:left={(rect.x / width) * 100 + '%'}
      style:top={(rect.y / height) * 100 + '%'}
      style:width={(rect.w / width) * 100 + '%'}
      style:height={(rect.h / height) * 100 + '%'}
    ></div>
  {/if}
</div>
<footer>
  <span class="small-text"
    >{rect
      ? !valid && !drag
        ? tr('选区宽高至少 48 像素')
        : rect.w + ' × ' + rect.h + ' px'
      : tr('拖动框选要分析的区域')}</span
  >
  <span class="spacer"></span>
  <button class="text-button" onclick={() => (rect = { x: 0, y: 0, w: width, h: height })}>{tr("整个窗口")}</button>
  <button class="secondary" onclick={cancel}>{tr("返回")}</button>
  <button class="primary" onclick={submit} disabled={!valid || !!drag}>{tr("确认选区")}</button>
</footer>

<style>
  .window-crop {
    position: relative;
    width: fit-content;
    max-width: 100%;
    margin: auto;
    overflow: hidden;
    border-radius: 9px;
    background: var(--surface);
    user-select: none;
  }
  canvas {
    display: block;
    max-width: 100%;
    max-height: calc(88vh - 175px);
    cursor: crosshair;
    touch-action: none;
  }
  .bounds {
    position: absolute;
    pointer-events: none;
    box-shadow: 0 0 0 3000px #0c142b80;
    outline: 2px solid white;
    outline-offset: -2px;
  }
</style>
