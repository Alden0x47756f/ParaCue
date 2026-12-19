import { perspectiveOf, responseCues, type Episode, type ResponseCue, type ResponsePage } from './responses'

export type Transition = NonNullable<Episode['transitions']>[number]
export type Moment = Transition & { owner: string }
export type Link = Moment & { id: string; segment: number; row?: Episode; perspective?: string }

function same(a: Transition, b: Transition) {
  return (
    a.lane === b.lane &&
    a.direction === b.direction &&
    Math.abs(a.at_ms - b.at_ms) <= 1000 &&
    (a.key === b.key || (a.key === 'corner' && b.key === 'smile'))
  )
}
function covers(view: Episode, movement: Moment) {
  if (view.from_ms > movement.start_ms || view.to_ms < movement.end_ms) return false
  if (movement.lane === 'voice')
    return (
      movement.owner === view.speaker_id &&
      (view.pair_status === 'window' ||
        (movement.start_ms >= view.answer_ms && movement.end_ms <= view.answer_end_ms))
    )
  return movement.owner === view.face
}
function inReply(e: Episode, at: number) {
  return e.question_ms <= at && at < Math.max(e.question_end_ms, e.answer_end_ms)
}

function link(page: ResponsePage, event: Moment, pinned: string): Link {
  const face = event.lane === 'voice' ? undefined : event.owner
  const result: Link = {
    ...event,
    segment: page.segment,
    id: JSON.stringify([page.segment, event.at_ms, event.lane, event.owner, event.key]),
  }
  for (const row of page.items) {
    if (row.segment_id !== page.segment || (face && pinned && row.face !== face)) continue
    const view = perspectiveOf(row, face)
    if (!view || event.at_ms < view.question_ms || !covers(view, event)) continue
    result.row = row
    result.perspective = face
    if (inReply(row, event.at_ms)) break
  }
  return result
}

// Keep all original records. Combine nearby descriptions of the same motion
// for the same person. A cue with no matching reply can still seek the video.
export function pageCues(page?: ResponsePage, pinned = ''): Link[] {
  if (!page) return []
  const original: ResponseCue[] = responseCues(page.items, !pinned)
  const out: Link[] = original.map((c) => ({ ...c, segment: c.row.segment_id }))
  for (const m of page.moments ?? []) {
    if (m.at_ms < page.from_ms || m.at_ms >= page.to_ms) continue
    if (!m.owner || (m.lane !== 'voice' && pinned && m.owner !== pinned)) continue
    if (out.some((c) => c.segment === page.segment && c.owner === m.owner && same(m, c))) continue
    out.push(link(page, m, pinned))
  }
  return out.sort((a, b) => a.at_ms - b.at_ms)
}

export function withinEpisode(e: Episode, moments?: Moment[]): Transition[] {
  const out = [...(e.transitions ?? [])]
  for (const m of moments ?? []) {
    if (covers(e, m) && m.at_ms >= e.question_ms && !out.some((t) => same(m, t))) out.push(m)
  }
  return out.sort((a, b) => a.at_ms - b.at_ms)
}
