<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount, untrack } from 'svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, parseTime, problem, rpc, type Turn } from './api'
  import { speakerLabel } from './presentation'
  let { turn, close }: { turn: Turn; close: () => void } = $props()
  const initial = untrack(() => turn)
  const rev = untrack(() => s.allView.edit_rev ?? 0)
  let draft = $state(initial.text)
  let by = $state(initial.speaker_id ?? '')
  let prior = $state(initial.manual_pair ? (initial.question_id ?? 'none') : 'auto')
  let face = $state(initial.face_id ?? '')
  let a = $state(formatTime(initial.face_range?.[0] ?? initial.start_ms))
  let b = $state(formatTime(initial.face_range?.[1] ?? initial.end_ms))
  let error = $state('')
  let busy = $state(false)
  const people = $derived([
    ...new Set(
      (s.allView.turns ?? [])
        .filter((t) => t.segment_id === turn.segment_id)
        .flatMap((t) => [t.speaker_id, t.original_speaker])
        .filter((x): x is string => !!x),
    ),
  ])
  const faces = $derived([
    ...new Set(
      [
        ...s.faceTracks
          .filter((f) => f.start_ms < turn.end_ms && f.last_ms + 220 > turn.start_ms)
          .map((f) => f.id),
        ...s.allView.events
          .filter(
            (r) =>
              (r.topic === 'face.action' || r.topic === 'body.action') &&
              r.segment_id === turn.segment_id &&
              r.start_ms < turn.end_ms &&
              r.end_ms > turn.start_ms,
          )
          .map((r) => r.track_id),
        s.current['face.box']?.track_id,
        initial.face_id,
      ].filter((x): x is string => !!x),
    ),
  ])
  let questions = $derived(
    s.moments.lines
      .filter(
        (m) =>
          m.segment === turn.segment_id &&
          m.start < turn.start_ms &&
          m.turn?.speaker_id &&
          m.turn.speaker_id !== by,
      )
      .reverse(),
  )
  type Hint = { answer_id: string; question_id: string; question_stamp: string }
  const session = untrack(() => s.item?.id)
  let priorStamp = $state(untrack(() => questions.find((m) => m.id === prior)?.turn?.stamp))
  function choose(id: string) {
    prior = id
    priorStamp = questions.find((m) => m.id === id)?.turn?.stamp
  }
  let hint = $state<Hint>()
  const suggested = $derived(
    hint &&
      turn.id === initial.id &&
      turn.stamp === initial.stamp &&
      draft === initial.text &&
      by === initial.speaker_id &&
      prior === 'auto' &&
      s.item?.id === session &&
      (s.allView.edit_rev ?? 0) === rev
      ? questions.find((m) => m.id === hint?.question_id && m.turn?.stamp === hint?.question_stamp)
      : undefined,
  )
  onMount(() => {
    if (
      !session ||
      !initial.speaker_id ||
      initial.manual_pair ||
      initial.stale ||
      initial.question_id ||
      !questions.length ||
      !/[a-z]/i.test(initial.text)
    )
      return
    let active = true
    void rpc<Hint | null>('question_hint', {
      id: session,
      query: {
        turn_id: initial.id,
        segment_id: initial.segment_id,
        expected_rev: rev,
        stamp: initial.stamp,
      },
    })
      .then((r) => {
        if (active && r?.answer_id === initial.id) hint = r
      })
      .catch(() => {
        // Suggestions are optional. Local correction stays available without weights.
      })
    return () => {
      active = false
    }
  })
  async function save(undo = false) {
    if (busy) return
    busy = true
    error = ''
    try {
      if (s.item?.id !== session || turn.id !== initial.id) {
        error = tr('会话已更新，请重新选择。')
        return
      }
      const linking = !undo && prior !== 'auto' && prior !== 'none'
      if (
        linking &&
        (!priorStamp || !questions.some((m) => m.id === prior && m.turn?.stamp === priorStamp))
      ) {
        error = tr('提问已更新，请重新选择。')
        return
      }
      if (
        !undo &&
        face &&
        !(parseTime(a) >= turn.start_ms && parseTime(a) < parseTime(b) && parseTime(b) <= turn.end_ms)
      ) {
        error = tr('请选择这句台词内的时间。')
        return
      }
      await s.correct({
        turn_id: initial.id,
        segment_id: initial.segment_id,
        expected_rev: rev,
        stamp: initial.stamp,
        undo,
        ...(!undo
          ? {
              text: draft.trim(),
              speaker_id: by || null,
              question_id: prior === 'auto' ? null : prior === 'none' ? '' : prior,
              ...(linking ? { question_stamp: priorStamp } : {}),
              face_id: face || null,
              face_range: face ? [parseTime(a), parseTime(b)] : null,
            }
          : {}),
      })
      close()
    } catch (e) {
      error = problem(e).message
      if (problem(e).code === 'STALE') s.chart(true)
    } finally {
      busy = false
    }
  }
</script>

<form
  onsubmit={(e) => {
    e.preventDefault()
    void save()
  }}
>
  <textarea rows="3" aria-label={tr("校订台词")} maxlength="3600" bind:value={draft}></textarea>
  <label
    >{tr("发言人")}<select
      aria-label={tr("本句发言人")}
      bind:value={by}
      onchange={() => {
        face = ''
        choose('auto')
      }}
    >
      <option value="">{tr("待定")}</option>
      {#each people as p}<option value={p}>{speakerLabel(p, s.item?.speaker_names)}</option>{/each}
    </select></label
  >
  {#if by && (questions.length || turn.question_id)}
    <label
      >{tr("回应哪句")}<select
        bind:value={prior}
        onchange={(e) => choose(e.currentTarget.value)}
        aria-label={tr("回应哪句")}
      >
        <option value="auto">{tr("自动查找")}</option><option value="none">{tr("不关联")}</option>
        {#each questions as m}<option value={m.id}>{formatTime(m.start, false)}　{m.turn?.text}</option
          >{/each}
      </select></label
    >
    {#if suggested}
      {@const q = suggested}
      <button
        type="button"
        class="hint"
        title={tr('本地模型建议，保存校订后关联\n') + q.turn?.text}
        disabled={busy}
        onclick={() => choose(q.id)}
      >
        <span>{tr("可能回应")} {formatTime(q.start, false)}</span>
        <span class="ellipsis">{q.turn?.text}</span>
        <strong>{tr("选用")}</strong>
      </button>
    {/if}
  {/if}
  {#if by && faces.length}
    <label
      >{tr("发言人脸")}<select bind:value={face} aria-label={tr("确认本句人脸")}>
        <option value="">{tr("未确认")}</option>
        {#each faces as f}<option value={f}>{f.toUpperCase()}</option>{/each}
      </select></label
    >
    {#if face}
      <div class="clip">
        <input aria-label={tr("确认起点")} bind:value={a} />{tr("至")}<input aria-label={tr("确认终点")} bind:value={b} />
      </div>
    {/if}
  {/if}
  {#if initial.edited}<small>{tr("原文")}　{initial.original}</small>{/if}
  {#if error}<p class="risk">{tr(error)}</p>{/if}
  <div class="row">
    {#if initial.edited || initial.stale}<button
        class="text-button"
        type="button"
        disabled={busy}
        onclick={() => save(true)}>{tr("撤销上次")}</button
      >{/if}
    <span class="spacer"></span>
    <button type="button" class="secondary compact" disabled={busy} onclick={close}>{tr("取消")}</button>
    <button class="primary compact" disabled={busy || !draft.trim()}>{tr("保存校订")}</button>
  </div>
</form>

<style>
  form {
    display: grid;
    min-width: 0;
    padding: 16px;
    gap: 13px;
    font-size: 13px;
  }
  textarea {
    resize: vertical;
    min-height: 72px;
    line-height: 1.6;
    font-size: 14px;
  }
  label,
  .clip {
    display: grid;
    grid-template-columns: 62px minmax(0, 1fr);
    align-items: center;
    gap: 10px;
    color: var(--slate);
  }
  .clip {
    grid-template-columns: 1fr auto 1fr;
  }
  .clip input {
    text-align: center;
    padding: 6px;
  }
  select {
    padding-right: 28px;
    height: 36px;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    color: var(--ink);
  }
  small {
    color: var(--steel);
    line-height: 1.5;
    overflow-wrap: anywhere;
    font-size: 12px;
  }
  .row {
    gap: 7px;
  }
  .hint {
    min-width: 0;
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    align-items: center;
    gap: 8px;
    padding: 8px 10px;
    margin-top: -6px;
    text-align: left;
    border-radius: 8px;
    background: var(--soft);
    color: var(--slate);
    font-size: 12px;
  }
  .hint strong {
    color: var(--visual);
    font-weight: 600;
  }
</style>
