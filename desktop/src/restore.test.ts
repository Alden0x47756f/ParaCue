import { expect, it, vi } from 'vitest'
import { Studio } from './studio.svelte'
import { rpc, type Session } from './api'

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  rpc: vi.fn(),
  host: vi.fn(async () => null),
}))

const job = (id: string) =>
  ({ id, status: 'completed', request: { mode: 'batch', source: { kind: 'asset' } } }) as Session
const summary = (name: string, stamp = 1) => ({
  kind: 'interval',
  stamp,
  body: { from_ms: 0, to_ms: 5000, summary: name },
})

it('A 的测谎模式仍在恢复时切到 B，整体和分段结果各自独立', async () => {
  const s = new Studio()
  s.item = job('a')
  let finish!: (value: unknown[]) => void
  const wait = new Promise<unknown[]>((resolve) => (finish = resolve))
  const grant = vi.mocked(rpc)
  grant.mockReset()
  grant
    .mockResolvedValueOnce([
      {
        kind: 'study',
        stamp: 0,
        body: { target: { id: 'a', segment: 0 }, choice: { answer: 'a' }, preview: { faces: [] } },
      },
      summary('旧'),
      { kind: 'global', stamp: 2, body: { summary: '另一个会话' } },
    ])
    .mockReturnValueOnce(wait)
    .mockResolvedValueOnce([summary('新')])
  const first = s.loadReports('a')
  await Promise.resolve()
  expect(grant).toHaveBeenCalledTimes(2)
  s.clear()
  s.item = job('b')
  await s.loadReports('b')
  finish([])
  await first
  expect(s.parts.map((p) => p.summary)).toEqual(['新'])
  expect(s.global).toBeUndefined()
  expect(s.study).toBeUndefined()
  grant.mockResolvedValueOnce([])
  await s.loadReports('b')
  expect(grant).toHaveBeenLastCalledWith('cloud', { id: 'b', after: 1, action: 'results' })
})
it('关掉原会话再打开同一条记录时也隔离旧请求', async () => {
  const s = new Studio()
  let finish!: (value: unknown[]) => void
  const pending = new Promise<unknown[]>((resolve) => (finish = resolve))
  vi.mocked(rpc).mockReturnValueOnce(pending)
  s.item = job('a')
  const first = s.loadReports('a')
  s.clear()
  s.item = job('a')
  finish([summary('旧')])
  await first
  expect(s.parts).toEqual([])
})
