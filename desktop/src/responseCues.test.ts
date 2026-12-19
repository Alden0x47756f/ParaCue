import { describe, expect, it } from 'vitest'
import { nearestCue, perspectiveOf, responseCues, responseRows, type Episode, type Lane } from './responses'

function turn(at_ms: number, lane: Lane = 'face', key = 'smile', label = '笑容减弱') {
  return { at_ms, lane, key, label, direction: -1, start_ms: at_ms - 1000, end_ms: at_ms + 1000 }
}

function episode(patch: Partial<Episode> = {}): Episode {
  return {
    id: 'reply',
    segment_id: 3,
    face: 'f1',
    speaker_id: 's4',
    status: 'steady',
    pair_status: 'candidate',
    question_ms: 2000,
    question_end_ms: 4000,
    answer_end_ms: 9000,
    from_ms: 0,
    to_ms: 12000,
    ...patch,
  } as Episode
}

function other(patch: Partial<Episode> = {}) {
  const view = episode({ face: 'f6', ...patch })
  return { face: 'f6', episode: view, changed: false, at_ms: 4100, title: '可见画面' }
}

describe('片段内转折列表', () => {
  it('按转折时刻排序，保留不同人、部位和时间，声音只随发言人出现一次', () => {
    const voice = turn(3700, 'voice', 'pitch', '音高下移')
    const smile = turn(4500)
    const arm = turn(4500, 'body', 'arm', '手臂移动放缓')
    const alt = other({ transitions: [arm, smile, voice] })
    const row = episode({ transitions: [smile, voice, turn(6500)], others: [alt] })
    const before = structuredClone(row)
    const cues = responseCues([row])
    expect(cues.map((t) => [t.at_ms, t.owner, t.label])).toEqual([
      [3700, 's4', '音高下移'],
      [4500, 'f1', '笑容减弱'],
      [4500, 'f6', '手臂移动放缓'],
      [4500, 'f6', '笑容减弱'],
      [6500, 'f1', '笑容减弱'],
    ])
    expect(perspectiveOf(cues[3].row, cues[3].perspective)).toBe(alt.episode)
    expect(cues[0].perspective).toBeUndefined()
    expect(responseCues([row], false).map((t) => t.owner)).toEqual(['s4', 'f1', 'f1'])
    expect(responseRows([row], 'change')).toEqual([])
    expect(row).toEqual(before)
  })

  it('相邻记录的同一转折指向本轮主体，重复标注和视角切换不多计', () => {
    const t = turn(5700)
    const tail = episode({ id: 'prior', answer_end_ms: 5100, transitions: [t] })
    const alternate = episode({ transitions: [t, { ...t, label: '另一标题' }] })
    const core = episode({ face: 'f6', others: [{ ...other(), face: 'f1', episode: alternate }] })
    for (const rows of [
      [tail, core],
      [core, tail],
    ]) {
      const cues = responseCues(rows)
      expect(cues).toHaveLength(1)
      expect(cues[0]).toMatchObject({ row: core, owner: 'f1', perspective: 'f1', at_ms: 5700 })
    }
  })

  it('不混合不同发言人和连续段，定位只找本段最近转折', () => {
    const voice = turn(5100, 'voice', 'energy', '音量减小')
    const cues = responseCues([
      episode({ transitions: [voice, turn(8500)] }),
      episode({ id: 'two', speaker_id: 's5', transitions: [voice] }),
      episode({ segment_id: 4, transitions: [voice] }),
    ])
    expect(cues.map((t) => t.owner)).toEqual(['s4', 's5', 's4', 'f1'])
    expect(nearestCue(cues, 3, 8200)?.at_ms).toBe(8500)
    expect(nearestCue(cues, 4, 8200)?.at_ms).toBe(5100)
    expect(nearestCue(cues, 5, 5100)).toBeUndefined()
  })

  it('旧记录没有转折时不从标题猜测，剔除越界时刻和不匹配的视角', () => {
    const transitions = [turn(5000)]
    const row = episode({
      transitions: [turn(-1), turn(12000)],
      others: [
        other({ transitions, id: 'another' }),
        other({ transitions, segment_id: 4 }),
        other({ transitions, face: 'f8' }),
      ],
    })
    expect(responseCues([episode({ title: '笑容减弱' }), row])).toEqual([])
  })
})
