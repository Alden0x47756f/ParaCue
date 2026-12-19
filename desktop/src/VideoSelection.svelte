<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onDestroy, untrack } from 'svelte'
  import FrameLock from './FrameLock.svelte'
  import { studio as s } from './studio.svelte'
  import type { VideoRegion } from './api'

  let { frame }: { frame: { left: number; top: number; w: number; h: number } } = $props()
  let active = $derived(s.selectingRegion)
  let saved = $derived((s.item?.request ?? s.form)?.visual_region)
  let draft = $state<VideoRegion | null>(null)
  let origin = $state<{ id: number; x: number; y: number }>()
  let shown = $derived(active ? draft : s.running || s.form ? saved : null)
  let busy = $state(false)
  let tooSmall = $state(false)
  const clamp = (n: number) => Math.min(1, Math.max(0, n))
  function position(e: PointerEvent) {
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
    return { x: clamp((e.clientX - rect.left) / rect.width), y: clamp((e.clientY - rect.top) / rect.height) }
  }
  function down(e: PointerEvent) {
    if (busy || origin || !e.isPrimary || e.button !== 0) return
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
    origin = { id: e.pointerId, ...position(e) }
    draft = null
    tooSmall = false
  }
  function move(e: PointerEvent) {
    if (!origin || origin.id !== e.pointerId) return
    const { x, y } = position(e)
    draft = [Math.min(x, origin.x), Math.min(y, origin.y), Math.abs(x - origin.x), Math.abs(y - origin.y)]
  }
  function finish(e: PointerEvent) {
    if (origin?.id !== e.pointerId) return
    move(e)
    origin = undefined
    if (!draft || draft[2] * frame.w < 12 || draft[3] * frame.h < 12) {
      draft = null
      tooSmall = true
    }
  }
  function resetDrag() {
    if (!origin) return
    origin = undefined
    draft = saved ?? null
  }
  async function apply(region: VideoRegion | null) {
    if (busy) return
    busy = true
    try {
      await s.applyVideoRegion(region)
    } finally {
      busy = false
    }
  }
  function cancel() {
    if (!busy) s.selectingRegion = false
  }
  function key(e: KeyboardEvent) {
    if (!active || e.isComposing || s.dialog !== 'none') return
    if (e.key === 'Escape') cancel()
    else if (e.key === 'Enter' && draft && !origin && !(e.target instanceof HTMLButtonElement))
      void apply(draft)
  }
  $effect(() => {
    if (active) {
      draft = untrack(() => saved ?? null)
      origin = undefined
      tooSmall = false
    }
  })
  onDestroy(() => {
    s.selectingRegion = false
  })
</script>

<svelte:window onkeydown={key} />
{#if active || shown}
  <div
    class="region"
    class:active
    style:left={frame.left + 'px'}
    style:top={frame.top + 'px'}
    style:width={frame.w + 'px'}
    style:height={frame.h + 'px'}
  >
    {#if active}
      <button
        class="surface"
        aria-label={tr("拖动框选视频画面")}
        onpointerdown={down}
        onpointermove={move}
        onpointerup={finish}
        onlostpointercapture={resetDrag}
        onpointercancel={resetDrag}
      ></button>
    {/if}
    {#if shown}
      {#if !active}<FrameLock rect={shown} />{/if}
      <div
        class="outline"
        style:left={shown[0] * 100 + '%'}
        style:top={shown[1] * 100 + '%'}
        style:width={shown[2] * 100 + '%'}
        style:height={shown[3] * 100 + '%'}
      ></div>
    {/if}
  </div>
{/if}
{#if active && !origin}
  <div class="options">
    {#if !draft}<span>{tooSmall ? tr('选区过小，请重新拖动') : tr('在画面上拖动，框住要分析的人物')}</span>{/if}
    <button disabled={busy} onclick={cancel}>{tr("取消")}</button>
    {#if saved}<button disabled={busy} onclick={() => apply(null)}>{tr("恢复全画面")}</button>{/if}
    {#if draft}<button class="apply" disabled={busy} onclick={() => apply(draft)}
        >{s.item && !s.running ? tr('用选区重新分析') : tr('应用选区')}</button
      >{/if}
  </div>
{/if}

<style>
  .region {
    position: absolute;
    pointer-events: none;
    overflow: hidden;
    z-index: 4;
  }
  .surface {
    position: absolute;
    inset: 0;
    cursor: crosshair;
    border-radius: 0;
    pointer-events: auto;
    touch-action: none;
  }
  .outline {
    position: absolute;
    border: 1.5px solid #60f1ce;
    pointer-events: none;
  }
  .active .outline {
    box-shadow: 0 0 0 100vmax #0008;
  }
  .active:not(:has(.outline)) {
    background: #0003;
  }
  .options {
    position: absolute;
    bottom: 14px;
    left: 50%;
    transform: translateX(-50%);
    display: flex;
    align-items: center;
    justify-content: center;
    flex-wrap: wrap;
    gap: 6px;
    width: max-content;
    max-width: 96%;
    background: #111d;
    color: white;
    font-size: 13px;
    padding: 6px;
    border-radius: 18px;
    z-index: 5;
  }
  .options span {
    padding: 0 8px;
  }
  .options button {
    padding: 5px 12px;
    color: white;
  }
  .options button:hover {
    background: #fff2;
  }
  .options .apply {
    background: white;
    color: #111;
  }
  .options .apply:hover {
    background: #eee;
  }
</style>
