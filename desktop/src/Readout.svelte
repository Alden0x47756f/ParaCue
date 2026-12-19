<script lang="ts">
  import { tr } from './i18n.svelte'
  import {
    AudioLines,
    ChevronDown,
    ChevronRight,
    ScanFace,
    Clock3,
    Flag,
    Pencil,
    Check,
    X,
    UserRound,
    ArrowLeftRight,
    Hand,
  } from '@lucide/svelte'
  import { changes, speakerLabel, type Change } from './presentation'
  import { expressionColors, expressionKeys, rankScores } from './expressionChart'
  import { expressionReadout, currentSmile } from './expressionHeadline'
  import { atCurrentTrack, sourceTrack } from './faceGroups'
  import { bodyRecords, bodyReadout, bodyStatus, bodyTitle, visibleBody } from './body'
  import { studio as s } from './studio.svelte'
  import { unitHints } from './units'
  import Moments from './Moments.svelte'
  import BodyHistory from './BodyHistory.svelte'
  import ResponseHistory from './ResponseHistory.svelte'
  import { describe, eventTime, zh, formatTime, percent, type Signal } from './api'
  const tab = $derived(s.panel)
  let pageSize = $state(100)
  let chosen = $state('')
  let contents = $state<HTMLDivElement>()
  let filter = $state('')
  let filterSegment = $state(0)
  let editing = $state(false)
  let saving = $state(false)
  let draft = $state('')
  let selected = $derived(filterSegment === s.segment ? filter : '')
  function switchTab(next: typeof s.panel, speaker = '') {
    if (next === 'responses') s.showResponses()
    s.panel = next
    s.focusId = ''
    filter = speaker
    filterSegment = s.segment
    editing = false
    if (speaker) shiftsOnly = false
    pageSize = 100
    chosen = ''
    contents?.scrollTo(0, 0)
  }
  let expanded = $state(false),
    raw = $state(false),
    showFace = $state(true),
    showSound = $state(true)
  let session = $derived(s.item!)
  let req = $derived(session?.request)
  let audio = $derived(req.channels.includes('audio'))
  let visual = $derived(req.channels.includes('visual'))
  let single = $derived(session.kind === 'image')
  let detection = $derived(s.current['face.box'])
  let face = $derived(atCurrentTrack(s.readings['face.expression'], detection))
  let pose = $derived(atCurrentTrack(s.current['face.pose'], detection)?.data)
  const au = $derived(atCurrentTrack(s.current['face.au'], detection))
  let mood = $derived(s.readings['state.expression'])
  let sound = $derived(s.readings['audio.expression'])
  let vad = $derived(s.readings['audio.vad'])
  let prosody = $derived(s.readings['audio.prosody']?.data)
  let evidence = $derived(atCurrentTrack(s.action, detection ?? face))
  const status = $derived(bodyStatus(session))
  const actions = $derived(bodyRecords(s.allView.events, s.faceId, s.combined ? null : s.segment))
  const localActions = $derived.by(() => {
    const rows = bodyRecords(
      [...s.faceRows, ...actions.filter((r) => r.data.kind === 'arm_movement')],
      s.faceId || detection?.track_id || '',
      s.segment,
    )
    return s.followPlayback ? rows.flatMap((row) => visibleBody(row, s.watched) ?? []) : rows
  })
  const posture = $derived(
    s.pendingFrame
      ? undefined
      : bodyReadout(
          localActions,
          s.position,
          s.segment,
          sourceTrack(detection ?? face),
          s.isRealtime && !s.inspectOnly && detection?.status === 'ok',
        ),
  )
  const bodyLabel = $derived(
    posture
      ? (posture.recent ? tr('刚才 ') : '') + describe(posture.row)
      : status === 'unavailable'
        ? tr('肢体模型不可用')
        : s.pendingFrame
          ? tr('当前画面待解析')
          : detection?.status === 'ambiguous'
            ? tr('请点选人脸')
            : detection?.reason === 'face_lost' || (s.multi && !detection)
              ? tr('未检测到所选人脸')
              : tr('当前未检出动作'),
  )
  let keys = $derived(expressionKeys.filter((key) => !s.temporalActive || key !== 'surprise'))
  let scores = $derived(
    rankScores(
      expressionKeys.map((key) => face?.data.scores?.[key] ?? 0),
      s.temporalActive,
    ),
  )
  let valid = $derived(face?.status === 'ok' && !!face?.data.top)
  const smile = $derived(
    valid && !s.pendingFrame
      ? currentSmile(s.faceRows, face, s.position, s.segment, s.followPlayback ? s.watched : undefined)
      : undefined,
  )
  const heading = $derived(valid ? expressionReadout(scores, smile) : undefined)
  const secondary = $derived(audio && !expanded ? heading?.secondary : undefined)
  let sourceTitle = $derived.by(() => {
    const window = face?.data.temporal
    if (window && s.temporalActive)
      return 'Conv16 ' + formatTime(window.from_ms) + ' – ' + formatTime(window.to_ms) + tr(' 切换到单帧')
    return s.singleFrame ? tr('Py-Feat，切换到时序') : tr('连续读数不足，当前显示 Py-Feat 单帧')
  })
  let shifts = $derived(changes(s.allView.emotions ?? []))
  let shiftsOnly = $state(false)
  let events = $derived(
    [...s.allView.events.filter((r) => r.topic !== 'body.action'), ...actions, ...shifts].sort(
      (a, b) => a.start_ms - b.start_ms,
    ),
  )
  let activeSpeaker = $derived.by(() => {
    const speech = s.current['speech.text']
    const edit = (speech && s.edits.get(speech.event_id)) || (sound && s.edits.get(sound.event_id))
    return edit ? edit.speaker_id : sound?.data.speaker_id || speech?.data.speaker_id
  })
  let hasText = $derived(audio && (req.modules.includes('speech.text') || !!session.asset_id))
  let rows = $derived.by(() => {
    const list = shiftsOnly ? shifts : events
    return selected ? list.filter((r) => !isChange(r) && r.data.speaker_id === selected) : list
  })
  function nameOf(id: string) {
    return speakerLabel(id, session.speaker_names)
  }
  function showSpeaker(id: string) {
    switchTab(hasText && s.moments.lines.some((r) => r.turn?.speaker_id === id) ? 'text' : 'events', id)
  }
  async function saveName(e: SubmitEvent) {
    e.preventDefault()
    if (!selected || saving) return
    saving = true
    const id = selected
    if ((await s.renameSpeaker(id, draft.trim())) && id === selected) editing = false
    saving = false
  }
  function focusName(input: HTMLInputElement) {
    input.focus()
    input.select()
  }
  let lock = $derived(!s.multi && s.running && session?.backend?.sface)
  let lostLabel = $derived(
    s.faceId
      ? s.faceId.toUpperCase() + tr(' 未出镜')
      : !lock
        ? tr('未检测到人脸')
        : lock.reason
          ? tr('请重新点选人脸')
          : tr('正在找回所选人脸'),
  )
  let label = $derived(
    valid
      ? (heading?.text ?? zh(face?.data.top))
      : detection?.status === 'ambiguous'
        ? tr('请点选人脸')
        : req.vision === 'mediapipe' && detection?.status === 'ok'
          ? tr('已检测到人脸')
          : detection?.reason === 'face_lost' || (s.multi && !detection)
            ? lostLabel
            : face?.reason === 'low_quality'
              ? tr('画面不清晰')
              : '—',
  )
  const isChange = (row: Change | Signal): row is Change => !('topic' in row)
  let voiceLabel = $derived(
    (sound?.status === 'ok' && describe(sound)) || (vad?.data.speech ? tr('说话中') : vad ? tr('无人说话') : '—'),
  )
  function signed(value?: number | null) {
    return value == null ? '—' : (value > 0 ? '+' : '') + value.toFixed(2)
  }
  function jump(row: Signal) {
    if (row.topic === 'body.action') s.locateSignal(row.segment_id ?? 0, row.start_ms, row.track_id)
    else s.seek(eventTime(row), 0, true)
  }
  // Only animate visible rows. Offscreen history can contain hundreds of entries.
  function panelMotion(node: HTMLElement, initial: boolean) {
    let open = initial
    let animations: Animation[] = []
    function clear() {
      for (const animation of animations) animation.cancel()
      animations = []
    }
    return {
      update(next: boolean) {
        if (next === open) return
        open = next
        clear()
        if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
        const bounds = node.getBoundingClientRect()
        const rows = Array.from(
          node.querySelectorAll<HTMLElement>(
            '.read-tabs, .now, .live-body, .stream > .entry, .contents > section, .entries > .entry, .history > .record, .state, .controls, .empty, .foot, .find, .filters, .waiting, .people',
          ),
        ).filter((el) => {
          const rect = el.getBoundingClientRect()
          return rect.bottom > bounds.top && rect.top < bounds.bottom && rect.height > 0
        })
        if (!open) rows.reverse()
        const step = Math.min(30, (open ? 145 : 100) / Math.max(1, rows.length - 1))
        animations = rows.map((el, i) => {
          const back = {
            transform: 'perspective(640px) translate3d(52px,0,-65px) rotateY(-9deg)',
            opacity: 0,
            filter: 'blur(4px)',
          }
          const front = { transform: 'none', opacity: 1, filter: 'blur(0px)' }
          return el.animate(open ? [back, front] : [front, back], {
            delay: (open ? 55 : 0) + i * step,
            duration: open ? 270 : 190,
            easing: open ? 'cubic-bezier(.16,.8,.25,1)' : 'cubic-bezier(.5,0,.8,.45)',
            fill: open ? 'backwards' : 'both',
          })
        })
      },
      destroy: clear,
    }
  }
</script>

<div
  class="readout"
  use:panelMotion={s.showPanel}
  class:folded={!s.showPanel}
  inert={!s.showPanel}
  class:dual={visual && audio}
  data-detection={detection?.status}
  data-expression={s.current['face.expression']?.status}
  data-source={valid ? (s.temporalActive ? 'conv16' : 'pyfeat') : undefined}
  data-time={detection?.start_ms}
>
  <nav class="read-tabs">
    {#if !single}<button
        class:active={tab === 'changes' || tab === 'events'}
        onclick={() => switchTab('changes')}>{tr("变化")}</button
      >{/if}
    {#if !single}<button
        class:active={tab === 'responses'}
        title={tr("查看相对个人基线的变化和问答过程")}
        onclick={() => switchTab('responses')}>{tr("反应")}</button
      >{/if}
    {#if hasText}<button class:active={tab === 'text'} onclick={() => switchTab('text')}>{tr("转写")}</button>{/if}
    {#if !single && visual}
      <button
        class:active={tab === 'actions'}
        aria-label={tr("肢体动作")}
        title={tr("查看肢体动作记录")}
        onclick={() => switchTab('actions')}>{tr("肢体动作")}</button
      >
    {/if}
    <button class:active={tab === 'current'} onclick={() => switchTab('current')}
      >{single ? tr('当前') : tr('读数')}</button
    >
    {#if tab === 'events'}<span class="spacer"></span><button
        class="all-back"
        onclick={() => switchTab('changes')}>{tr("返回变化")}</button
      >{/if}
  </nav>
  {#if !s.focus && (tab === 'text' || (tab === 'events' && !shiftsOnly)) && (s.speakers.length || selected)}
    <form class="people row" onsubmit={saveName}>
      {#if editing && selected}
        <input
          aria-label={tr("发言人名称")}
          placeholder={speakerLabel(selected)}
          maxlength="32"
          bind:value={draft}
          use:focusName
          onkeydown={(e) => {
            if (e.key === 'Escape' && !e.isComposing) editing = false
          }}
        />
        <button type="submit" disabled={saving} class="icon" aria-label={tr("保存名称")} title={tr("保存名称")}
          ><Check size={16} /></button
        >
        <button
          type="button"
          class="icon"
          aria-label={tr("取消命名")}
          title={tr("取消命名")}
          onclick={() => (editing = false)}><X size={16} /></button
        >
      {:else}
        <UserRound size={15} />
        <select
          aria-label={tr("筛选发言人")}
          value={selected}
          onchange={(e) => switchTab(tab, e.currentTarget.value)}
        >
          <option value="">{tr("全部发言人")}</option>
          {#each s.speakers as id (id)}
            <option value={id}>{nameOf(id)}</option>
          {/each}
        </select>
        {#if selected}
          <button
            type="button"
            class="text-button rename"
            aria-label={tr("命名发言人")}
            onclick={() => {
              draft = session.speaker_names?.[selected] || ''
              editing = true
            }}><Pencil size={13} />{tr("命名")}</button
          >
        {/if}
      {/if}
    </form>
  {/if}

  {#if tab === 'responses'}
    <ResponseHistory />
  {:else if tab === 'actions'}
    <BodyHistory
      rows={actions}
      {status}
      now={bodyLabel}
      active={!!posture}
      recentId={posture?.recent ? posture.row.event_id : undefined}
    />
  {:else if tab === 'changes' || tab === 'text'}
    <Moments
      open={(name) => switchTab(name)}
      speaker={selected}
      face={visual
        ? (s.faceId && label !== lostLabel ? s.faceId.toUpperCase() + ' ' : '') + (smile ? tr('有笑容') : label)
        : ''}
      faceTip={smile
        ? tr('笑容 ') + percent(smile) + ' ' + (heading?.tip ?? label + ' ' + scores[0]?.percent + '%')
        : heading?.tip}
      voice={audio ? voiceLabel : ''}
      action={evidence ? describe(evidence) : undefined}
      body={posture ? bodyLabel : undefined}
    />
  {:else}
    <div class="contents" bind:this={contents}>
      {#if tab === 'current'}
        {#if session.model_run}
          {@const run = session.model_run}
          <button
            class="live-summary"
            onclick={() => {
              s.play = false
              s.reportPage = 'intervals'
              s.dialog = 'cloud'
            }}
          >
            <span
              >{tr("情绪分析")} {run.state === 'checking'
                ? tr('整体核对中')
                : s.global
                  ? tr('查看整体核对')
                  : run.state === 'failed'
                    ? tr('请求中断')
                    : run.done + ' / ' + run.total}<ChevronRight size={14} /></span
            >
            {#if s.currentInsight}{s.currentInsight}{/if}
          </button>
        {/if}
        {#if session.status === 'failed' && session.error}
          <div class="notice">{tr(session.error.message)}</div>
        {/if}
        {#if s.pendingFrame}
          <div class="waiting">
            {session.status === 'paused' ? tr('这段还没解析，恢复任务后可查看读数。') : tr('正在等待当前画面的读数')}
            {#if session.progress_ms > req.range.from_ms}
              <button class="text-button" onclick={() => s.returnToAnalysis()}>
                {tr("回到已解析处")} {formatTime(session.progress_ms, false)}
              </button>
            {/if}
          </div>
        {:else}
          {#if visual}
            <section class="facial">
              <button class="card-header" onclick={() => (showFace = !showFace)} aria-expanded={showFace}>
                <ScanFace size={16} />{tr("面部表达")}
                <span class="spacer"></span>
                {#if detection?.status === 'ok'}<span class="muted"
                    >{detection.track_id?.toUpperCase()} {tr("质量")} {percent(detection.quality)}</span
                  >{/if}
                {#if showFace}<ChevronDown size={14} />{:else}<ChevronRight size={14} />{/if}
              </button>
              {#if showFace}
                {#if s.multi && s.faceTracks.length && (single || !s.showTimeline)}
                  <label class="pair"
                    >{tr("分析人脸")}<select value={s.faceChoice} onchange={(e) => s.pickFaceOption(e.currentTarget)}>
                      <option value="">{tr("自动")}{s.faceId ? ' ' + s.faceId.toUpperCase() : ''}</option>
                      {#each s.faceOptions as entry}<option value={entry.id}
                          >{tr("人脸")} {entry.id.toUpperCase()}</option
                        >{/each}
                      {#if s.faceOptions.length < s.faceTracks.length}
                        <option value="more"
                          >{tr("显示其余轨迹（")}{s.faceTracks.length - s.faceOptions.length}{tr("）")}</option
                        >
                      {:else if s.includeBrief}<option value="less">{tr("收起其余轨迹")}</option>{/if}
                    </select></label
                  >
                {/if}
                <div class="row summary">
                  <strong title={smile ? tr('Deep32，连续两次笑容分数不低于 70%') : (heading?.tip ?? label)}>
                    {heading?.primary ?? label}
                  </strong>
                  {#if heading?.score}
                    <span class="bigscore">{heading.score}</span>
                  {/if}
                  <span class="spacer"></span>
                  {#if s.canUseTemporal && valid}
                    <button
                      class="expression-source"
                      title={sourceTitle}
                      aria-label={tr("切换表情读数来源")}
                      aria-pressed={s.temporalActive}
                      disabled={!s.temporalActive && !s.singleFrame}
                      onclick={() => s.setSingleFrame(!s.singleFrame)}
                    >
                      {s.temporalActive ? tr('时序') : tr('单帧')}
                      {#if s.singleFrame || s.temporalActive}<ArrowLeftRight size={12} />{/if}
                    </button>
                  {/if}
                  {#if req.vision !== 'mediapipe'}
                    <button
                      class="text-button more"
                      aria-expanded={expanded}
                      onclick={() => (expanded = !expanded)}
                      >{expanded ? tr('收起') : tr('表情分数')} <ChevronDown size={13} /></button
                    >
                  {/if}
                </div>
                <div class="class-scores" title={heading?.tip}>
                  {#if s.multi && s.faceId && detection?.status !== 'ok' && !single && !s.isRealtime}
                    {@const start = s.faceTracks.find((f) => f.id === s.faceId)?.start_ms}
                    {#if start !== undefined}<button class="text-button" onclick={() => s.seek(start)}
                        >{tr("跳到首次出现")} {formatTime(start)}</button
                      >{/if}
                  {:else}
                    {secondary ?? ''}
                  {/if}
                </div>
                {#if req.vision !== 'mediapipe'}
                  {#if expanded || !audio}<div class="bars" class:expanded>
                      {#each expanded ? keys : [0, 1, 2].map((i) => scores[i]?.key) as name}
                        {@const score = name && valid ? face?.data.scores?.[name] : undefined}
                        <button
                          title={name ? tr('查看') + zh(name) + tr('曲线') : undefined}
                          disabled={!name}
                          onclick={() => {
                            if (name === 'surprise') s.setSingleFrame(true)
                            s.curves = s.showTimeline = true
                            s.metric = name
                            s.chart(true)
                          }}
                          class="rank"
                        >
                          <span>{zh(name)}</span>
                          <div class="track">
                            <i style:background={expressionColors[name]} style:width={percent(score ?? 0, 2)}
                            ></i>
                          </div>
                          <span class="time">{percent(score, 1)}</span>
                        </button>
                      {/each}
                    </div>{/if}
                  <div class="valence">
                    {#each [['valence', tr('效价'), face?.data.valence], ['arousal', tr('唤醒度'), face?.data.arousal]] as entry}
                      {@const v = entry[2] as number | null}
                      <button
                        class="meter"
                        title={tr('查看') + entry[1] + tr('曲线')}
                        onclick={() => {
                          s.curves = s.showTimeline = true
                          s.metric = String(entry[0])
                          s.chart(true)
                        }}
                      >
                        <span>{entry[1]}</span><b>{signed(v)}</b>
                        <div class="gauge">
                          <i
                            style:left={percent(0.5 + Math.min(0, v ?? 0) / 2)}
                            style:width={percent(Math.abs(v ?? 0) / 2)}
                          ></i>
                        </div>
                      </button>
                    {/each}
                  </div>
                {/if}
                <div class="action-row">
                  <button class="text-button detail" onclick={() => (raw = !raw)}
                    >{raw ? tr('收起细节') : tr('动作与姿态')}
                    {#if raw}<ChevronDown size={14} />{:else}<ChevronRight size={14} />{/if}</button
                  >
                  {#if !single && evidence}
                    <button
                      class="action"
                      title={formatTime(eventTime(evidence))}
                      onclick={() => jump(evidence!)}
                    >
                      {describe(evidence)}
                    </button>
                  {/if}
                </div>
                {#if raw}
                  <div class="measures angles">
                    <div>{tr("转头")} <b>{pose?.yaw_deg == null ? '—' : pose.yaw_deg.toFixed(1) + '°'}</b></div>
                    <div>{tr("俯仰")} <b>{pose?.pitch_deg == null ? '—' : pose.pitch_deg.toFixed(1) + '°'}</b></div>
                    <div>{tr("侧倾")} <b>{pose?.roll_deg == null ? '—' : pose.roll_deg.toFixed(1) + '°'}</b></div>
                    {#each Object.entries(au?.data.values || {}).sort( ([a], [b]) => a.localeCompare(b) ) as [name, val]}
                      <button
                        title={tr(unitHints[name])}
                        onclick={() => {
                          s.curves = s.showTimeline = true
                          s.au = name
                          s.chart(true)
                        }}>{name}<b>{percent(val)}</b></button
                      >
                    {/each}
                  </div>
                {/if}
              {/if}
            </section>
            {#if !single && (status !== 'off' || posture || actions.length)}
              <section class="posture">
                <button
                  class="card-header"
                  title={posture ? bodyTitle(posture.row) : tr('查看肢体动作记录')}
                  onclick={() => switchTab('actions')}
                >
                  <Hand size={16} color="var(--success)" />{tr("肢体动作")}
                  <span class="spacer"></span>
                  <span class="ellipsis" class:detected={!!posture}>{bodyLabel}</span>
                  <ChevronRight size={14} />
                </button>
              </section>
            {/if}
          {/if}
          {#if audio}
            <section class="voice">
              <button class="card-header" onclick={() => (showSound = !showSound)} aria-expanded={showSound}>
                <AudioLines size={16} />{tr("声音表达")}
                <span class="spacer"></span>
                {#if showSound}<ChevronDown size={14} />{:else}<ChevronRight size={14} />{/if}
              </button>
              {#if showSound}
                <div class="row voice-result">
                  <div class="voice-label ellipsis" class:audio-only={!visual} title={voiceLabel}>
                    {voiceLabel}
                  </div>
                  {#if activeSpeaker}
                    <button
                      class="speaker-link"
                      title={nameOf(activeSpeaker)}
                      onclick={() => showSpeaker(activeSpeaker!)}
                    >
                      <UserRound size={13} /><span class="ellipsis">{nameOf(activeSpeaker)}</span
                      ><ChevronRight size={13} />
                    </button>
                  {/if}
                </div>
                <div class="measures">
                  <div>{tr("音高")}<b>{prosody?.f0_hz ? Math.round(prosody.f0_hz) + ' Hz' : '—'}</b></div>
                  <div>
                    {tr("能量")}<b>{prosody?.rms_dbfs != null ? prosody.rms_dbfs.toFixed(1) + ' dBFS' : '—'}</b>
                  </div>
                </div>
                {#if !visual}<div class="small-text">
                    {prosody?.pause_ms ? tr('停顿 ') + (prosody.pause_ms / 1000).toFixed(2) + tr(' 秒') : ''}
                  </div>{/if}
              {/if}
            </section>
          {/if}
          {#if visual && audio && req.attribution === 'confirmed_single'}
            <section class="combine">
              <div class="row">
                {tr("声画对照")}<span class="spacer"></span>
                <span class="badge"
                  >{mood?.data.conflict
                    ? tr('表情与语气不同')
                    : mood?.data.attribution === 'confirmed_single'
                      ? zh(mood.data.top)
                      : tr('分开显示')}</span
                >
              </div>
            </section>
          {/if}
        {/if}
      {:else}
        {#if tab === 'events' && visual && req.modules.includes('face.expression')}
          <div class="filters">
            <button
              class:active={!shiftsOnly}
              onclick={() => {
                shiftsOnly = false
                switchTab('events')
              }}>{tr("全部")}</button
            >
            <button
              class:active={shiftsOnly}
              onclick={() => {
                shiftsOnly = true
                switchTab('events')
              }}>{tr("表情变化")}</button
            >
          </div>
        {/if}
        {#if rows.length}
          <div class="entries">
            {#each rows.slice(0, pageSize) as entry (entry.event_id)}
              {@const hot =
                (isChange(entry) || (entry.segment_id ?? 0) === s.segment) &&
                (isChange(entry) ||
                  (entry.topic !== 'body.action' && entry.topic !== 'face.action') ||
                  !!atCurrentTrack(entry, detection ?? face)) &&
                entry.start_ms <= s.position &&
                (entry.end_ms > s.position || entry.start_ms === s.position)}
              {#if isChange(entry)}
                <button
                  class="entry change"
                  class:hot
                  title={tr("该时段的平均分")}
                  onclick={() => s.seek(entry.start_ms, 0, true)}
                >
                  <span class="time">{formatTime(entry.start_ms)}</span>
                  <span class="caption"
                    ><i style:background={expressionColors[entry.name]}></i>
                    {#if entry.previous}<span class="from">{zh(entry.previous)} →</span>{/if}{zh(entry.name)}
                  </span>
                  <b>{percent(entry.score)}</b>
                </button>
              {:else}
                <button
                  class="entry"
                  class:gesture={entry.topic === 'body.action'}
                  class:hot
                  onclick={() => {
                    chosen = chosen === entry.event_id ? '' : entry.event_id
                    jump(entry)
                  }}
                >
                  <span class="time">{formatTime(eventTime(entry))}</span>
                  <span class="caption">
                    {#if entry.topic === 'body.action'}
                      <Hand size={14} color="var(--success)" />
                      <b class="by">{entry.track_id?.toUpperCase()}</b>
                    {:else if entry.topic === 'user.marker'}<Flag
                        size={14}
                      />{:else if entry.topic === 'audio.expression'}<AudioLines size={14} />{/if}
                    {#if entry.data.speaker_id && !selected}<b class="by">{nameOf(entry.data.speaker_id)}</b
                      >{/if}
                    {describe(entry) || (entry.topic === 'audio.expression' ? tr('语音') : '—')}
                  </span>
                  {#if tab === 'events' && entry.end_ms > entry.start_ms}<span class="small-text">
                      {((entry.end_ms - entry.start_ms) / 1000).toFixed(2)} {tr("秒")}</span
                    >{/if}
                </button>
                {#if chosen === entry.event_id && entry.topic === 'face.action'}
                  <div class="evidence">
                    <div>{tr("开始")} {formatTime(entry.start_ms)}　{tr("峰值")} {formatTime(eventTime(entry))}</div>
                    <div>{tr("结束")} {formatTime(entry.end_ms)}　{tr("强度")} {percent(entry.data.strength, 1)}</div>
                  </div>
                {/if}
              {/if}
            {/each}
            {#if rows.length > pageSize}<button class="text-button extra" onclick={() => (pageSize += 100)}
                >{tr("加载更多（剩余")} {rows.length - pageSize} {tr("条）")}</button
              >{/if}
          </div>
        {:else}
          <div class="none">
            <Clock3 size={24} />{shiftsOnly ? tr('暂无表情变化') : tr('暂无事件')}
          </div>
        {/if}
      {/if}
    </div>
  {/if}
</div>

<button
  class="rail"
  class:visible={!s.showPanel}
  inert={s.showPanel}
  aria-label={tr("展开侧栏")}
  title={tr("展开侧栏")}
  onclick={() => (s.showPanel = true)}
>
  {#if visual}
    <span class="slot" style:--tone="var(--visual)" title={label}>
      <i><ScanFace size={18} /></i>
      <b>{s.pendingFrame ? tr('待解析') : (heading?.primary ?? label)}</b>
      <small>{s.pendingFrame ? '' : (heading?.score ?? '')}</small>
    </span>
  {/if}
  {#if audio}
    <span class="slot" style:--tone="var(--audio)" title={voiceLabel}>
      <i><AudioLines size={18} /></i>
      <b>{s.pendingFrame ? tr('待解析') : voiceLabel}</b>
      <small>{!s.pendingFrame && activeSpeaker && vad?.data.speech ? nameOf(activeSpeaker) : ''}</small>
    </span>
  {/if}
  {#if visual && !single && status !== 'off'}
    <span class="slot" style:--tone="var(--success)" title={bodyLabel}>
      <i><Hand size={18} /></i>
      <b
        >{posture
          ? describe(posture.row)
          : status === 'unavailable'
            ? tr('不可用')
            : s.pendingFrame
              ? tr('待解析')
              : '—'}</b
      >
      <small>{posture?.recent ? tr('刚才') : ''}</small>
    </span>
  {/if}
  {#if !single}<span class="clock">{formatTime(s.position, false)}</span>{/if}
</button>

<style>
  .rail {
    position: absolute;
    inset: 0 0 0 auto;
    width: calc(var(--rail-width, 92px) - 2px);
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: stretch;
    justify-content: flex-start;
    padding: 0 8px;
    container-type: size;
    border-radius: inherit;
    background: transparent;
    visibility: hidden;
    opacity: 0;
    transform: translateX(16px) scale(0.92);
  }
  .rail.visible {
    visibility: visible;
    opacity: 1;
    transform: none;
  }
  .rail:hover {
    background: var(--surface);
  }
  .slot {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    justify-items: center;
    align-content: center;
    gap: 5px;
    height: min(118px, 29cqh);
  }
  .slot + .slot {
    border-top: 1px solid var(--line);
  }
  .slot i {
    display: grid;
    place-items: center;
    width: 32px;
    height: 32px;
    border-radius: 11px;
    color: var(--tone);
    background: color-mix(in srgb, var(--tone) 8%, transparent);
  }
  .slot b,
  .slot small,
  .clock {
    max-width: 100%;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    font-variant-numeric: tabular-nums;
  }
  .slot b {
    font-size: 13px;
    min-width: 0;
  }
  .slot small,
  .clock {
    font-size: 12px;
    font-weight: 400;
    color: var(--steel);
  }
  .slot small {
    line-height: 16px;
    height: 16px;
    min-width: 0;
  }
  .clock {
    margin: auto 0 min(14px, 3cqh);
  }
  @container (height < 320px) {
    .slot {
      gap: 3px;
    }
    .slot i {
      height: 23px;
      width: 26px;
      border-radius: 8px;
    }
    .slot small {
      display: none;
    }
  }
  @container (height < 175px) {
    .slot {
      display: flex;
      align-items: center;
      gap: 3px;
      height: 33%;
    }
    .clock {
      display: none;
    }
    .slot b {
      font-size: 11px;
    }
  }
  .readout.folded {
    visibility: hidden;
    opacity: 0;
  }
  @media (prefers-reduced-motion: no-preference) {
    .readout {
      transition: opacity 155ms ease 45ms;
    }
    .readout.folded {
      transition:
        opacity 140ms ease 145ms,
        visibility 0s 290ms;
    }
    .rail {
      transition:
        opacity 100ms,
        transform 160ms,
        visibility 0s 160ms;
    }
    .rail.visible {
      transition:
        opacity 150ms ease 225ms,
        transform 225ms cubic-bezier(0.18, 0.82, 0.2, 1) 205ms;
    }
  }
  .waiting {
    display: grid;
    justify-items: start;
    gap: 8px;
    padding: 16px 4px;
    font-size: 14px;
    color: var(--steel);
  }
  .live-summary {
    display: block;
    text-align: left;
    width: 100%;
    white-space: normal;
    overflow-wrap: anywhere;
    background: var(--accent-soft);
    border-radius: 12px;
    padding: 12px 14px;
    line-height: 1.6;
    font-size: 13px;
    font-weight: 400;
  }
  .live-summary span {
    display: flex;
    align-items: center;
    justify-content: space-between;
    color: var(--control, var(--visual));
    font-weight: 600;
    margin-bottom: 4px;
  }
  .readout {
    width: calc(var(--panel-width, 100% + 2px) - 2px);
    container-type: inline-size;
    height: 100%;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .read-tabs {
    display: flex;
    align-items: center;
    gap: clamp(10px, 4cqw, 20px);
    padding: 0 18px;
    border-bottom: 1px solid var(--line);
    flex: none;
    height: 48px;
  }
  .read-tabs button:not(.icon) {
    position: relative;
    display: flex;
    height: 100%;
    border-radius: 0;
    color: var(--steel);
    font-size: 14px;
    gap: 6px;
  }
  .read-tabs button.active {
    color: var(--ink);
    font-weight: 600;
  }
  .read-tabs button.active:after {
    content: '';
    position: absolute;
    bottom: 0;
    background: var(--ink);
    width: 100%;
    height: 2px;
  }
  .read-tabs button.all-back {
    font-size: 12px;
  }
  :global(html[lang='en']) .read-tabs {
    gap: clamp(6px, 2.6cqw, 15px);
    padding-inline: 12px;
    justify-content: space-between;
    flex-wrap: wrap;
    height: auto;
    row-gap: 0;
  }
  :global(html[lang='en']) .read-tabs button:not(.icon) {
    flex: none;
    height: 42px;
    font-size: clamp(11px, 3.6cqw, 14px);
  }
  @container (max-width: 410px) {
    :global(html[lang='en']) .read-tabs button.all-back {
      display: none;
    }
  }
  @container (max-width: 330px) {
    .read-tabs {
      gap: 10px;
      padding-inline: 12px;
    }
    .read-tabs button:not(.icon) {
      font-size: 13px;
    }
    .read-tabs button.all-back {
      display: none;
    }
  }
  @container (max-width: 288px) {
    .read-tabs {
      gap: 8px;
    }
  }
  .posture .card-header {
    font-weight: 500;
  }
  .posture .ellipsis {
    color: var(--steel);
    font-size: 12px;
  }
  .posture .detected {
    color: var(--success);
    font-weight: 600;
  }
  .contents {
    overflow: auto;
    min-height: 0;
    flex: 1;
    position: relative;
  }
  .people {
    height: 50px;
    flex: none;
    padding: 8px 16px;
    gap: 8px;
    color: var(--slate);
    border-bottom: 1px solid var(--line);
  }
  .people select,
  .people input {
    font-size: 13px;
    min-width: 0;
    flex: 1;
    height: 32px;
    padding: 0 8px;
  }
  .people select {
    background-color: var(--surface);
    border-color: transparent;
    text-overflow: ellipsis;
  }
  @supports (appearance: base-select) and selector(select::picker(select)) {
    .people select {
      line-height: 30px;
      padding-right: 26px;
    }
  }
  .people .rename,
  .speaker-link {
    gap: 5px;
    font-size: 12px;
  }
  .voice-result {
    justify-content: space-between;
    gap: 8px;
  }
  .speaker-link {
    max-width: 53%;
    min-width: 0;
    background: var(--soft);
    color: var(--slate);
    padding: 4px 7px;
    border-radius: 12px;
  }
  .speaker-link:hover {
    background: var(--accent-soft);
    color: var(--ink);
  }
  .by {
    font-size: 12px;
    font-weight: 600;
    color: var(--slate);
    margin-right: 6px;
  }
  section {
    padding: 16px 18px;
    border-bottom: 1px solid var(--line);
    font-size: 13px;
  }
  .card-header {
    width: 100%;
    height: 20px;
    border-radius: 0;
    color: var(--slate);
    justify-content: flex-start;
    font-size: 13px;
  }
  .card-header .muted {
    font-size: 12px;
  }
  .facial .summary {
    margin-top: 6px;
    height: 30px;
    gap: 6px;
    flex-wrap: nowrap;
  }
  .summary strong {
    min-width: 0;
    font-size: 18px;
    font-weight: 650;
    line-height: 26px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .class-scores {
    height: 20px;
    line-height: 20px;
    margin-bottom: 10px;
    color: var(--steel);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .class-scores .text-button {
    height: 100%;
    vertical-align: top;
  }
  .expression-source {
    height: 23px;
    padding: 0 7px;
    gap: 4px;
    border-radius: 12px;
    background: var(--soft);
    color: var(--slate);
    font-size: 12px;
    white-space: nowrap;
  }
  .expression-source:hover:not(:disabled) {
    background: var(--accent-soft);
    color: var(--control, var(--visual));
  }
  .audio-only {
    font-size: 28px;
    font-weight: 650;
    letter-spacing: -0.75px;
  }
  .bigscore {
    font-size: 16px;
    line-height: 26px;
    font-weight: 500;
    color: var(--steel);
    font-variant-numeric: tabular-nums;
  }
  .rank {
    display: grid;
    align-items: center;
    grid-template-columns: 42px 1fr 52px;
    gap: 9px;
    width: 100%;
    font-size: 12px;
    line-height: 1.6;
    text-align: left;
    color: var(--slate);
    font-variant-numeric: tabular-nums;
  }
  .rank:hover,
  .meter:hover {
    color: #000;
  }
  .rank .time {
    text-align: right;
  }
  .rank i {
    background: #a4b3d0;
  }

  .bars {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .more {
    font-size: 12px;
    height: 26px;
    display: flex;
    margin-left: auto;
  }
  .evidence {
    border-left: 2px solid #bdcff8;
    padding: 5px 10px;
    margin: 3px 8px 9px;
    color: var(--slate);
    font-size: 12px;
    line-height: 1.8;
    overflow-wrap: anywhere;
    font-variant-numeric: tabular-nums;
  }
  .extra {
    display: flex;
    margin: 14px auto;
    font-size: 13px;
  }
  .bars {
    margin-bottom: 16px;
  }
  .dual section {
    padding: 12px 18px;
  }
  .bars.expanded {
    /* Keep the same space for six temporal or seven single-frame scores. */
    min-height: calc(7 * 20px + 6 * 6px);
  }
  .dual .voice-label {
    margin: 6px 0;
  }
  .dual .read-tabs {
    height: 43px;
  }
  .dual .combine {
    border: 0;
  }
  @media (max-height: 760px) {
    .dual section {
      padding: 9px 14px;
    }
    .dual .voice-label {
      margin: 3px 0;
    }
  }
  .valence,
  .measures {
    display: grid;
    grid-template-columns: 1fr 1fr;
    align-items: center;
    gap: 14px;
  }
  .meter {
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 6px;
    text-align: left;
    line-height: 1.5;
    color: var(--slate);
    font-size: 12px;
  }
  .meter b,
  .measures b {
    font-weight: 600;
    color: var(--ink);
    font-variant-numeric: tabular-nums;
  }
  .gauge {
    position: relative;
    grid-column: 1/-1;
    background: var(--soft);
    height: 5px;
    border-radius: 10px;
  }
  .gauge:after {
    content: '';
    position: absolute;
    height: 11px;
    width: 1px;
    left: 50%;
    top: -3px;
    background: #858c97;
  }
  .gauge i {
    background: #52627c;
    border-radius: 4px;
    height: 100%;
    position: absolute;
  }
  .action-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 30px;
    margin-top: 8px;
  }
  .detail,
  .action {
    font-size: 12px;
  }
  .action {
    padding: 4px 10px;
    background: #f4f8fe;
  }
  .angles {
    max-height: 146px;
    height: 146px;
    overflow: auto;
    margin-top: 8px;
    align-content: start;
  }
  .facial .valence {
    height: 30px;
  }
  .facial .bars .rank {
    height: 20px;
  }
  .voice-label {
    height: 28px;
    line-height: 28px;
  }
  .voice .measures {
    height: 20px;
    white-space: nowrap;
  }
  .voice .small-text {
    height: 20px;
  }
  .rank i,
  .gauge i {
    transition:
      width 120ms linear,
      left 120ms linear;
  }
  .filters {
    display: flex;
    gap: 6px;
    padding: 10px 12px 6px;
    background: white;
    position: sticky;
    top: 0;
    z-index: 2;
  }
  .filters button {
    padding: 5px 10px;
    border-radius: 20px;
    font-size: 12px;
    color: var(--slate);
  }
  .filters .active {
    background: var(--soft);
    color: var(--ink);
    font-weight: 600;
  }
  .change i {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    margin-right: 4px;
  }
  .change b {
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .from {
    color: var(--steel);
    margin-right: 4px;
  }
  .measures {
    gap: 8px 12px;
    font-size: 12px;
    color: var(--steel);
  }
  .measures > * {
    display: flex;
    gap: 4px;
    justify-content: space-between;
  }
  .measures button:hover {
    text-decoration: underline;
  }
  .voice-label {
    margin: 10px 0;
    font-size: 16px;
    font-weight: 550;
  }
  .voice-label.audio-only {
    font-size: 22px;
  }
  .entries {
    padding: 6px 8px;
  }
  .entry {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    justify-content: flex-start;
    text-align: left;
    border-radius: 10px;
    white-space: normal;
    width: 100%;
    padding: 12px 10px;
    font-size: 13px;
  }
  .entry .time {
    font-size: 12px;
    color: var(--steel);
  }
  .entry .caption {
    flex: 1;
    overflow-wrap: anywhere;
  }
  .entry.gesture .caption {
    display: flex;
    align-items: center;
    gap: 4px;
  }
  .entry.gesture .by {
    margin-right: 0;
  }
  @container (max-width: 300px) {
    .entry.gesture {
      gap: 6px;
      padding-inline: 6px;
      font-size: 12px;
    }
  }
  .entry:hover {
    background: var(--surface);
  }
  .entry.hot {
    background: #edf3ff;
  }
  .none {
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
    text-align: center;
    height: 100%;
    gap: 14px;
    padding: 24px;
    color: var(--steel);
    font-size: 13px;
  }
  .notice {
    margin: 14px;
    padding: 12px;
    color: var(--error);
    background: #fff3f3;
    border-radius: 12px;
    font-size: 13px;
  }
</style>
