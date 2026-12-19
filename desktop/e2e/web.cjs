// Opt-in network test with a public MP4 sample. No user media or credentials.
const { openApp, wait } = require('./window.cjs')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const url = 'https://raw.githubusercontent.com/mediaelement/mediaelement-files/master/big_buck_bunny.mp4'
async function test() {
  if (process.env.ES_TEST_WEB !== '1') throw Error('Set ES_TEST_WEB=1 to use the public sample')
  const { page, quit, rpc, errors, shot } = await openApp()
  try {
    await page.waitForFunction(() => document.querySelector('.welcome button:not(:disabled)'), null, {
      polling: 150,
      timeout: 35000,
    })
    const btn = (name) => page.getByRole('button', { name, exact: true })
    const expected = await rpc('settings')
    assert.equal(expected.network, 'local_only')
    const code = (params) =>
      page.evaluate(
        (params) =>
          window.__TAURI_INTERNALS__.invoke('rpc', { method: 'web', params }).then(
            () => null,
            (e) => e.code,
          ),
        params,
      )
    assert.equal(await code({ url, consent: true }), 'NETWORK_DISABLED')
    assert.equal(await code({ url, consent: false, once: true }), 'CONSENT_REQUIRED')
    await btn('网页视频').click()
    const setup = async () => {
      await page.getByLabel('网页地址').fill(url)
      assert(await btn('获取视频').isEnabled())
      assert.equal(await page.locator('dialog input[type=checkbox]').count(), 0)
      await btn('获取视频').click()
    }
    await setup()
    await btn('取消获取').waitFor()
    await page.keyboard.press('Escape')
    await page.locator('dialog').waitFor({ state: 'detached' })
    await wait(950)
    console.log('single grant and cancellation PASS')
    await btn('网页视频').click()
    await setup()
    for (let i = 0; i < 125; i++) {
      if (await page.getByText('分析设置', { exact: true }).isVisible()) break
      if (await page.locator('dialog .risk,dialog [role=alert]').count()) {
        throw Error('web ' + (await page.locator('dialog').innerText()))
      }
      await wait(500)
    }
    await page.getByText('分析设置', { exact: true }).waitFor({ timeout: 3000 })
    await shot('web')
    assert(await page.getByLabel('退出后保留网页素材').isChecked())
    await btn('更多选项').click()
    await page.getByLabel('结束时间').fill('00:01.200')
    await page.getByLabel('视觉模型').selectOption('mediapipe')
    await btn('开始分析').click()
    await page.getByText('已完成', { exact: true }).first().waitFor({ timeout: 40000 })
    const item = (await rpc('sessions', { limit: 1 }))[0]
    const asset = await rpc('asset', { asset_id: item.asset_id })
    assert.equal(asset.origin, 'web')
    assert.equal(asset.status, 'ready')
    assert(asset.path && fs.existsSync(asset.path))
    assert(asset.channels.includes('audio') && asset.channels.includes('visual'))
    await btn('静音').click()
    await btn('播放').click()
    await page.waitForFunction(() => document.querySelector('video')?.currentTime > 1.4)
    await btn('暂停播放').click()
    assert.equal(await page.getByText('原始素材不可用').count(), 0)
    await shot('web-replay')
    assert.equal((await rpc('settings')).network, 'local_only')
    const cache = path.join(path.dirname(process.env.EMOTIONSCOPE_QA_EXE), 'data/cache')
    assert(fs.existsSync(path.join(cache, item.asset_id)))
    assert.deepEqual(errors, [])
    console.log(
      'web PASS bytes',
      asset.size_bytes,
      'length',
      asset.duration_ms,
      'analyzed',
      item.progress_ms,
      'replay ready',
    )
  } catch (e) {
    console.error((await page.locator('body').innerText()).slice(-440))
    throw e
  } finally {
    await quit()
  }
  const reopened = await openApp()
  try {
    const p = reopened.page
    const click = (name) => p.getByRole('button', { name, exact: true }).click()
    await p.locator('.row-open').first().click()
    await p.waitForFunction(() => document.querySelector('video')?.readyState >= 2)
    await click('重新分析')
    await p.getByLabel('退出后保留网页素材').uncheck()
    await click('开始分析')
    await click('静音')
    await p.getByText('已完成', { exact: true }).first().waitFor({ timeout: 50000 })
    await click('播放')
    await p.waitForFunction(() => document.querySelector('video')?.currentTime > 2)
    await click('暂停播放')
    assert.equal(await p.locator('.viewport .fallback').count(), 0)
    assert.deepEqual(reopened.errors, [])
    console.log('Web history after restart and synchronous replay without retention PASS')
  } finally {
    await reopened.quit()
  }
}
test().catch((e) => {
  console.error(e.message || e.code)
  process.exitCode = 1
})
