<script lang="ts">
  import { tr } from './i18n.svelte'
  import { studio as s } from './studio.svelte'
  import { ended, percent, rpc, type Page } from './api'
  import { untrack } from 'svelte'
  let { reload, segment }: { reload?: () => Promise<void>; segment?: number } = $props()
  let selected = $derived(segment ?? s.segment)
  let item = $derived(s.item!)
  let hasText = $state<boolean>()
  let requested = $state(false)
  async function check() {
    const target = selected
    const page = await rpc<Page>('events', {
      id: item.id,
      query: { topics: ['speech.text'], segment_id: target, limit: 1 },
    })
    if (target === selected) hasText = !!page.data.length
  }
  $effect(() => {
    if (selected >= 0)
      untrack(() => {
        hasText = undefined
        void check().catch(s.fail)
      })
  })
  $effect(() => {
    if (requested && !item.repairing) {
      requested = false
      if (!item.repair_error)
        void check()
          .then(() => reload?.())
          .catch(s.fail)
    }
  })
</script>

<div class="fallback-text">
  {#if item.repairing}
    {tr("正在本地补转写")} {percent(item.repair_progress)}
  {:else if hasText && s.followPlayback && !reload && segment === undefined}
    <span>{tr("已播放的部分还没有完整台词。")}</span>
    <button class="text-button" onclick={() => s.toggleScope()}>{tr("查看全部结果")}</button>
  {:else if hasText}
    {tr("当前范围内没有完整台词，请扩大选区或切换片段。")}
  {:else if !ended(item)}
    {item.modules.includes('speech.text') ? tr('等待本地转写定稿。') : tr('未开启字幕。结束分析后可在本地补转写。')}
  {:else if hasText === false}
    <span
      >{item.repair_error ||
        (!item.modules.includes('speech.text')
          ? tr('此会话未开启字幕。')
          : !item.request.retention.transcript
            ? tr('这段会话没有保留字幕。')
            : tr('当前片段没有可用台词，请确认音轨中有说话声。'))}</span
    >
    {#if s.asset?.path && s.asset.audio_tracks.length}
      <button
        class="secondary compact"
        onclick={async () => {
          await s.repair(selected)
          requested = !!s.item?.repairing
        }}>{tr("本地补转写")}</button
      >
      <small
        >{tr("只重读本段音轨，")}{item.request.retention.signals ? tr('新字幕随会话保存。') : tr('字幕仅本次可见。')}</small
      >
    {:else}
      <span
        >{s.asset?.origin === 'web'
          ? s.asset.web_source
            ? tr('请先在播放器重新获取视频。')
            : tr('此会话未保存原链接。')
          : tr('需先重新关联原片。')}</span
      >
    {/if}
  {/if}
</div>

<style>
  .fallback-text {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    justify-content: center;
    padding: 12px;
    font-size: 13px;
    color: var(--slate);
    line-height: 1.55;
    white-space: normal;
  }
  small {
    width: 100%;
    text-align: center;
    color: var(--steel);
    font-size: 12px;
  }
</style>
