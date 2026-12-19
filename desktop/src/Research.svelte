<script lang="ts">
  import { tr, observation } from './i18n.svelte'
  import FocusTitle from './FocusTitle.svelte'
  import { onMount, onDestroy, tick, untrack } from 'svelte'
  import { ArrowUpRight, LoaderCircle, Plus, Settings2, Trash2, Copy, Check } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import Captions from './CaptionRepair.svelte'
  import { quoteBounds } from './moments'
  import type { Inspection } from './reaction'
  import { formatTime, parseTime, problem, zh } from './api'
  import { type CloudEditor, cancelCloud, isLocal } from './cloud.svelte'
  import {
    type Study,
    lineTitle,
    speaker,
    relations,
    fields,
    times,
    counts,
    value,
    movements,
    findingTitle,
    scoreRows,
    priorities,
    scanKeys,
    scanLabels,
    decisions,
  } from './study.svelte'
  let {
    study,
    entry: source,
    segment,
    editor,
    jump,
    restore,
    close,
    configure,
    ticket = $bindable(),
    begin = $bindable(),
    finish = $bindable(),
    validation,
    liveEnd,
  }: {
    study: Study
    entry: Inspection
    segment: number
    editor: CloudEditor
    jump: (ms: number) => void
    restore?: () => void
    close: () => void
    configure: () => void
    ticket: string
    begin: string
    finish: string
    validation: string
    liveEnd?: number
  } = $props()
  const entry = untrack(() => source)
  const id = s.item!.id
  const fromTimeline = entry.origin === 'selection' || entry.origin === 'response'
  const selectedFace = entry.face || 'auto'
  let alive = true
  onDestroy(() => {
    alive = false
  })
  let busy = $state(false)
  let adjust = $state(entry.origin !== 'line')
  let extended = $state(false)
  let error = $state('')
  let copied = $state(false)
  let missing = $state(false)
  let changed = $derived(
    !study.target || study.target.from_ms !== parseTime(begin) || study.target.to_ms !== parseTime(finish),
  )
  let compact = $derived(!adjust && !!study.answer && !study.stale && !changed)
  let p = $derived(study.preview)
  let finding = $derived(study.result?.finding)
  let scores = $derived(scoreRows(finding?.scores))
  let selected = $derived(study.choice)
  let faces = $derived([
    ...new Set([
      ...s.faceTracks.map((f) => f.id),
      ...study.faces,
      ...(selected.face && selected.face !== 'auto' ? [selected.face] : []),
    ]),
  ])
  let active = $derived(editor.active)
  let manual = $derived(selected.answer === 'manual')
  let ready = $derived(
    !!selected.answer &&
      (!manual || !!selected.corrected.trim()) &&
      !study.stale &&
      !changed &&
      !validation &&
      !busy,
  )
  let canReview = $derived(
    !!s.review &&
      s.review.segment === segment &&
      parseTime(begin) <= s.review.from_ms &&
      parseTime(finish) >= s.review.to_ms &&
      !!study.answer &&
      study.answer.from_ms < s.review.to_ms &&
      study.answer.to_ms > s.review.from_ms,
  )
  let container = $state<HTMLElement>()
  function top() {
    if (container) container.scrollTop = 0
  }
  async function showError(e: unknown) {
    error = problem(e).message
    await tick()
    container?.querySelector('[role="alert"]')?.scrollIntoView({ block: 'nearest' })
  }
  let whole = $derived(quoteBounds(s.allView.turns ?? [], segment, parseTime(begin), parseTime(finish)))
  async function load() {
    if (busy || validation || ticket) return
    busy = true
    error = ''
    missing = false
    try {
      const left = parseTime(begin),
        right = parseTime(finish)
      const [from_ms, to_ms] = fromTimeline ? [left, right] : whole
      const at =
        entry.episode && entry.from_ms === from_ms && entry.to_ms === to_ms
          ? entry.episode.answer_ms
          : s.position
      await study.load({ id, segment, from_ms, to_ms, grouped: true }, at, selectedFace)
      if (!alive) return
      extended = left !== from_ms || right !== to_ms
      begin = formatTime(from_ms)
      finish = formatTime(to_ms)
      if (s.item?.id === id && !s.study?.preview) s.study = study
      copied = false
      top()
    } catch (e) {
      missing = problem(e).code === 'EMPTY'
      if (!missing) error = problem(e).message
    } finally {
      busy = false
    }
  }
  let pinned = untrack(() => !!study.target || !!study.preview)
  function pin() {
    pinned = true
  }
  onMount(() => {
    if (liveEnd == null || pinned) {
      if (!study.target || changed) void load()
      return
    }
    const initial = parseTime(begin)
    let updating = false
    let lastEnd = -1
    let lastTurns: typeof s.allView.turns
    const follows = () =>
      alive && !pinned && !busy && !ticket && !manual && !study.preview && s.item?.id === id
    async function sync() {
      if (!follows() || updating || liveEnd == null || liveEnd <= initial) return
      const to_ms = liveEnd
      const from_ms = Math.max(initial, to_ms - 600000)
      const turns = s.allView.turns
      if (to_ms === lastEnd && turns === lastTurns) return
      updating = true
      // Commit the range and its transcript together. Edits during this RPC win.
      const draft = study.draft()
      try {
        await draft.load({ id, segment, from_ms, to_ms, grouped: true }, to_ms, selectedFace)
        if (!follows() || liveEnd == null || liveEnd < to_ms) return
        study.lines = draft.lines
        study.target = draft.target
        study.choice = draft.choice
        missing = false
        error = ''
        if (!s.study?.preview) s.study = study
      } catch (e) {
        if (!follows() || liveEnd == null || liveEnd < to_ms) return
        missing = problem(e).code === 'EMPTY'
        if (!missing) {
          error = problem(e).message
          return
        }
        study.lines = []
        study.target = undefined
        error = ''
      } finally {
        updating = false
      }
      lastEnd = to_ms
      lastTurns = turns
      begin = formatTime(from_ms)
      finish = formatTime(to_ms)
    }
    void sync()
    const timer = setInterval(sync, 1200)
    return () => clearInterval(timer)
  })
  function typeQuote() {
    if (validation || busy || ticket) return
    study.manual({ id, segment, from_ms: parseTime(begin), to_ms: parseTime(finish) }, selectedFace)
    missing = false
    error = ''
    extended = false
    adjust = true
    if (!s.study?.preview) s.study = study
  }
  async function preview(direct = false) {
    if (!ready || ticket) return
    pin()
    const profile = active
    if (direct && !profile) return configure()
    busy = true
    error = ''
    try {
      await study.prepare()
      if (!alive || s.item?.id !== id) return
      s.study = study
      top()
    } catch (e) {
      await showError(e)
      return
    } finally {
      busy = false
    }
    if (direct && active === profile) await send()
  }
  async function send() {
    if (!alive || s.item?.id !== id || !active || ticket || !p || !ready) return
    ticket = crypto.randomUUID()
    error = ''
    copied = false
    try {
      await study.run(active, ticket)
      top()
    } catch (e) {
      if (problem(e).code !== 'CANCELLED') await showError(e)
    } finally {
      ticket = ''
    }
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(study.text())
      copied = true
      error = ''
    } catch {
      error = tr('无法写入剪贴板，请检查系统权限。')
    }
  }
</script>

<section
  bind:this={container}
  class="stack study panel-scroll"
  aria-label={tr("陈述与证据复核")}
  onfocusin={pin}
  oninput={pin}
>
  {#if restore}<button class="text-button last" onclick={restore}>{tr("查看上次复核")}</button>{/if}
  {#if study.stale && !changed}
    <div class="risk">{tr("原话已校订。")}{p ? tr('下方保留上次的复核结果。') : tr('请重新读取台词。')}</div>
  {/if}
  {#if !p || changed}
    {#if !compact}
      <div class="row range">
        <strong
          >{extended && !changed ? tr('已补齐整句') : fromTimeline ? tr('当前选段') : tr('分析范围')}{s.item?.segment_id
            ? tr(' 片段 ') + (segment + 1)
            : ''}</strong
        >
        <span class="spacer"></span>
        <input aria-label={tr("复核起点")} disabled={busy} bind:value={begin} />{tr("至")}
        <input aria-label={tr("复核终点")} disabled={busy} bind:value={finish} />
        <button class="secondary compact" disabled={busy || !!validation} onclick={load}
          >{busy ? tr('读取中') : tr('读取台词')}</button
        >
      </div>
      {#if !manual || changed}
        <div class="row">
          {#if missing}<small>{tr("选段内没有完整台词")}</small>{/if}
          <span class="spacer"></span>
          <button class="text-button" disabled={!!validation || busy} onclick={typeQuote}>{tr("手动录入原话")}</button
          >
        </div>
      {/if}
    {/if}
    {#if !changed && !study.stale && study.answer}
      <fieldset disabled={busy} class="stack">
        {#if manual}
          <label
            >{tr("手动录入原话")}
            <textarea
              aria-label={tr("手动录入原话")}
              rows="4"
              maxlength="1800"
              bind:value={selected.corrected}
              placeholder={tr("输入这个时段的陈述，可在下方添加对照材料。")}
            ></textarea>
          </label>
          {#if selected.probes && faces.length}
            <label class="pick"
              >{tr("观察人脸")}<select aria-label={tr("观察人脸")} bind:value={selected.face}>
                <option value="auto">{tr("仅一张脸时选取")}</option>
                {#each faces as f}<option value={f}>{tr("人脸")} {f.toUpperCase()}</option>{/each}
                <option value="">{tr("不使用人脸")}</option>
              </select></label
            >
          {/if}
        {:else if compact}
          <div class="quote selected-line">
            {#if study.prior}
              <button class="jump" onclick={() => jump(study.prior!.from_ms)}
                >{formatTime(study.prior.from_ms)}  {speaker(study.prior.speaker)}
                <ArrowUpRight size={14} /></button
              >
              <p>{study.prior.text}</p>
            {/if}
            <button class="jump" onclick={() => jump(study.answer!.from_ms)}
              >{formatTime(study.answer.from_ms)}  {speaker(study.answer.speaker)}
              <ArrowUpRight size={14} /></button
            >
            <p class="selected-answer">{study.answer.text}</p>
          </div>
          <div class="row">
            <button class="text-button" onclick={() => (adjust = true)}>{tr("调整选句和声画")}</button>
            <span class="spacer"></span>
            {#if selected.linked}<small>{tr("已确认")} {selected.face.toUpperCase()}</small>{/if}
          </div>
        {:else}
          <label class="pick"
            ><strong>{tr("复核陈述")}</strong>
            <select
              aria-label={tr("复核陈述")}
              value={selected.answer}
              onchange={(e) => {
                study.select(e.currentTarget.value, selectedFace)
                error = ''
              }}
            >
              {#each study.lines as l}<option value={l.ref}>{lineTitle(l)}</option>{/each}
            </select>
          </label>
          <div class="quote">
            <button class="jump" onclick={() => jump(study.answer.from_ms)}>
              {formatTime(study.answer.from_ms)} – {formatTime(study.answer.to_ms)}  {speaker(
                study.answer.speaker,
              )}
              <ArrowUpRight size={14} />
            </button>
            <p>{study.answer.text}</p>
          </div>
          {#if study.index > 0}
            <label class="pick"
              >{tr("引用前文")}
              <select aria-label={tr("引用前文")} bind:value={selected.prior}>
                <option value="">{tr("不指定")}</option>
                {#each study.lines.slice(0, study.index).reverse() as l}<option value={l.ref}
                    >{lineTitle(l)}</option
                  >{/each}
              </select>
            </label>
          {/if}
        {/if}
        <label class="pick question"
          >{tr("复核问题")}
          <textarea
            aria-label={tr("复核问题")}
            rows="2"
            maxlength="1200"
            bind:value={selected.question}
            placeholder={tr("输入想问的问题或补充背景（选填）")}
          ></textarea>
        </label>
        {#if !manual && !compact}
          <details open={!!selected.corrected || selected.linked}>
            <summary>{tr("发言人、画面与校订")}</summary>
            <div class="stack options">
              <div class="choices">
                <label
                  >{tr("发言人")}
                  <select
                    aria-label={tr("复核发言人")}
                    bind:value={selected.speaker}
                    onchange={() => (selected.linked = false)}
                  >
                    <option value="">{tr("原标注")}  {speaker(study.answer.speaker)}</option>
                    {#each study.speakers as k}<option value={k}>{speaker(k)}</option>{/each}
                    <option value="unknown">{tr("未确定")}</option>
                  </select>
                </label>
                {#if selected.probes}<label
                    >{tr("观察人脸")}
                    <select
                      aria-label={tr("观察人脸")}
                      bind:value={selected.face}
                      onchange={() => (selected.linked = false)}
                    >
                      <option value="auto">{tr("仅一张脸时选取")}</option>
                      {#each faces as f}<option value={f}>{tr("人脸")} {f.toUpperCase()}</option>{/each}
                      <option value="">{tr("不使用人脸")}</option>
                    </select>
                  </label>{/if}
              </div>
              {#if selected.probes && selected.face && selected.face !== 'auto' && (selected.speaker || study.answer.speaker) && selected.speaker !== 'unknown'}
                <label class="check"
                  ><input type="checkbox" bind:checked={selected.linked} />{tr("我已确认")} {selected.face.toUpperCase()}
                  {tr("是这句话的发言人")}</label
                >
              {/if}
              <details open={!!selected.corrected}>
                <summary>{tr("校订陈述原文")}</summary>
                <textarea
                  aria-label={tr("人工校订")}
                  rows="2"
                  maxlength="1800"
                  bind:value={selected.corrected}
                  placeholder={tr("保留原始转写，校订仅用于本次复核")}
                ></textarea>
              </details>
            </div>
          </details>
        {/if}
        {#if !manual}
          <small>{study.lines.length === 1 ? tr("将按时间顺序发送选段内全部 1 条完整台词，重点复核所选陈述。") : tr("将按时间顺序发送选段内全部 {0} 条完整台词，重点复核所选陈述。", study.lines.length)}</small>
        {/if}
        <label class="pick"
          >{tr("发送范围")}
          <select
            aria-label={tr("发送范围")}
            value={selected.probes ? 'probe' : 'text'}
            onchange={(e) => {
              selected.probes = e.currentTarget.value === 'probe'
              if (!selected.probes) {
                selected.include_review = false
                selected.response_id = ''
                selected.linked = false
              }
            }}
          >
            <option value="probe">{tr("附带观测，由模型自行取舍")}</option>
            <option value="text">{tr("仅原话与材料")}</option>
          </select>
        </label>
        {#if selected.probes && (canReview || selected.include_review)}
          <label class="check"
            ><input type="checkbox" bind:checked={selected.include_review} />{tr("附上选区内已生成的情绪概览")}</label
          >
        {/if}
        {#if selected.probes && (selected.response_id || (entry.episode && parseTime(begin) === entry.from_ms && parseTime(finish) === entry.to_ms))}
          <label class="check">
            <input
              type="checkbox"
              checked={!!selected.response_id}
              onchange={(e) => {
                selected.response_id = e.currentTarget.checked ? (entry.episode?.id ?? '') : ''
                study.edit()
              }}
            />{tr("附上本轮反应与此前 5 分钟的个人统计")}
          </label>
        {/if}
        <div class="row evidence">
          <strong>{tr("独立记录")}</strong><span class="spacer"></span>
          <button
            class="secondary compact"
            disabled={selected.sources.length >= 6}
            onclick={() => selected.sources.push({ source: '', date: '', relation: 'unclear', text: '' })}
            ><Plus size={15} />{tr("添加记录")}</button
          >
        </div>
        {#each selected.sources as record, i}
          <div class="record">
            <div class="row">
              <strong>E{i + 1}</strong>
              <input aria-label={tr("记录来源")} maxlength="120" placeholder={tr("来源")} bind:value={record.source} />
              <input
                aria-label={tr("记录时间")}
                maxlength="60"
                placeholder={tr("时间（选填）")}
                bind:value={record.date}
              />
              <select aria-label={tr("记录关系")} bind:value={record.relation}>
                {#each Object.entries(relations) as [k, v]}<option value={k}>{tr(v)}</option>{/each}
              </select>
              <button class="icon small" aria-label={tr("移除记录")} onclick={() => selected.sources.splice(i, 1)}
                ><Trash2 size={15} /></button
              >
            </div>
            <textarea
              aria-label={tr("记录内容")}
              rows="2"
              maxlength="1200"
              placeholder={tr("记录原文、适用范围或出处")}
              bind:value={record.text}
            ></textarea>
          </div>
        {/each}
      </fieldset>
    {/if}
    {#if missing && !validation && (whole[0] < parseTime(begin) || whole[1] > parseTime(finish))}
      <button
        class="text-button"
        onclick={async () => {
          const [from, to] = whole
          begin = formatTime(from)
          finish = formatTime(to)
          await load()
          extended = true
        }}>{tr("选区只包含部分台词，补齐整句")}</button
      >
    {:else if missing && s.item?.request.channels.includes('audio')}<Captions {segment} reload={load} />{/if}
    {#if study.answer && !s.item?.request.retention.transcript}<p class="small-text">
        {tr("本次复核随会话关闭清除。")}
      </p>{/if}
  {:else}
    {#if p.data.question}
      <div class="question-preview">
        <small>{tr("复核问题")}</small>
        <p>{p.data.question}</p>
      </div>
    {/if}
    {#if finding}
      <article class="claim">
        <div class="row">
          <h3>
            {#key finding}<FocusTitle text={findingTitle(finding)} />{/key}
          </h3>
          <small>{study.result?.model}</small>
        </div>
        <p>{finding.reason}</p>
        {#if scores.length}
          <dl class="scores" aria-label={tr("模型研判，满分 100")}>
            {#each scores as item}
              <div title={item.key === 'deception' ? tr('模型综合研判分值，不代表说谎概率') : tr('模型研判分值')}>
                <dt>{tr(item.label)}</dt>
                <dd>{item.score}<span> / 100</span></dd>
              </div>
            {/each}
          </dl>
        {/if}
        {#if finding.reading}<p>{finding.reading}</p>{/if}
        {#if finding.priority || finding.scan || study.result?.signals}
          <details class="signals">
            <summary
              >{finding.priority
                ? tr('核查优先级') + tr(priorities[finding.priority]) + tr('，查看依据')
                : tr('查看分析依据')}</summary
            >
            {#each scanKeys as key}
              {#if finding.scan?.[key]}<p><b>{tr(scanLabels[key])}</b>　{finding.scan[key]}</p>{/if}
            {/each}
            {#if study.result?.signals}
              <small>{tr(decisions[study.result.signals.decision])}　{study.result.signals.reason}</small>
            {/if}
          </details>
        {/if}
        {#each finding.evidence as citation}
          {@const record = p.data.records[citation.ref]}
          <div class="citation">
            {#if record && 'from_ms' in record}
              <button class="jump" onclick={() => jump(record.from_ms)}>{formatTime(record.from_ms)} ↗</button
              >
            {:else if record}<small>{record.source}</small>{/if}
            <span>“{citation.quote}”</span>
          </div>
        {/each}
        {#each study.result?.checks ?? [] as check}
          {#if check.alternative}<p>{check.alternative}</p>{/if}
          {#if check.question}<strong>{check.question}</strong>{/if}
        {/each}
      </article>
    {/if}
    {#if selected.sources.length}<div class="summary">
        <div>
          <small>{tr("记录关系  人工标注")}</small>
          <h3>{tr(p.verdict)}</h3>
        </div>
      </div>{/if}
    {#snippet originals()}
      {#each study.records as [ref, r]}
        <article>
          {#if 'source' in r}
            <strong>{ref}  {tr(relations[r.relation])}</strong>　{r.source}
            {r.date}
            <p>{r.text}</p>
          {:else}
            <button class="jump" disabled={!!ticket} onclick={() => jump(r.from_ms)}>
              {ref} {r.manual
                ? tr('手动录入')
                : ref === 'A'
                  ? tr('陈述')
                  : ref === 'P'
                    ? tr('前文')
                    : tr('上下文')}　{formatTime(r.from_ms)} – {formatTime(r.to_ms)} {speaker(r.speaker)}
              <ArrowUpRight size={14} />
            </button>
            <p>{r.text}</p>
            {#if 'original_speaker' in r}<small>{tr("手动调整前")}  {speaker(r.original_speaker)}</small>{/if}
            {#if r.corrected}<p>{tr("人工校订")}　{r.corrected}</p>{/if}
          {/if}
        </article>
      {/each}
    {/snippet}
    {#if finding || study.records.length > 6}
      {#if !finding && 'from_ms' in p.data.records.A}
        {@const focus = p.data.records.A}
        <article>
          <button class="jump" onclick={() => jump(focus.from_ms)} disabled={!!ticket}>
            {tr("复核陈述")}　{formatTime(focus.from_ms)} {speaker(focus.speaker)}
          </button>
          <p>{focus.corrected || focus.text}</p>
        </article>
      {/if}
      <details>
        <summary
          >{tr("查看完整原文（")}{study.records.filter(([, r]) => 'from_ms' in r).length} {tr("条台词")}{selected.sources
            .length
            ? tr('，') + selected.sources.length + tr(' 条记录')
            : ''}{tr("）")}</summary
        >
        <div class="stack options">{@render originals()}</div>
      </details>
    {:else}
      {@render originals()}
    {/if}
    {#if p.data.voice_gap_ms != null}<small>{tr("语音间隔")} {(p.data.voice_gap_ms / 1000).toFixed(2)} {tr("秒")}</small>
    {:else if p.data.voice_overlap_ms != null}<small
        >{tr("语音重叠")} {(p.data.voice_overlap_ms / 1000).toFixed(2)} {tr("秒")}</small
      >
    {:else if p.data.interval_ms != null}<small>{tr("字幕边界间隔")} {p.data.interval_ms} ms</small>{/if}
    {#if p.data.windows}
      <div class="row">
        <strong>{tr("前后对照")}</strong>
        {#if p.data.face}<small
            >{tr("人脸")} {p.data.face.toUpperCase()}  {p.data.linked
              ? tr('陈述时段已确认')
              : tr('声画归属未确认')}</small
          >{/if}
      </div>
      <table>
        <thead
          ><tr
            ><th>{tr("时段")}</th><th>{tr("音高中位数")}</th><th>{tr("能量中位数")}</th>
            {#if p.data.face}<th>{tr("常见表情")}</th><th>{tr("可见动作")}</th>{/if}
          </tr></thead
        >
        <tbody>
          {#each Object.entries(times) as [k, label]}
            {@const w = p.data.windows[k as keyof typeof times]}
            <tr class:during={k === 'during'}>
              <td
                ><button
                  class="jump"
                  disabled={!!ticket || w.from_ms === w.to_ms}
                  onclick={() => jump(w.from_ms)}>{tr(label)} <ArrowUpRight size={12} /></button
                >
                <small>{((w.to_ms - w.from_ms) / 1000).toFixed(2)} {tr("秒")}</small></td
              >
              <td>{value(w.pitch_hz, 'Hz')}</td><td>{value(w.dbfs, 'dBFS')}</td>
              {#if p.data.face}<td>{counts(w.expressions)}</td><td>{movements(w)}</td>{/if}
            </tr>
          {/each}
        </tbody>
      </table>
      <small>{tr("上表使用全音轨。复核按可用数据附带发言人声学统计、短时动作、笑容与眼动摘要。")}</small>
      {#if p.data.response}<details open>
          <summary>{tr("本轮反应与此前 5 分钟的个人统计")}</summary>
          {#each p.data.response.phases as phase}
            <p>{tr(phase.label)}  {observation(phase.summary)}</p>
          {/each}
        </details>
      {/if}
      {#if p.data.emotion_review}<details>
          <summary>{tr("附带的情绪概览")}</summary>
          <p>{p.data.emotion_review.summary}</p>
        </details>{/if}
    {:else}<small>{tr("仅原话与材料  不附带声画观测或情绪概览")}</small>{/if}
    <details>
      <summary>{tr("查看发送内容")}{p.warnings.length ? '  ' + p.warnings.length + tr(' 条提示') : ''}</summary>
      {#if p.warnings.length}<p>{p.warnings.map(w => tr(w)).join(' ')}</p>{/if}
      <pre>{JSON.stringify(p.data, null, 2)}</pre>
    </details>
    {#if study.result && !finding}
      <div class="row evidence">
        <strong><FocusTitle text={tr("模型建议")} /></strong><small
          >{study.result.model}  {study.result.protocol}</small
        >
      </div>
      {#if study.result.normalized}<small>{tr("已在本地处理回复中未转义的引号。")}</small>{/if}
      {#each study.result.statements as claim}
        <article class="claim">
          <strong>“{claim.quote}”</strong>
          {#each Object.entries(fields) as [key, label]}
            {@const v = claim[key as keyof typeof fields]}
            {#if v && v !== '未说明'}<div class="detail"><small>{tr(label)}</small>{v}</div>{/if}
          {/each}
        </article>
      {/each}
      {#if study.result.checks.length}<strong>{tr("备选解释与核查问题")}</strong>{/if}
      {#each study.result.checks as check}
        <article>
          {#if check.refs.length}<small>{tr("引用")} {check.refs.join('  ')}</small>{/if}
          {#if check.alternative}<p>{check.alternative}</p>{/if}
          {#if check.question}<strong>{check.question}</strong>{/if}
        </article>
      {/each}
    {:else if !study.result}
      <button class="service" disabled={!!ticket} onclick={configure}>
        <Settings2 size={16} />
        {#if active}<span
            >{isLocal(active.base_url) ? tr('本机') : tr('远程')}  {active.model}<small>{active.base_url}</small
            ></span
          >
        {:else}{tr("配置模型辅助分析")}{/if}
      </button>
      {#if active}<small>{tr("确认后仅发送上述内容。原始音视频留在本机。")}</small>{/if}
    {/if}
  {/if}
  {#if error || validation}<div class="risk" role="alert">{tr(validation || error)}</div>{/if}
</section>
<footer>
  {#if ticket}
    <LoaderCircle size={16} class="spin" />{tr("正在复核")}
    <button class="secondary" onclick={() => cancelCloud(ticket)}>{tr("取消请求")}</button>
  {:else if p && !changed}
    {#if study.stale}
      <button class="text-button" onclick={load} disabled={busy || !!validation}>{tr("读取新台词")}</button>
    {:else}<button
        class="text-button"
        onclick={() => {
          study.edit()
          error = ''
          copied = false
          top()
        }}>{tr("返回编辑")}</button
      >
    {/if}
    <span class="spacer"></span>
    <button class="secondary" onclick={copy}
      >{#if copied}<Check size={15} />{tr("已复制")}{:else}<Copy size={15} />{tr("复制报告")}{/if}</button
    >
    {#if active && !study.result && !study.stale}
      <button class="primary" onclick={send}>{tr("发送并复核")}</button>
    {:else}<button class="primary" onclick={close}>{tr("本地观察")}</button>{/if}
  {:else}
    <button class="destination text-button" title={active?.base_url} disabled={busy} onclick={configure}>
      <Settings2 size={14} />
      <span class="ellipsis"
        >{active ? (isLocal(active.base_url) ? tr('本机') : tr('远程')) + '  ' + active.model : tr('配置模型')}</span
      >
    </button>
    <button class="secondary" disabled={!ready} onclick={() => preview(true)}>{tr("直接发送")}</button>
    <button class="primary" disabled={!ready} onclick={() => preview()}>{tr("预览发送内容")}</button>
  {/if}
</footer>

<style>
  .study {
    font-size: 14px;
    line-height: 1.55;
    overflow-wrap: anywhere;
    gap: 13px;
  }
  .study > * {
    flex: none;
  }
  .last {
    align-self: flex-start;
    font-size: 13px;
  }
  .question textarea {
    margin: 0;
    min-width: 0;
    font-size: 13px;
  }
  .question-preview p {
    margin-bottom: 0;
  }
  .destination {
    flex: 1 1 74px;
    min-width: 0;
    justify-content: flex-start;
    overflow: hidden;
  }
  fieldset {
    border: 0;
    min-width: 0;
    padding: 0;
    margin: 0;
  }
  .range {
    flex-wrap: wrap;
    gap: 7px;
  }
  .range strong {
    flex-basis: 100%;
  }
  .range input {
    width: 106px;
    padding-inline: 5px;
    font-size: 13px;
    text-align: center;
    font-variant-numeric: tabular-nums;
  }
  .pick {
    display: grid;
    grid-template-columns: 84px minmax(0, 1fr);
    align-items: center;
    gap: 8px;
  }
  :global(html[lang='en']) .pick {
    grid-template-columns: 120px minmax(0, 1fr);
  }
  .pick select,
  .choices select {
    width: 100%;
    font-size: 13px;
  }
  .choices,
  .summary {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(188px, 1fr));
    gap: 12px;
  }
  .choices label {
    display: grid;
    align-items: center;
    grid-template-columns: auto minmax(0, 1fr);
    gap: 10px;
  }
  .record,
  .quote,
  .summary,
  .claim {
    background: var(--surface);
    border-radius: 13px;
    padding: 13px 16px;
  }
  .quote {
    margin-top: -4px;
  }
  .selected-line {
    margin-top: 0;
  }
  .selected-line p + button,
  .options {
    margin-top: 12px;
  }
  .selected-answer {
    font-weight: 550;
    font-size: 16px;
  }
  .record input {
    flex: 1;
    width: 100px;
  }
  .record .row {
    flex-wrap: wrap;
  }
  .record .row input {
    min-width: 100px;
  }
  .record select {
    width: 128px;
  }
  .evidence {
    border-top: 1px solid var(--line);
    padding-top: 14px;
  }
  .summary h3 {
    font-size: 17px;
    margin-top: 3px;
  }
  textarea {
    width: 100%;
    resize: vertical;
    margin-top: 8px;
    display: block;
    line-height: 1.55;
  }
  .jump {
    font-weight: 550;
    color: var(--control, var(--visual));
    font-size: 13px;
    padding: 0;
    white-space: normal;
    justify-content: flex-start;
    gap: 5px;
  }
  .jump:hover {
    text-decoration: underline;
  }
  .citation {
    display: grid;
    grid-template-columns: fit-content(9rem) minmax(0, 1fr);
    align-items: baseline;
    gap: 10px;
    margin: 8px 0;
  }
  .citation .jump {
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
  }
  .scores {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(80px, 1fr));
    gap: 8px;
    margin: 12px 0;
    font-variant-numeric: tabular-nums;
  }
  .scores dd {
    font-weight: 600;
    font-size: 18px;
    margin: 2px 0 0;
  }
  .scores dt,
  .scores span {
    font-size: 12px;
    font-weight: 400;
    color: var(--steel);
  }
  .signals {
    margin: 10px 0;
    font-size: 13px;
    color: var(--slate);
  }
  .signals p {
    margin: 7px 0;
  }
  p {
    margin: 4px 0;
    white-space: pre-wrap;
  }
  small {
    display: block;
    font-size: 12px;
    color: var(--steel);
    font-weight: 400;
  }
  .detail {
    display: grid;
    grid-template-columns: 40px 1fr;
    gap: 6px;
    align-items: baseline;
    margin-top: 4px;
  }
  table {
    width: 100%;
    overflow-wrap: anywhere;
    border-spacing: 0;
    font-size: 12px;
    text-align: left;
    table-layout: fixed;
  }
  th,
  td {
    padding: 8px 3px;
    border-bottom: 1px solid var(--line);
    font-variant-numeric: tabular-nums;
  }
  th {
    color: var(--slate);
    font-weight: 500;
  }
  tr.during {
    background: var(--accent-soft);
  }
  .service {
    display: flex;
    justify-content: flex-start;
    text-align: left;
    gap: 12px;
    border-radius: 14px;
    border: 1px solid var(--line);
    padding: 12px 14px;
    white-space: normal;
  }
  .service:hover {
    background: var(--surface);
  }
  pre {
    font-size: 12px;
    max-height: 200px;
    overflow: auto;
    white-space: pre-wrap;
    background: var(--surface);
    padding: 12px;
    border-radius: 12px;
  }
</style>
