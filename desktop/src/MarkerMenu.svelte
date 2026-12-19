<script lang="ts">
  import { tr } from './i18n.svelte'
  import { Flag } from '@lucide/svelte'
  import { formatTime } from './api'
  import { studio as s } from './studio.svelte'

  let menu: HTMLDivElement
  let target = $state<{ id: string; point: ReturnType<typeof s.markerAt> }>()

  export function open(e: MouseEvent, ms: number) {
    if (!s.item || !Number.isFinite(ms)) return
    e.preventDefault()
    target = { id: s.item.id, point: s.markerAt(ms) }
    menu.showPopover()
    menu.style.left = Math.max(6, Math.min(e.clientX, innerWidth - menu.offsetWidth - 6)) + 'px'
    menu.style.top = Math.max(6, Math.min(e.clientY, innerHeight - menu.offsetHeight - 6)) + 'px'
    menu.querySelector('button')?.focus({ preventScroll: true })
  }
  async function add() {
    const selection = target
    menu.hidePopover()
    if (document.fullscreenElement) await document.exitFullscreen()
    if (selection && s.item?.id === selection.id) s.openMarker(selection.point)
  }
</script>

<div class="marker-menu" popover="auto" bind:this={menu}>
  <button onclick={add}
    ><Flag size={15} />{tr("添加标记")}<span class="time">{formatTime(target?.point.at_ms ?? 0)}</span></button
  >
</div>

<style>
  .marker-menu {
    position: fixed;
    inset: auto;
    margin: 0;
    background: var(--glass-tint);
    color: var(--ink);
    border: 1px solid var(--line);
    border-radius: 12px;
    box-shadow: 0 8px 30px #10203524;
    padding: 5px;
  }
  button {
    padding: 10px 12px;
    border-radius: 8px;
    font-size: 14px;
  }
  button:hover {
    background: var(--soft);
  }
  span {
    font-size: 12px;
    color: var(--steel);
    min-width: 86px;
    text-align: right;
  }
</style>
