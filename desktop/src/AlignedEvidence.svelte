<script lang="ts">
  import { tr } from './i18n.svelte'
  import { AudioLines, ScanFace, Hand } from '@lucide/svelte'
  import { formatTime, zh } from './api'
  import { attribution, overlapText, type Alignment } from './contrast'
  import { speakerLabel } from './presentation'
  import { studio as s } from './studio.svelte'
  import PersonalChange from './PersonalChange.svelte'

  let { info, segment, close }: { info: Alignment; segment: number; close: () => void } = $props()
  const span = (a: number, b: number) => formatTime(a) + ' – ' + formatTime(b)
  const speaker = (id: string | null) => (id ? speakerLabel(id, s.item?.speaker_names) : tr('发言人待定'))
  const identity = $derived(
    [info.face_id?.toUpperCase(), info.speakers.map(speaker).join(tr('、')), attribution(info)]
      .filter(Boolean)
      .join(' '),
  )
  const rows = $derived.by(() => {
    const { visual, sound, actions } = info
    const change = visual.change
    return [
      ...(change
        ? [
            {
              start: change.at_ms,
              end: 0,
              kind: 'face',
              title: zh(change.from) + ' → ' + zh(change.to),
              note: tr('首段与尾段'),
              tip: tr('定位到末三分之一的起点'),
            },
          ]
        : []),
      ...visual.smiles.map(([start, end]) => ({
        start,
        end,
        kind: 'face',
        title: tr('笑容'),
        note: '',
        tip: span(start, end),
      })),
      ...sound.negative.map(([start, end]) => ({
        start,
        end,
        kind: 'sound',
        title: tr('生气或悲伤语气'),
        note: '',
        tip: span(start, end),
      })),
      ...actions.map((event) => ({
        start: event.start_ms,
        end: event.end_ms,
        kind: 'body',
        title: zh(event.kind),
        note: overlapText(event),
        tip: [
          zh(event.source) + ' ' + span(...event.source_range) + tr(' 修订 ') + event.rev,
          ...event.links.map((l) => speaker(l.speaker_id) + tr(' 已确认 ') + span(l.start_ms, l.end_ms)),
        ].join('\n'),
      })),
    ].sort((a, b) => a.start - b.start)
  })
  function locate(ms: number, sound: boolean) {
    close()
    s.locateSignal(segment, ms, sound ? null : info.face_id)
  }
</script>

<div class="evidence">
  <p
    class="who"
    title={info.links.map((l) => speaker(l.speaker_id) + ' ' + span(l.start_ms, l.end_ms)).join('\n')}
  >
    {identity}
  </p>
  {#if info.sound.unsupported}<small>{tr("非中文转写，仅显示分路读数。")}</small>{/if}
  {#if info.personal?.changes.length}<PersonalChange data={info.personal} />{/if}
  {#if info.relation === 'partial'}
    {#each info.links as link}
      <button class="text-button" onclick={() => locate(link.start_ms, false)}
        >{tr("已确认")} {span(link.start_ms, link.end_ms)}</button
      >
    {/each}
  {/if}
  {#snippet entry(row: (typeof rows)[number])}
    <button class="entry" title={row.tip} onclick={() => locate(row.start, row.kind === 'sound')}>
      {#if row.kind === 'body'}<Hand size={15} color="var(--visual)" />
      {:else if row.kind === 'face'}<ScanFace size={15} color="var(--visual)" />
      {:else}<AudioLines size={15} color="var(--audio)" />{/if}
      <span>{tr(row.title)}</span>
      <small>{row.end ? span(row.start, row.end) : formatTime(row.start)}</small>
      {#if row.note}<small class="note">{row.note}</small>{/if}
    </button>
  {/snippet}
  {#each rows.slice(0, 4) as row}{@render entry(row)}{/each}
  {#if rows.length > 4}
    <details>
      <summary>{tr("另外")} {rows.length - 4} {tr("条线索")}</summary>
      {#each rows.slice(4) as row}{@render entry(row)}{/each}
    </details>
  {/if}
</div>

<style>
  .who {
    font-size: 13px;
    color: var(--steel);
    margin: 0 0 3px;
    overflow-wrap: anywhere;
  }
  .entry {
    display: grid;
    grid-template-columns: 16px 1fr auto;
    width: 100%;
    align-items: center;
    text-align: left;
    padding: 6px 5px;
    column-gap: 7px;
    white-space: normal;
    font-size: 13px;
    border-radius: 7px;
  }
  .entry:hover {
    background: var(--soft);
  }
  .entry small {
    font-variant-numeric: tabular-nums;
    font-size: 12px;
  }
  .note {
    grid-column: 2/-1;
  }
  summary {
    cursor: pointer;
    font-size: 13px;
    color: var(--steel);
  }
</style>
