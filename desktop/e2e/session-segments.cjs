// Drive the old player-clock API so the current UI opens a real multi-segment record.
const { openApp, wait, scratch } = require('./window.cjs')
const assert = require('node:assert/strict')
const path = require('node:path')
async function main() {
  assert.equal(process.env.EMOTIONSCOPE_QA_EXE, path.join(scratch, 'work-qa016', 'EmotionScope.exe'))
  let app = await openApp()
  try {
    const { asset_id } = await app.rpc('import', {
      path: path.join(scratch, 'llm-eval015', 'discussion.mkv'),
    })
    const { id } = await app.rpc('create', {
      request: {
        source: { kind: 'asset', asset_id },
        channels: ['audio'],
        modules: ['audio.prosody', 'audio.vad'],
        mode: 'live',
        follow_player: true,
        retention: { signals: true, media: true, transcript: true },
      },
    })
    const until = async (predicate) => {
      let info
      for (let i = 0; i < 240; i++) {
        info = await app.rpc('status', { id })
        if (info.status === 'failed') throw Error(JSON.stringify(info.error))
        if (predicate(info)) return info
        await wait(60)
      }
      throw Error(JSON.stringify([info.status, info.segment_id, info.progress_ms]))
    }
    const control = (action, at_ms) => app.rpc('control', { id, command: { action, at_ms } })
    await until((info) => info.status === 'running')
    await control('clock', 4500)
    await until((info) => info.progress_ms >= 4200)
    await control('seek', 10000)
    await until((info) => info.segment_id === 1 && info.status === 'running')
    await control('clock', 14600)
    await until((info) => info.progress_ms >= 14300)
    await control('seek', 2100)
    await until((info) => info.segment_id === 2 && info.status === 'running')
    await control('clock', 3000)
    await until((info) => info.progress_ms >= 2700)
    await control('finish')
    await until((info) => info.status === 'completed')
    await app.rpc('marker',{id,marker:{segment_id:1,at_ms:11500,label:'后一段'}})
    await app.rpc('marker',{id,marker:{segment_id:0,at_ms:2500,label:'更早的记录'}})
    await app.quit()
    app = await openApp()
    const { page, rpc, shot, errors } = app
    await page.locator('.row-open').first().click()
    const picker = page.getByLabel('连续段', { exact: true })
    await picker.waitFor()
    const spans = await page.evaluate(async (id) => {
      const response = await window.__TAURI_INTERNALS__.invoke('rpc', {
        method: 'overview',
        params: {
          id,
          view: { begin: 0, end: 17500, metric: 'happy', au: 'AU12', segment: null, pixels: 900 },
        },
      })
      return response.segments
    }, id)
    const low = Math.min(...Object.values(spans).map((p) => p[0]))
    const high = Math.max(...Object.values(spans).map((p) => p[1]))
    assert(high >= 14300 && high <= 15500)
    const axis = async (range) =>
      page.waitForFunction(([a, b]) => {
        const t = document.querySelector('.timeline')
        return Number(t.dataset.from) === a && Number(t.dataset.to) === b
      }, range)
    assert.equal(await picker.inputValue(), '-1')
    await axis([low, high])
    await shot('history017-combined')
    for (const mark of ['后一段','更早的记录']) {
      await page.locator('.open-moment').filter({hasText:mark}).click()
      await page.locator('.detail').waitFor()
      assert.equal(await picker.inputValue(),'-1')
      await axis([low,high])
      await page.getByRole('button',{name:'返回列表',exact:true}).click()
    }
    await picker.selectOption('1')
    await axis(spans[1])
    await shot('history017-selected')
    await picker.selectOption('0')
    await axis(spans[0])
    await picker.selectOption('-1')
    await axis([low, high])
    await page.getByRole('button', { name: '返回工作台', exact: true }).click()
    await rpc('delete', { id })
    assert.deepEqual(errors, [])
    console.log('old seek segments PASS', spans)
  } catch (e) {
    await app.shot('history017-segments-error').catch(() => {})
    throw e
  } finally {
    await app.quit()
  }
}
main().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
