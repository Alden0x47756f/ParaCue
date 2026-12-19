// Reproduce an older session with temporary transcripts. No audio generation, no model endpoint.
const { openApp, wait, scratch } = require('./window.cjs')
const { studyPage } = require('./study-page.cjs')
const assert = require('node:assert/strict')
const path = require('node:path')
const file = path.join(scratch, 'llm-eval015', 'discussion.mkv')
const qa = path.join(scratch, 'work-qa016')
async function main() {
  assert.equal(process.env.EMOTIONSCOPE_QA_EXE, path.join(qa, 'EmotionScope.exe'))
  let app = await openApp()
  const button = (name) => app.page.getByRole('button', { name, exact: true }).first()
  async function reopen() {
    assert.deepEqual(app.errors, [])
    await app.quit()
    app = await openApp()
    await app.page.locator('.row-open').first().click()
  }
  try {
    const asset = await app.rpc('import', { path: file })
    const request = {
      source: { kind: 'asset', asset_id: asset.asset_id },
      channels: ['audio'],
      modules: ['audio.prosody', 'audio.vad', 'speech.text'],
      mode: 'live',
      follow_player: true,
      range: { from_ms: 0, to_ms: 17000 },
      retention: { signals: true, media: true, transcript: false },
    }
    const { id } = await app.rpc('create', { request })
    await app.rpc('control', { id, segment: 0, command: { action: 'clock', at_ms: 17000 } })
    const events = async (topic) =>
      (await app.rpc('events', { id, query: { topics: [topic], limit: 1000 } })).data
    const status = () => app.rpc('status', { id })
    for (let i = 0; i < 240; i++) {
      const info = await status()
      if (info.status === 'failed') throw Error(JSON.stringify(info.error))
      if (info.status === 'completed') break
      await wait(250)
    }
    assert.equal((await status()).status, 'completed')
    const n = (await events('speech.text')).length
    assert(n > 0)
    const prior = await events('audio.prosody')
    assert(prior.length > 0)
    await reopen()
    assert.equal((await events('speech.text')).length, 0)
    const study = studyPage(app.page)
    await study.open()
    await study.review()
    await button('本地补转写').waitFor()
    await button('手动录入原话').waitFor()
    await app.shot('history017-legacy')
    const start = Date.now()
    await button('本地补转写').click()
    for (let i = 0; i < 240; i++) {
      const info = await status()
      if (info.repair_error) throw Error(info.repair_error)
      if (!info.repairing && info.repair_progress === 1) break
      await wait(250)
    }
    const elapsed = Date.now() - start
    const captions = await events('speech.text')
    assert(
      captions.length > 0,
      JSON.stringify([id, (await status()).repair_error, (await status()).repair_progress]),
    )
    assert.deepEqual(prior, await events('audio.prosody'))
    await app.page.getByLabel('复核陈述', { exact: true }).waitFor({ timeout: 12000 })
    await app.shot('history017-repaired')
    await study.back()
    await reopen()
    await button('转写').click()
    await app.page.locator('.entry').first().waitFor()
    assert.deepEqual(captions, await events('speech.text'))
    assert.deepEqual(prior, await events('audio.prosody'))
    assert.equal((await status()).request.retention.transcript, true)
    await app.shot('history017-restored')
    await button('返回工作台').click()
    await app.rpc('delete', { id })
    assert.deepEqual(app.errors, [])
    console.log('legacy repair PASS', {
      before: n,
      afterRestart: 0,
      recovered: captions.length,
      unchangedProsody: prior.length,
      elapsed,
    })
  } catch (e) {
    await app.shot('history017-repair-error').catch(() => {})
    console.error(
      (
        await app.page
          .locator('body')
          .innerText()
          .catch(() => '')
      ).slice(-460),
    )
    throw e
  } finally {
    await app.quit()
  }
}
main().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
