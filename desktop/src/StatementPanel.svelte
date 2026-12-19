<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount, onDestroy, untrack } from 'svelte'
  import { studio as s } from './studio.svelte'
  import { CloudEditor, cancelCloud } from './cloud.svelte'
  import { Study } from './study.svelte'
  import { formatTime, parseTime, problem } from './api'
  import type { Inspection } from './reaction'
  import CloudForm from './CloudForm.svelte'
  import Research from './Research.svelte'

  let {
    entry: source,
    liveEnd,
    low,
    high,
    jump,
    close,
  }: {
    entry: Inspection
    liveEnd?: number
    low: number
    high: number
    jump: (n: number) => void
    close: () => void
  } = $props()
  const entry = untrack(() => source)
  const { segment, origin } = entry
  const current = s.item!
  const saved = s.study?.target?.id === current.id && s.study.target.segment === segment ? s.study : undefined
  const match =
    saved?.target &&
    (origin === 'line' || (entry.from_ms === saved.target.from_ms && entry.to_ms === saved.target.to_ms))
  const range =
    match && saved?.target
      ? saved.target
      : origin === 'position'
        ? {
            from_ms: Math.max(
              untrack(() => low),
              entry.from_ms - 30000,
            ),
            to_ms: Math.min(
              untrack(() => high),
              entry.to_ms + 15000,
            ),
          }
        : entry
  let study = $state.raw<Study>(match && saved ? saved : new Study())
  let begin = $state(formatTime(range.from_ms)),
    finish = $state(formatTime(range.to_ms))
  let left = $derived(parseTime(begin)),
    right = $derived(parseTime(finish))
  let validation = $derived(
    !(left >= low && right <= high && right > left)
      ? tr('请选取同一连续段内已分析的时段。')
      : right - left > 600000
        ? tr('一次最多复核 10 分钟。')
        : '',
  )
  let editor = new CloudEditor()
  let error = $state(''),
    ticket = $state(''),
    editing = $state(false),
    saving = $state(false)
  let previous = $derived(
    s.study?.target?.id === current.id &&
      s.study.target.segment === segment &&
      s.study.preview &&
      s.study !== study
      ? s.study
      : undefined,
  )
  function restore() {
    if (!previous?.target || ticket) return
    begin = formatTime(previous.target.from_ms)
    finish = formatTime(previous.target.to_ms)
    study = previous
  }
  onMount(() => {
    void editor.load()
  })
  onDestroy(() => {
    cancelCloud(ticket)
    cancelCloud(editor.ticket)
  })
  async function save() {
    if (saving || editor.ticket) return
    saving = true
    error = ''
    try {
      if (!editor.dirty && !editor.active) throw Error(tr('请填写模型名称和接口地址。'))
      await editor.save()
      await editor.load()
      editing = false
    } catch (e) {
      error = problem(e).message
    } finally {
      saving = false
    }
  }
</script>

<div class="dialog-body">
  {#if editing}
    <div class="panel-scroll">
      <CloudForm {editor} />
      {#if error}<div class="risk" role="alert">{tr(error)}</div>{/if}
    </div>
    <footer>
      <button
        class="secondary"
        disabled={!!editor.ticket || saving}
        onclick={() => {
          editor.choose(editor.active?.slot ?? editor.active?.protocol ?? 'openai')
          editing = false
        }}>{tr("返回复核")}</button
      >
      <button class="primary" disabled={!!editor.ticket || saving || editor.invalid} onclick={save}
        >{saving ? tr('保存中') : tr('保存模型')}</button
      >
    </footer>
  {:else}
    {#key study}
      <Research
        restore={previous && !ticket ? restore : undefined}
        {study}
        {liveEnd}
        {segment}
        {editor}
        {jump}
        {close}
        {entry}
        bind:ticket
        bind:begin
        bind:finish
        {validation}
        configure={() => {
          editing = true
          error = ''
        }}
      />
    {/key}
  {/if}
</div>

<style>
  .dialog-body {
    display: grid;
    grid-template-rows: minmax(0, 1fr) auto;
    grid-template-columns: minmax(0, 1fr);
    height: 100%;
    overflow: hidden;
    min-height: 0;
    font-size: 14px;
  }
  .dialog-body > :global(.panel-scroll) {
    padding: 17px 18px;
    min-height: 0;
    overflow: auto;
    overscroll-behavior: contain;
  }
  .dialog-body > :global(footer) {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    flex-wrap: wrap;
    gap: 9px;
    border-top: 1px solid var(--line);
    background: white;
    padding: 13px 18px;
  }
  .dialog-body :global(footer button) {
    font-size: 13px;
    min-height: 34px;
    padding: 7px 12px;
  }
  .dialog-body :global(details summary) {
    cursor: pointer;
    font-size: 13px;
  }
  .dialog-body :global(.risk) {
    font-size: 13px;
    line-height: 1.6;
  }
</style>
