<script lang="ts">
  import { tr } from './i18n.svelte'
  import { ArrowUpRight } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, parseTime, percent, problem, rpc, zh } from './api'
  import type { Behavior } from './cloud.svelte'
  import { counts, movements, value } from './study.svelte'
  import { unitHints } from './units'
  let { close }: { close: () => void } = $props()
  const item = s.item!
  const segment = s.selectionSegment
  const limits = item.segment_id ? s.allView.segments?.[segment] : undefined
  const low = Math.max(item.request.range.from_ms, limits?.[0] ?? 0)
  const high = Math.min(item.request.range.to_ms ?? s.duration, limits?.[1] ?? item.progress_ms)
  const start = Math.max(low, Math.min(s.position - 2500, high - 5000))
  const saved =
    s.behavior?.segment === segment &&
    (!s.selection || (s.selection[0] === s.behavior.from_ms && s.selection[1] === s.behavior.to_ms))
      ? s.behavior
      : undefined
  let report = $state.raw<Behavior | undefined>(s.fromTimeline ? undefined : saved)
  let from = $state(formatTime(s.selection?.[0] ?? saved?.from_ms ?? start))
  let to = $state(formatTime(s.selection?.[1] ?? saved?.to_ms ?? Math.min(start + 5000, high)))
  let face = $state(saved?.face ?? s.faceId ?? '')
  let linked = $state(saved?.linked ?? false)
  let faces = $state<string[]>(saved?.faces ?? [])
  let options = $derived([...new Set([...faces, ...s.faceTracks.map((f) => f.id), ...(face ? [face] : [])])])
  let error = $state('')
  let busy = $state(false)
  let valid = $derived(
    parseTime(from) >= low &&
      parseTime(to) > parseTime(from) &&
      parseTime(to) <= high &&
      parseTime(to) - parseTime(from) <= 600000,
  )
  async function run() {
    busy = true
    error = ''
    try {
      const data = await rpc<Behavior>('cloud', {
        action: 'behavior',
        id: item.id,
        segment,
        from_ms: parseTime(from),
        to_ms: parseTime(to),
        face,
        linked,
      })
      if (s.item?.id !== item.id) return
      report = s.behavior = data
      face = data.face
      faces = data.faces
      linked = data.linked
    } catch (e) {
      const fault = problem(e)
      error = fault.message
      if (fault.code === 'FACE') faces = (fault.details?.[0] as { faces: string[] }).faces
    } finally {
      busy = false
    }
  }
  function jump(ms: number) {
    if (segment !== s.segment) {
      s.segment = segment
      s.focusId = ''
      s.pointRows = []
      s.chart(true)
    }
    s.seek(ms, 0, true)
    close()
  }
</script>

<section class="stack">
  {#if report}
    <div class="row">
      <strong>{tr("人脸")} {report.face.toUpperCase()} {tr("行为对照")}</strong><span class="spacer"></span>
      <button class="jump" onclick={() => jump(report!.from_ms)}
        >{formatTime(report.from_ms)} – {formatTime(report.to_ms)}<ArrowUpRight size={14} /></button
      >
    </div>
    <table>
      <thead><tr><th>{tr("时段")}</th><th>{tr("音高")}</th><th>{tr("能量")}</th><th>{tr("表情采样")}</th><th>{tr("动作")}</th></tr></thead>
      <tbody>
        {#each report.windows as w, i}
          <tr class:focus={i === 1}
            ><td
              ><button class="jump" disabled={w.to_ms <= w.from_ms} onclick={() => jump(w.from_ms)}
                >{[tr('前 5 秒内'), tr('选区'), tr('后 5 秒内')][i]}</button
              ></td
            >
            <td>{value(w.pitch_hz, 'Hz')}</td><td>{value(w.dbfs, 'dBFS')}</td><td>{counts(w.expressions)}</td
            ><td>{movements(w)}</td></tr
          >
        {/each}
      </tbody>
    </table>
    <small
      >{tr("声音为区间中位数，")}{report.linked ? tr('选区声画已经人工确认') : tr('声画归属未确认')}{tr("，语气标签")} {counts(
        report.voice,
      )}</small
    >
    {#if report.notes.length}<details class="notes">
        <summary>{tr("观察说明")}</summary>
        {#each report.notes as note}<p>{tr(note)}</p>{/each}
      </details>{/if}
    {#if report.peaks.length || report.pitch_peak || report.pose?.length}
      <strong>{tr("选区峰值")}</strong>
      {#each report.peaks as p}
        <button class="stamp" title={tr(unitHints[p.unit])} onclick={() => jump(p.at_ms)}
          ><span>{formatTime(p.at_ms)} ↗</span>{p.unit}{tr("，中位")} {percent(p.median)}{tr("，峰值")} {percent(
            p.peak,
          )}</button
        >
      {/each}
      {#if report.pitch_peak}<button class="stamp" onclick={() => jump(report!.pitch_peak!.at_ms)}
          ><span>{formatTime(report.pitch_peak.at_ms)} ↗</span>{tr("音高")} {report.pitch_peak.hz} Hz</button
        >{/if}
      {#each report.pose ?? [] as p}
        <button class="stamp" onclick={() => jump(p.at_ms)}
          ><span>{formatTime(p.at_ms)} ↗</span>{tr(p.name)}{tr("，偏离选区中位角")} {p.degrees}°</button
        >
      {/each}
    {/if}
    {#if report.total}
      <details>
        <summary>{tr("查看动作（")}{report.total} {tr("次）")}{report.total > 80 ? tr('（前 80 次）') : ''}</summary>
        {#each report.marks as m}<button class="stamp" onclick={() => jump(m.at_ms)}
            ><span>{formatTime(m.at_ms)} ↗</span>{zh(m.kind)} {m.duration_ms} ms</button
          >{/each}
      </details>
    {/if}
  {:else}
    <div class="row">
      <strong>{tr("观察范围")}</strong><span class="spacer"></span><input
        aria-label={tr("观察起点")}
        bind:value={from}
        oninput={() => (linked = false)}
      />{tr("至")}<input aria-label={tr("观察终点")} bind:value={to} oninput={() => (linked = false)} />
    </div>
    <label class="row"
      >{tr("观察对象")}<span class="spacer"></span><select
        aria-label={tr("行为分析人脸")}
        bind:value={face}
        onchange={() => (linked = false)}
      >
        <option value="">{tr("自动选择单一人脸")}</option>{#each options as id}<option value={id}
            >{tr("人脸")} {id.toUpperCase()}</option
          >{/each}
      </select></label
    >
    {#if item.request.channels.includes('audio')}
      <label class="check"><input type="checkbox" bind:checked={linked} />{tr("已确认选区内的声音来自该人")}</label>
    {/if}
    {#if !valid || error}<p class="risk">
        {!valid ? tr('请在已解析范围内选取 10 分钟以内的片段。') : error}
      </p>{/if}
  {/if}
</section>
<footer>
  {#if report}
    <button
      class="secondary"
      onclick={() => {
        report = undefined
        linked = false
      }}>{tr("更换范围")}</button
    >
    <button class="primary" onclick={close}>{tr("完成")}</button>
  {:else}
    <button class="secondary" onclick={close}>{tr("取消")}</button>
    <button class="primary" disabled={!valid || busy} onclick={run}
      >{busy ? tr('正在读取') : tr('分析行为线索')}</button
    >
  {/if}
</footer>

<style>
  section {
    font-size: 14px;
    line-height: 1.6;
  }
  input:not([type='checkbox']) {
    width: 126px;
    text-align: center;
    font-variant-numeric: tabular-nums;
  }
  select {
    width: auto;
    max-width: 65%;
  }
  table {
    border-collapse: collapse;
    width: 100%;
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }
  th,
  td {
    text-align: left;
    padding: 9px 7px;
    border-bottom: 1px solid var(--line);
  }
  th,
  small {
    color: var(--steel);
    font-size: 12px;
  }
  .focus {
    background: var(--accent-soft);
  }
  .jump,
  .stamp span {
    color: var(--control, var(--visual));
    font-size: 13px;
    gap: 4px;
  }
  .notes {
    background: var(--surface);
    border-radius: 14px;
    padding: 12px 16px;
  }
  .notes p + p {
    margin-top: 6px;
  }
  .stamp {
    display: flex;
    width: 100%;
    justify-content: flex-start;
    padding: 6px 8px;
    gap: 16px;
    font-size: 13px;
    border-radius: 9px;
  }
  .stamp:hover {
    background: var(--accent-soft);
  }
  summary {
    cursor: pointer;
    font-weight: 600;
  }
</style>
