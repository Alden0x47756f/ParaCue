<script lang="ts">
  import { tr } from './i18n.svelte'
  import AudioFinish from './AudioFinish.svelte'
  import { Maximize2, Flag, Pause, Play, Square, AudioLines, ScanFace } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, zh, describe, percent } from './api'
  let item = $derived(s.item!)
  let visual = $derived(item.request.channels.includes('visual'))
  let audio = $derived(item.request.channels.includes('audio'))
  let paused = $derived(item.status === 'paused')
  let face = $derived(s.readings['face.expression'])
  let action = $derived(s.action)
  let voice = $derived(s.readings['audio.expression'])
  let vad = $derived(s.readings['audio.vad'])
  let recording = $derived(item.request.mode === 'batch')
  let label = $derived(
    paused
      ? tr('已暂停')
      : item.ending
        ? tr('正在结束')
        : item.status === 'preparing'
          ? tr('正在加载')
          : recording
            ? tr('录制中')
            : tr('采集中'),
  )
</script>

<main aria-label={tr("实时小窗")}>
  {#if s.captureStopped}<AudioFinish />{/if}
  <section data-tauri-drag-region>
    <i class:paused data-tauri-drag-region></i><b data-tauri-drag-region>{label}</b><span
      class="time"
      data-tauri-drag-region>{formatTime(s.position, false)}</span
    >
    <span class="spacer" data-tauri-drag-region></span>
    <button
      class="icon small"
      title={tr("添加标记")}
      aria-label={tr("添加标记")}
      disabled={!s.running || item.ending}
      onclick={() => s.shortcut('marker')}><Flag size={16} /></button
    >
    <button
      class="icon small"
      title={paused ? tr('恢复') : tr('暂停')}
      aria-label={paused ? tr('恢复') : tr('暂停')}
      disabled={item.ending}
      onclick={() => s.control(paused ? 'resume' : 'pause')}
      >{#if paused}<Play size={16} />{:else}<Pause size={16} />{/if}</button
    >
    <button class="primary compact" disabled={item.ending} onclick={() => s.control('finish')}
      ><Square size={12} fill="currentColor" />{tr("结束")}</button
    >
    <button
      class="icon small"
      title={tr("返回工作台 (Esc)")}
      aria-label={tr("恢复主窗口")}
      onclick={() => s.setCompact(false)}><Maximize2 size={16} /></button
    >
  </section>
  <div class="readings">
    {#if visual}
      <div>
        <small><ScanFace size={15} />{zh(item.kind)}</small>
        <strong class="ellipsis"
          >{recording
            ? tr('录后分析')
            : action
              ? describe(action)
              : face?.data.top
                ? zh(face.data.top) + ' ' + percent(face.data.scores?.[face.data.top])
                : s.current['face.box']?.status === 'ok'
                  ? tr('已检测到人脸')
                  : tr('暂无读数')}</strong
        >
      </div>
    {/if}
    {#if audio}
      <div>
        <small><AudioLines size={15} />{zh(item.request.source.audio?.kind ?? item.kind)}</small>
        <strong class="ellipsis"
          >{recording
            ? tr('录后分析')
            : (voice && describe(voice)) ||
              (vad ? (vad.data.speech ? tr('有人声') : tr('无语音')) : tr('暂无读数'))}</strong
        >
      </div>
    {/if}
  </div>
</main>

<style>
  main {
    height: 100%;
    display: flex;
    flex-direction: column;
  }
  section {
    user-select: none;
    height: 53px;
    padding: 0 14px;
    gap: 9px;
    display: flex;
    align-items: center;
    border-bottom: 1px solid var(--line);
  }
  section .spacer {
    align-self: stretch;
  }
  section i {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--mark);
  }
  section i.paused {
    background: #a6a8b0;
  }
  b {
    font-weight: 600;
  }
  .time {
    color: var(--steel);
  }
  .readings {
    display: flex;
    flex: 1;
    padding: 10px 0;
  }
  .readings > div {
    min-width: 0;
    flex: 1;
    padding: 0 18px;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 3px;
  }
  .readings > div + div {
    border-left: 1px solid var(--line);
  }
  small {
    display: flex;
    align-items: center;
    gap: 7px;
    color: var(--steel);
    font-size: 13px;
  }
  strong {
    font-size: 18px;
    font-weight: 600;
  }
</style>
