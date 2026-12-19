// Headless local Svelte test. Never launch the user's app or invoke a model.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('@playwright/test')
const root = path.resolve(__dirname, '..')
const dest = path.resolve(root, '../.dev/adaptive')
const fixture = require('../../experiments/adaptive/results/voice-results.json').rows.find(
  (r) => r.key === 'video_0015-0021',
)
const mock = {
  baseline: fixture.scores.half,
  adjusted: fixture.scores.acoustic,
  voice_share: fixture.w,
  smile: fixture.smile,
  cue: true,
  visual: 'ok',
  track: 0,
  branches: Object.fromEntries(['V', 'A', 'T', 'AT'].map((k) => [k, fixture.scores[k]])),
}
const entry = `
import '@fontsource-variable/dm-sans'
import {mount} from 'svelte'
import Harness from './ContrastHarness.svelte'
import '../src/app.css'
import '../src/themes.css'
mount(Harness, {target:document.getElementById('app')})
`
async function test() {
  process.chdir(root)
  const { createServer } = await import('vite')
  const server = await createServer({
    root,
    configFile: path.join(root, 'vite.config.ts'),
    cacheDir: path.join(dest, 'vite'),
    plugins: [
      {
        name: 'qa-entry',
        resolveId(id) {
          if (id === '/e2e/contrast-demo.js')
            return path.join(root, 'e2e', 'contrast-demo.js').replace(/\\/g, '/')
        },
        load(id) {
          if (id.endsWith('/e2e/contrast-demo.js')) return entry
        },
      },
    ],
    server: { host: '127.0.0.1', port: 52138, strictPort: false, hmr: false },
    logLevel: 'error',
    appType: 'custom',
  })
  let browser
  try {
    server.middlewares.use('/test', (_req, res) => {
      res.setHeader('Content-Type', 'text/html;charset=utf-8')
      res.end(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><div id="app"></div><script type="module" src="/e2e/contrast-demo.js"></script></html>',
      )
    })
    await server.listen()
    const url = server.resolvedUrls.local[0]
    browser = await chromium.launch({ channel: 'chrome', headless: true })
    const page = await browser.newPage({
      viewport: { width: 1280, height: 800 },
      locale: 'zh-CN',
      reducedMotion: 'reduce',
    })
    const errors = []
    page.on('pageerror', (e) => {
      errors.push(e.message)
      console.error(e.stack)
    })
    page.on('console', (v) => {
      if (v.type() === 'error') console.log(v.text().slice(0, 230))
    })
    await page.route('**/*', (route) => {
      const target = route.request().url()
      return target.startsWith(url) ? route.continue() : route.abort()
    })
    await page.addInitScript((record) => {
      window.calls = []
      window.__TAURI_INTERNALS__ = {
        metadata: { currentWindow: { label: 'main' }, currentWebview: { label: 'main' } },
        convertFileSrc: (x) => x,
        transformCallback: () => 1,
        unregisterCallback: () => {},
        invoke: async (cmd, { method, params } = {}) => {
          if (cmd !== 'rpc' || method !== 'compare_segment') return
          window.calls.push(params)
          if (params.action === 'last') return window.saved || null
          if (params.action === 'cancel') return true
          if (window.mode === 'hold')
            return new Promise((resolve) => {
              window.release = () => resolve({ ...record, ...params })
            })
          if (window.mode === 'fail') throw { code: 'COMPARISON_FAILED', message: '本地模型不可用' }
          if (window.mode === 'missing')
            return {
              ...record,
              ...params,
              branches: { AT: record.branches.AT, A: record.branches.A, T: record.branches.T },
              visual: 'multiple',
              smile: null,
              voice_share: null,
              baseline: record.branches.AT,
              adjusted: record.branches.AT,
            }
          return (window.saved = { ...record, ...params })
        },
      }
    }, mock)
    await page.goto(url + 'test', { waitUntil: 'domcontentloaded' })
    const tools = page.locator('[aria-label="分析工具"]')
    await tools.waitFor({ timeout: 45000 })
    page.setDefaultTimeout(5000)
    const open = async () => {
      await tools.click()
      await page.locator('#analysis-tools button').filter({ hasText: '声画对照' }).click()
      await page.locator('dialog[open]').waitFor()
    }
    const dialog = page.locator('dialog[open]')
    const click = (name) => dialog.getByRole('button', { name, exact: true }).click()
    const runs = () => page.evaluate(() => window.calls.filter((c) => c.action === 'run').length)
    const closed = () => page.locator('dialog').waitFor({ state: 'detached' })
    const end = page.getByLabel('声画终点')
    const start = page.getByLabel('声画起点')
    const outcome = dialog.locator('.read strong')
    await open()
    assert.equal(await runs(), 0)
    assert.equal(await start.inputValue(), '00:05.600')
    assert.equal(await end.inputValue(), '00:10.600')
    await end.fill('00:05.701')
    assert.ok(await dialog.getByRole('button', { name: '分析选区' }).isDisabled())
    await end.fill('00:10.600')
    await click('分析选区')
    assert.equal(await outcome.innerText(), '正向')
    assert.match(await dialog.innerText(), /声文 50%/)
    await click('按语气加权')
    assert.equal(await outcome.innerText(), '负向')
    assert.match(await dialog.innerText(), /声文 72%/)
    await dialog.locator('summary').click()
    assert.equal(await dialog.locator('tbody tr').count(), 5)
    assert.equal(await runs(), 1)
    await dialog.screenshot({ path: path.join(dest, 'workbench.png') })
    await click('完成')
    await closed()
    await open()
    assert.equal(await outcome.innerText(), '负向')
    assert.equal(await runs(), 1)
    await click('完成')
    await closed()
    await page.evaluate(() => {
      window.studio.selection = [200, 3300]
      window.mode = 'hold'
    })
    await page.locator('#range-tools').evaluate((e) => e.showPopover())
    await page.locator('#range-tools button').filter({ hasText: '声画对照' }).click()
    assert.equal(await start.inputValue(), '00:00.200')
    assert.equal(await end.inputValue(), '00:03.300')
    await click('分析选区')
    await click('取消分析')
    await page.evaluate(() => {
      window.release()
      window.mode = 'fail'
    })
    await click('分析选区')
    await dialog.getByRole('alert').waitFor()
    assert.equal(await outcome.count(), 0)
    await page.evaluate(() => {
      window.mode = 'missing'
    })
    await click('分析选区')
    assert.match(await dialog.innerText(), /多人画面，未选定主脸/)
    assert.equal(await dialog.locator('.bar').count(), 0)
    await click('完成')
    await closed()
    await open()
    await dialog.locator('button.previous').click()
    assert.equal(await start.inputValue(), '00:05.600')
    await end.fill('00:11.600')
    await page.evaluate(() => {
      window.mode = 'hold'
    })
    await click('分析选区')
    await page.keyboard.press('Escape')
    await closed()
    const calls = await page.evaluate(() => window.calls)
    for (const cmd of calls.filter((c) => c.action === 'cancel')) {
      assert.ok(calls.some((c) => c.action === 'run' && c.ticket === cmd.ticket))
    }
    assert.equal(calls.filter((c) => c.action === 'cancel').length, 2)
    await page.evaluate(() => {
      window.release()
      window.studio.caps = { ...window.studio.caps, local_contrast: false }
    })
    await tools.click()
    assert.equal(
      await page
        .locator('#analysis-tools button,#range-tools button')
        .filter({ hasText: '声画对照' })
        .count(),
      0,
    )
    assert.deepEqual(errors, [])
    console.log(
      'PASS menu, selection, limits, default/override, reuse, fallback, cancel, discard stale output, errors and hidden option',
    )
  } finally {
    if (browser) await browser.close()
    await server.close()
  }
}
test().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
