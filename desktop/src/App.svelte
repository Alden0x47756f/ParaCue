<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount } from 'svelte'
  import { listen } from '@tauri-apps/api/event'
  import { droppedPath } from './dropFile'
  import { getCurrentWindow } from '@tauri-apps/api/window'
  import {
    Settings,
    Minus,
    Square,
    Copy,
    Upload,
    LoaderCircle,
    X,
    Plus,
    Info,
    RotateCcw,
    Keyboard,
  } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { windowAction, ended } from './api'
  import Compact from './Compact.svelte'
  import Home from './Home.svelte'
  import Workbench from './Workbench.svelte'
  import Dialogs from './Dialogs.svelte'
  import Prompt from './Prompt.svelte'
  import { confirm, dismiss, prompts } from './prompts.svelte'
  import Brand from './Brand.svelte'
  import LanguageSwitch from './LanguageSwitch.svelte'
  import './motion.css'
  let initialized = $state(false)
  let testOnOpen = $state(false)
  async function initialize() {
    await s.init()
    initialized = true
    if (
      !s.settings ||
      s.settings.benchmark_seen ||
      s.error ||
      s.page !== 'home' ||
      s.dialog !== 'none' ||
      prompts.current
    )
      return
    const test = await confirm(
      tr('用 60 秒测试这台电脑，为你推荐合适的分析速度。'),
      {
        title: tr('先测一下电脑性能？'),
        okLabel: tr('开始测试'),
        cancelLabel: tr('跳过'),
      },
      true,
    )
    await s.task(() => s.configure({ benchmark_seen: true }))
    if (test && s.dialog === 'none' && s.page === 'home') {
      testOnOpen = true
      s.dialog = 'benchmark'
    }
  }
  $effect(() => {
    if (s.dialog !== 'benchmark') testOnOpen = false
  })
  let dragging = $state(false)
  let dropReady = $derived(
    !!s.settings && !s.busy && !prompts.current && s.dialog === 'none' && !s.compact && !s.isRealtime,
  )
  let awaitingPath = false
  let hoverTimeout: ReturnType<typeof setTimeout> | undefined
  function clearDrag() {
    clearTimeout(hoverTimeout)
    dragging = false
  }
  function canDrop() {
    return dropReady && !s.selectingRegion && !document.querySelector('dialog[open]')
  }
  function dragOver(e: DragEvent) {
    const data = e.dataTransfer
    if (!data?.types.includes('Files')) return
    e.preventDefault()
    const ready = canDrop() && !awaitingPath
    data.dropEffect = ready ? 'copy' : 'none'
    dragging = ready || s.isRealtime
    // Explorer can cancel a drag without sending a final dragleave.
    clearTimeout(hoverTimeout)
    hoverTimeout = setTimeout(clearDrag, 850)
  }
  function dragLeave(e: DragEvent) {
    if (!e.relatedTarget) clearDrag()
  }
  async function drop(e: DragEvent) {
    clearDrag()
    const data = e.dataTransfer
    if (!data?.types.includes('Files')) return
    e.preventDefault()
    if (!canDrop() || awaitingPath) return
    if (data.files.length > 1) return s.singleFileOnly()
    if (!data.files.length || data.items[0]?.webkitGetAsEntry()?.isDirectory) {
      s.error = { code: 'DROP_FILE', message: tr('请拖入一个视频、音频或图片文件。') }
      return
    }
    awaitingPath = true
    try {
      const path = await droppedPath(data.files[0])
      if (!canDrop()) return
      if (path) await s.importPaths([path])
      else s.error = { code: 'DROP_FILE', message: tr('无法读取拖入的文件，请点击「导入文件」选择。') }
    } finally {
      awaitingPath = false
    }
  }
  const appWindow = getCurrentWindow()
  let maximized = $state(false)
  async function syncWindow() {
    maximized = await appWindow.isMaximized()
  }
  let closing = false
  import { modelBusy } from './api'
  let activeCount = $derived(
    s.jobs.filter((j) => (!ended(j) && !j.interrupted) || modelBusy(j) || j.repairing).length,
  )
  async function close() {
    if (prompts.current) return dismiss()
    await s.savePlayback()
    if (s.compact) await s.setCompact(false)
    await s.refresh()
    if (
      activeCount ||
      s.running ||
      (s.urlAsset && ['resolving', 'downloading'].includes(s.urlAsset.status)) ||
      s.asset?.preview_status === 'working'
    ) {
      s.dialog = 'close'
    } else if (!closing) {
      closing = true
      await windowAction('exit').catch((e) => {
        closing = false
        s.fail(e)
      })
    }
  }
  async function enterHistory() {
    if (s.page !== 'history') await s.navigate('history')
  }
  function keyboard(e: KeyboardEvent) {
    const element = e.target as HTMLElement
    if (
      document.querySelector(
        '#analysis-tools:popover-open, #range-tools:popover-open, .marker-menu:popover-open',
      )
    )
      return
    if (s.selectingRegion) return
    if (s.dialog !== 'none' || prompts.current || document.querySelector('dialog[open]')) return
    if (s.compact) {
      if (e.key === 'Escape') void s.setCompact(false)
      return
    }
    if (e.ctrlKey && e.key.toLowerCase() === 'o') {
      e.preventDefault()
      if (s.settings && !s.isRealtime && !s.busy) void s.choose()
      return
    }
    if (['INPUT', 'SELECT', 'OPTION', 'TEXTAREA'].includes(element?.tagName) || element?.isContentEditable)
      return
    if (e.key === '?' || e.key === 'F1') {
      e.preventDefault()
      s.dialog = 'help'
      return
    }
    if (s.page !== 'work' || e.ctrlKey || e.altKey || e.metaKey) return
    if (
      !e.isComposing &&
      !e.shiftKey &&
      (e.code === 'KeyA' || e.code === 'KeyD') &&
      s.item &&
      s.item.kind !== 'image' &&
      !s.inspection &&
      s.showTimeline &&
      s.zoom > 1
    ) {
      e.preventDefault()
      s.panWindow(e.code === 'KeyA' ? -1 : 1)
    }
    if (e.code === 'Space' && s.duration > 0 && !s.capturing && !s.playLocked) {
      if (element?.tagName === 'BUTTON' && element.matches(':focus-visible')) return
      e.preventDefault()
      const end =
        (s.running || s.followPlayback) && s.item?.request.follow_player
          ? (s.item.request.range.to_ms ?? s.duration)
          : s.duration
      if (s.position >= end - 10) s.seek(s.item?.request.range.from_ms ?? 0)
      s.togglePlayback()
    }
    if (e.key === 'm' || e.key === 'M') {
      if (s.item) s.openMarker()
    }
    if (e.key === 'Escape') {
      if (s.focusId) s.focusId = ''
      else s.selection = null
    }
    if ((e.key === 'ArrowRight' || e.key === 'ArrowLeft') && !s.capturing && s.duration && !s.playLocked) {
      e.preventDefault()
      const step = e.key === 'ArrowRight' ? 1 : -1
      if (!s.asset?.video || e.shiftKey || !s.asset?.path)
        s.seek(s.position + step * (e.shiftKey ? 5000 : 1000))
      else s.seek(s.position, step)
    }
  }
  onMount(() => {
    const cleanup: (() => void)[] = []
    let alive = true
    const register = (p: Promise<() => void>) =>
      void p
        .then((fn) => {
          if (alive) cleanup.push(fn)
          else fn()
        })
        .catch(s.fail)
    register(listen('close-requested', close))
    register(appWindow.onResized(() => void syncWindow().catch(s.fail)))
    void syncWindow().catch(s.fail)
    register(
      listen<string | { name: string; target: string | null }>('shortcut', ({ payload }) => {
        if (prompts.current) return
        const { name, target } = typeof payload === 'string' ? { name: payload, target: null } : payload
        void s.shortcut(name, target).catch(s.fail)
      }),
    )
    register(
      listen<string[]>('open-files', (e) => {
        if (!prompts.current && !s.isRealtime && s.dialog === 'none' && !s.busy && e.payload.length)
          void s.importPaths(e.payload)
      }),
    )
    register(
      listen<string>('open-file', (e) => {
        if (!prompts.current && !s.isRealtime && s.dialog === 'none' && !s.busy)
          void s.importPaths([e.payload])
      }),
    )
    const timer = setInterval(() => void s.poll(), 480)
    void initialize()
    return () => {
      alive = false
      clearInterval(timer)
      clearDrag()
      for (const fn of cleanup) fn()
      s.stopWatch()
    }
  })
</script>

<svelte:window
  onkeydown={keyboard}
  ondragenter={dragOver}
  ondragover={dragOver}
  ondragleave={dragLeave}
  ondrop={drop}
/>
{#if s.compact && s.item}
  <Compact />
{/if}
<header
  class="bar"
  class:concealed={!!(s.compact && s.item)}
  data-tauri-drag-region
  data-initialized={initialized}
>
  <Brand />
  <nav>
    <button class:active={s.page !== 'history'} onclick={() => s.navigate('home')}>{tr("工作台")}</button>
    <button class:active={s.page === 'history'} onclick={enterHistory}
      >{tr("会话记录")}{#if activeCount}<span class="count">{activeCount}</span>{/if}</button
    >
  </nav>
  <span class="spacer" data-tauri-drag-region></span>
  {#if s.page === 'work' && !s.isRealtime}
    <button class="secondary compact" onclick={() => s.choose()} disabled={!s.settings || !!s.busy}
      ><Plus size={15} />{tr("导入")}</button
    >
    <span class="divider"></span>
  {/if}
  <LanguageSwitch />
  <button class="icon" title={tr("快捷键  F1")} aria-label={tr("快捷键")} onclick={() => (s.dialog = 'help')}
    ><Keyboard size={19} strokeWidth={1.7} /></button
  >
  <button
    class="icon"
    title={tr("设置")}
    disabled={!s.settings}
    aria-label={tr("设置")}
    onclick={() => (s.dialog = 'settings')}><Settings size={19} strokeWidth={1.8} /></button
  >
  <div class="window-controls">
    <button aria-label={tr("最小化")} title={tr("最小化")} onclick={() => appWindow.minimize().catch(s.fail)}
      ><Minus size={17} /></button
    >
    <button
      aria-label={maximized ? tr('还原') : tr('最大化')}
      title={maximized ? tr('还原') : tr('最大化')}
      onclick={() => appWindow.toggleMaximize().catch(s.fail)}
    >
      {#if maximized}<Copy size={14} />{:else}<Square size={14} />{/if}
    </button>
    <button aria-label={tr("关闭窗口")} title={tr("关闭窗口")} onclick={close}><X size={18} /></button>
  </div>
</header>
{#if !(s.compact && s.item)}
  {#if s.page === 'work'}
    <Workbench />
  {:else}
    <div class="scroll"><Home {dragging} /></div>
  {/if}
  {#if dragging && (s.page !== 'home' || s.isRealtime)}
    <div class="curtain">
      <Upload size={34} strokeWidth={1.5} />{s.isRealtime ? tr('请先结束当前实时分析') : tr('松开鼠标导入文件')}
    </div>
  {/if}
{/if}
{#if s.busy}<div class="progress" role="status"><LoaderCircle class="spin" size={16} />{tr(s.busy)}</div>{/if}
{#if s.dialog !== 'none'}<Dialogs {testOnOpen} />{/if}
{#if prompts.current}
  {#key prompts.current}<Prompt />{/key}
{/if}
{#if s.error && s.dialog === 'none'}
  <div class="alert" role="alert">
    <Info size={17} /><span>{tr(s.error.message)}</span>
    {#if !s.settings || s.error.code === 'ENGINE_OFFLINE'}<button class="quiet compact" onclick={initialize}
        ><RotateCcw size={15} />{tr("重试")}</button
      >{/if}
    <button class="icon small" aria-label={tr("关闭提示")} onclick={() => (s.error = null)}><X size={16} /></button>
  </div>
{/if}

<style>
  .bar.concealed {
    position: absolute;
    visibility: hidden;
    pointer-events: none;
  }
  .bar {
    height: 64px;
    flex: none;
    display: flex;
    align-items: center;
    gap: 6px;
    padding-left: clamp(22px, 3.15vw, 58px);
    user-select: none;
    border-bottom: 1px solid var(--line);
    background: white;
    z-index: 4;
  }
  nav {
    height: 100%;
    display: flex;
    align-items: center;
    gap: 34px;
  }
  nav button {
    height: 100%;
    font-weight: 500;
    color: #686b73;
    position: relative;
    border-radius: 0;
    font-size: 14px;
  }
  nav button:hover,
  nav button.active {
    color: var(--ink);
  }
  nav button.active {
    font-weight: 600;
  }
  nav button.active::after {
    content: '';
    display: block;
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 2px;
    border-radius: 4px;
    background: var(--ink);
  }
  .count {
    font-size: 11px;
    line-height: 1.6;
    padding: 0 6px;
    border-radius: 999px;
    background: var(--ink);
    color: white;
  }
  .bar .spacer {
    align-self: stretch;
  }
  .window-controls {
    display: flex;
    align-items: center;
    margin-left: 10px;
    padding: 0 8px 0 12px;
    position: relative;
  }
  .window-controls::before {
    content: '';
    position: absolute;
    left: 0;
    width: 1px;
    height: 18px;
    background: var(--line);
  }
  .window-controls button {
    width: 42px;
    height: 36px;
    border-radius: 8px;
    color: var(--slate);
  }
  .window-controls button:hover {
    background: var(--soft);
    color: var(--ink);
  }
  .window-controls button:last-child:hover {
    background: #c42b1c;
    color: white;
  }
  .bar .divider {
    margin-left: 10px;
  }
  .scroll {
    overflow: auto;
    flex: 1;
    min-height: 0;
  }
  .scroll:has(> :global(.home:not(.history))) {
    overflow: clip;
  }
  .curtain {
    position: fixed;
    inset: 12px;
    border: 2px dashed #687797;
    border-radius: 26px;
    z-index: 300;
    pointer-events: none;
    background: #ffffffee;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 18px;
    font-size: 21px;
    font-weight: 600;
  }
  .progress,
  .alert {
    position: fixed;
    z-index: 500;
    bottom: 28px;
    left: 50%;
    transform: translateX(-50%);
    padding: 12px 20px;
    background: #17181b;
    color: white;
    display: flex;
    align-items: center;
    gap: 12px;
    font-size: 14px;
    border-radius: 16px;
    box-shadow:
      inset 0 1px 0 #ffffff24,
      0 5px 25px #141b2622;
  }
  .alert {
    padding: 10px 12px 10px 19px;
    max-width: 680px;
  }
  .alert span {
    white-space: normal;
    overflow-wrap: anywhere;
  }
  .alert .quiet {
    color: var(--ink);
  }
  .alert .icon {
    color: white;
  }
  .alert .icon:hover {
    color: black;
  }
  @media (max-height: 720px) {
    .bar {
      height: 54px;
    }
  }
  @media (max-width: 990px) {
    .bar {
      padding-left: 17px;
    }
    nav {
      gap: 20px;
    }
  }
</style>
