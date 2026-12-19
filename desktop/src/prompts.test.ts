import { expect, test } from 'vitest'
import { confirm, dismiss, open, prompts, save } from './prompts.svelte'

test('cancel never approves an action or replaces an existing dialog', async () => {
  const options = { title: '首次使用', okLabel: '开始测试', cancelLabel: '跳过' }
  const first = confirm('测试', options, true)
  expect(prompts.current?.kind).toBe('intro')
  expect(await open({ multiple: false })).toBeNull()
  dismiss()
  expect(await first).toBe(false)
  expect(prompts.current).toBeNull()
})

test('return one folder, multiple files or no save path on escape', async () => {
  const directory = open({ directory: true, multiple: false })
  if (prompts.current?.kind !== 'folder') throw Error('Missing folder picker')
  prompts.current.resolve(['D:\\样片'])
  expect(await directory).toBe('D:\\样片')
  const files = open({ multiple: true })
  const current = () => prompts.current
  const picker = current()
  if (picker?.kind !== 'open') throw Error('Missing media picker')
  picker.resolve(['D:\\one.mp4', 'D:\\two.wav'])
  expect(await files).toEqual(['D:\\one.mp4', 'D:\\two.wav'])
  const output = save({ defaultPath: 'data.jsonl', filters: [{ name: 'JSONL', extensions: ['jsonl'] }] })
  expect(current()?.kind).toBe('save')
  dismiss()
  expect(await output).toBeNull()
})
