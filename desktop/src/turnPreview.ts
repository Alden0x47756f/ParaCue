import type { Moment, Transition } from './responseMoments'

// Only replace a smile with another smile. Keep the voice and body slots,
// any explicitly selected cue, and the order of the original timeline.
export function turnPreview(
  turns: Transition[],
  face?: string | null,
  moments?: Moment[],
  selected?: Transition,
) {
  if (turns.length <= 2) return turns
  const focus =
    selected &&
    turns.find(
      (t) =>
        t.at_ms === selected.at_ms &&
        t.key === selected.key &&
        t.lane === selected.lane &&
        t.direction === selected.direction,
    )
  const preview = focus && turns.indexOf(focus) >= 2 ? [turns[0], focus] : turns.slice(0, 2)
  if (!face || !moments?.length) return preview
  const supported = turns.filter(
    (t) =>
      t.key === 'smile' &&
      t.lane === 'face' &&
      moments.some(
        (m) =>
          m.lane === 'face' &&
          m.owner === face &&
          m.key === 'corner' &&
          m.direction === t.direction &&
          Math.abs(m.at_ms - t.at_ms) <= 1000,
      ),
  )
  for (let i = 0; i < preview.length; i++) {
    const current = preview[i]
    if (current === focus || current.key !== 'smile' || supported.includes(current)) continue
    const better = supported.find((t) => !preview.includes(t))
    if (better) preview[i] = better
  }
  return preview.sort((a, b) => turns.indexOf(a) - turns.indexOf(b))
}
