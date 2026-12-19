import { expect, test } from 'vitest'
import { expressionKeys, pointAt, rankScores, stackPoints, type ExpressionBin } from './expressionChart'

const happy = [0, 1, 0, 0, 0, 0, 0]
const neutral = [1, 0, 0, 0, 0, 0, 0]

test('time-filtered samples cross warm-up once but never bridge re-clustered shots', () => {
  const rows: ExpressionBin[] = [
    [0, 100, neutral, 'f1', false, 0, false],
    [100, 200, [0.8, 0.2, 0, 0, 0, 0, 0], 'f1', true, 0, true],
    [200, 300, happy, 'f1', true, 1, false],
  ]
  const points = stackPoints(rows, true)
  expect(points.map((p) => p.start)).toEqual([true, false, true])
  expect(points[1].estimated).toBe(true)
  expect(points[1].values).toEqual(rows[1][2])
})

test('score order matches the projection, rounded percentages always total 100', () => {
  expect(expressionKeys).toEqual(['neutral', 'happy', 'surprise', 'sad', 'angry', 'fear', 'disgust'])
  for (const row of [happy, [1, 2, 3, 4, 5, 6, 7], [0.33, 0.33, 0.33, 0, 0, 0, 0], Array(7).fill(1)]) {
    const ranks = rankScores(row)
    expect(ranks.reduce((sum, item) => sum + item.percent, 0)).toBe(100)
    expect(ranks[0].key).toBe(expressionKeys[row.indexOf(Math.max(...row))])
    expect(ranks.every((r, i) => i === 0 || ranks[i - 1].percent >= r.percent)).toBe(true)
  }
})

test('only contiguous samples on one track may be connected or smoothed', () => {
  const bins: ExpressionBin[] = [
    [0, 100, neutral, 'f1'],
    [100, 200, happy, 'f1'],
    [200, 300, neutral, 'f2'],
    [300, 400, null],
    [400, 500, happy, 'f2'],
    [700, 800, neutral, 'f2'],
  ]
  const stack = stackPoints(bins, true)
  expect(stack.map((r) => r.start)).toEqual([true, false, true, true, true])
  expect(stack.map((r) => r.heights.at(-1))).toEqual([1, 1, 1, 1, 1])
  expect(pointAt(stack, 100)?.values[1]).toBeCloseTo(0.36)
  expect(pointAt(stack, 200)?.values).toEqual(neutral)
  expect(pointAt(stack, 300)).toBeUndefined()
  expect(pointAt(stack, 400)?.values).toEqual(happy)
  expect(pointAt(stack, 650)).toBeUndefined()
  expect(pointAt(stack, 800)).toBeUndefined()
  expect(pointAt(stackPoints(bins, false), 167)?.top).toBe(1)
  expect(happy[1]).toBe(1)
})

test('incomplete and invalid observations do not invent expressions', () => {
  for (const row of [[], [1, 2], Array(7).fill(0), [-1, ...happy.slice(1)], [NaN, ...happy.slice(1)]]) {
    expect(rankScores(row)).toEqual([])
    expect(stackPoints([[0, 1, row]], false)).toEqual([])
  }
  expect(pointAt([], 0)).toBeUndefined()
})

test('switching to Conv16 starts a fresh curve and hides the unused surprise slot', () => {
  const bins: ExpressionBin[] = [
    [600, 700, [0, 0, 1, 0, 0, 0, 0], 'f1'],
    [700, 800, [0.49, 0, 0, 0.51, 0, 0, 0], 'f1', true],
    [800, 900, happy, 'f1', true],
    [900, 1000, neutral, 'f1'],
  ]
  const points = stackPoints(bins, true)
  expect(points.map((p) => p.start)).toEqual([true, true, false, true])
  expect(points[1].values).toEqual(bins[1][2])
  expect(points[3].values).toEqual(neutral)
  const ranked = rankScores(points[1].values, points[1].temporal)
  expect(ranked).toHaveLength(6)
  expect(ranked.map((r) => r.key)).not.toContain('surprise')
  expect(ranked[0]).toMatchObject({ key: 'sad', percent: 51 })
  expect(rankScores(points[0].values)[0]).toMatchObject({ key: 'surprise', percent: 100 })
})
