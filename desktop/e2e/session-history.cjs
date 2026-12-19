// Desktop integration: isolated QA root, real discussion audio, loopback transport only.
const { openApp, wait, scratch } = require('./window.cjs')
const { studyPage } = require('./study-page.cjs')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const http = require('node:http')
const path = require('node:path')
const qa = path.join(scratch, 'work-qa016')
const input = path.join(scratch, 'llm-eval015', 'discussion.mkv')
const long = process.env.EMOTIONSCOPE_TEST_INTERVAL === '10'
const seconds = long ? 10 : 5
const endMs = long ? 35000 : 17000
const marks = [0, 2, 3].map((i) => i * seconds * 1000)
async function main() {
  assert.equal(process.env.EMOTIONSCOPE_QA_EXE, path.join(qa, 'EmotionScope.exe'))
  const tmp = fs.mkdtempSync(path.join(scratch, 'session-fixture-'))
  const file = path.join(tmp, '真实讨论.mkv')
  fs.copyFileSync(input, file)
  let peak = 0,
    active = 0,
    globals = 0,
    manual = 0,
    parts = [],
    slot,
    session,
    asset
  const server = http.createServer(async (req, res) => {
    let raw = ''
    for await (const chunk of req) raw += chunk
    const body = JSON.parse(raw)
    const points = JSON.parse(body.messages.at(-1).content)
    assert(!raw.includes('真实讨论') && !raw.includes('face.mesh') && !raw.includes('asset_id'))
    assert(!req.headers.authorization)
    const global = body.messages[0].content.includes('这是整体核对')
    if (global) {
      globals++
      assert.equal(active, 0)
      assert.equal(points.length, marks.length)
      assert.deepEqual(
        points.map((x) => x.from_ms),
        marks,
      )
      assert(points.some((p) => p.speech?.length && p.previous))
    } else if (body.messages[0].content.includes('只解释当前窗口')) {
      parts.push(points[0])
      active++
      peak = Math.max(peak, active)
      await wait(points[0].from_ms === 0 ? 2100 : 650)
      active--
    } else {
      manual++
      assert(points.some((p) => p.speech?.length))
    }
    const content = JSON.stringify({
      summary: global ? '整体核对测试结果' : manual ? '选区概览测试结果' : '时间窗 ' + points[0].from_ms,
      moments: [{ id: points[0].id, observation: '接口回放验证', interpretation: '待核实' }],
    })
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ choices: [{ message: { content } }] }))
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  let app = await openApp()
  const btn = (name) => app.page.getByRole('button', { name, exact: true }).first()
  const inputFor = (name) => app.page.getByLabel(name, { exact: true }).first()
  const latest = async () => (await app.rpc('sessions', { limit: 1 }))[0]
  const seek = async (ms) => {
    await app.page
      .locator('.controls input[type=range],.player input[type=range]')
      .first()
      .evaluate((el, ms) => {
        el.value = String(ms)
        el.dispatchEvent(new Event('input', { bubbles: true }))
        el.dispatchEvent(new Event('change', { bubbles: true }))
      }, ms)
    await wait(320)
  }
  const shot = async (name) => app.shot((long ? 'history017-10s-' : 'history017-') + name)
  try {
    const initial = await app.rpc('cloud', { action: 'profiles' })
    assert.deepEqual(initial.profiles, {})
    const profile = {
      base_url: 'http://127.0.0.1:' + server.address().port + '/v1',
      model: 'loopback',
      protocol: 'openai',
      slot: 'custom-' + crypto.randomUUID(),
      label: '本机测试',
    }
    await app.rpc('cloud', { action: 'save', profile })
    slot = profile.slot
    await app.rpc('configure', {
      changes: {
        history: true,
        save_transcript: true,
        enable_transcript: true,
        vision: 'pyfeat',
        gpu_batch: 32,
      },
    })
    await app.quit()
    app = await openApp()
    await app.importFile(file)
    assert.equal(await btn('后台分析').count(), 0)
    await inputFor('分段情绪分析').check()
    await inputFor('分段间隔').selectOption({ label: '每 ' + seconds + ' 秒' })
    if (long) await app.page.getByLabel('人脸分析', { exact: false }).first().selectOption('multi')
    await btn('本地保存').click()
    assert(await inputFor('将字幕写入会话记录').isChecked())
    assert(await inputFor('保存原片副本以便回看').isChecked())
    await btn('更多选项').click()
    await inputFor('结束时间').fill(long ? '00:35.000' : '00:17.000')
    await shot('setup')
    await btn('开始分析').click()
    await btn('开启并分析').waitFor()
    assert.equal(parts.length, 0)
    await shot('confirm')
    await btn('开启并分析').click()
    await btn('静音').click()
    await app.page.waitForFunction(() => document.querySelector('video')?.currentTime >= 2, null, {
      timeout: 120000,
    })
    await shot('two')
    const twoAxis = Number(await app.page.locator('.timeline').getAttribute('data-to'))
    console.log('axis at two seconds', twoAxis)
    assert(twoAxis > 1400 && twoAxis < 3600)
    await app.page.waitForFunction((s) => document.querySelector('video')?.currentTime >= s + 0.2, seconds, {
      timeout: 30000,
    })
    await btn('暂停播放').click()
    const before = await latest()
    session = before.id
    console.log('first interval', before.progress_ms, before.ready_ms, before.model_run?.state)
    assert.equal(before.request.mode, 'live')
    assert.equal(before.request.follow_player, true)
    await seek(marks[1])
    await btn('播放').click()
    await app.page.waitForFunction((ms) => document.querySelector('video')?.currentTime * 1000 >= ms, marks[2], {
      timeout: 30000,
    })
    await btn('暂停播放').click()
    await btn('转写').click()
    await app.page.locator('.entry').first().waitFor({ timeout: 30000 })
    await wait(650)
    await shot('ranges')
    const paused = await latest()
    await wait(600)
    assert.equal((await latest()).progress_ms, paused.progress_ms)
    assert.equal(paused.status, 'running')
    assert(!parts.some((part) => part.from_ms === seconds * 1000))
    await btn('播放').click()
    for (let i = 0; i < 180; i++) {
      const s = await latest()
      if (s.status === 'failed' || s.model_run?.state === 'failed')
        throw Error(JSON.stringify([s.error, s.model_run]))
      if (s.model_run?.state === 'completed') break
      await wait(500)
    }
    const info = await latest()
    console.log(
      'session',
      info.status,
      info.segment_id,
      info.model_run,
      'peak',
      peak,
      'received',
      parts.map((p) => [p.from_ms, p.speech?.length]),
    )
    assert.equal(info.status, 'completed')
    assert.equal(info.segment_id, 1)
    assert.equal(info.played_segments[1][0], marks[1])
    assert.equal(info.model_run.state, 'completed')
    assert.equal(info.model_run.interval, seconds)
    assert.deepEqual(parts.map((p) => p.from_ms).sort((a,b) => a-b), marks)
    assert(parts.some((p) => p.speech?.length))
    assert.equal(globals, 1)
    await seek(2500)
    await btn('分析工具').click()
    await btn('大模型情绪分析').click()
    await app.page.getByText('整体核对测试结果', { exact: true }).waitFor()
    await shot('intervals')
    await btn('片段概览').click()
    await app.page.getByText(/将发送 \d+ 条完整台词/).waitFor()
    await shot('overview')
    await btn('发送并分析').click()
    await app.page.getByText('选区概览测试结果', { exact: true }).waitFor()
    await btn('完成').click()
    await app.page.locator('dialog').waitFor({ state: 'detached' })
    await btn('分析工具').click()
    await btn('行为对照').click()
    await inputFor('观察起点').fill('00:00.000')
    await inputFor('观察终点').fill('00:05.000')
    await btn('分析行为线索').click()
    await wait(380)
    if (await inputFor('行为分析人脸').isVisible()) {
      await inputFor('行为分析人脸').selectOption({ index: 1 })
      await btn('分析行为线索').click()
    }
    await btn('完成').waitFor()
    await shot('behavior')
    await btn('完成').click()
    const study = studyPage(app.page)
    await study.open()
    await study.review()
    await inputFor('复核陈述').waitFor()
    const preview = await study.preview()
    assert(preview.records.A.text && preview.windows)
    assert.equal(manual, 1, 'Preview must not trigger another request')
    await shot('study')
    await study.back()
    await app.page.locator('.scrub').click({ button: 'right' })
    await app.page.locator('.marker-menu:popover-open button').click()
    await btn('保存标记').click()
    await btn('返回工作台').click()
    const saved = await latest()
    console.log('watched', saved.playback)
    assert.equal(saved.playback.ranges.length, 2)
    assert(saved.playback.ranges[0][1] < seconds * 1000 + 1800 && saved.playback.ranges[1][0] === marks[1])
    asset = await app.rpc('asset', { asset_id: saved.asset_id })
    assert(asset.archived && asset.path.startsWith(path.join(qa, 'data', 'library') + path.sep))
    assert.deepEqual(fs.readFileSync(file), fs.readFileSync(asset.path))
    assert.deepEqual(app.errors, [])
    await app.quit()
    fs.unlinkSync(file)
    app = await openApp()
    await app.page.locator('.row-open').first().click()
    await btn('转写').click()
    await app.page.locator('.entry').first().waitFor()
    await app.page.waitForFunction(() => document.querySelector('video')?.readyState >= 2)
    await shot('reopen')
    const restored = await latest()
    assert.equal(restored.id, session)
    assert.deepEqual(saved.playback, restored.playback)
    assert((await app.rpc('events', { id: session, query: { topics: ['user.marker'] } })).data.length === 1)
    const axis = Number(await app.page.locator('.timeline').getAttribute('data-to'))
    assert.equal(axis, endMs)
    assert.equal(await btn('切换时间轴范围').count(), 0)
    await wait(300)
    await shot('full')
    const reopenedStudy = studyPage(app.page)
    await reopenedStudy.open()
    await reopenedStudy.review()
    await reopenedStudy.restore()
    assert.deepEqual(JSON.parse(await reopenedStudy.model.locator('pre').textContent()), preview)
    await reopenedStudy.back()
    await btn('分析工具').click()
    await btn('大模型情绪分析').click()
    await app.page.getByText('整体核对测试结果', { exact: true }).waitFor()
    await btn('片段概览').click()
    await app.page.getByText('选区概览测试结果', { exact: true }).waitFor()
    await btn('完成').click()
    await btn('分析工具').click()
    await btn('行为对照').click()
    await btn('完成').waitFor()
    await btn('完成').click()
    assert.equal(manual, 1)
    assert.equal(globals, 1)
    assert.deepEqual(app.errors, [])
    await btn('返回工作台').click()
    await app.rpc('delete', { id: session })
    assert(!fs.existsSync(asset.path))
    console.log('reopen, missing original, captions, timeline, reports, cleanup PASS')
  } catch (e) {
    await shot('error').catch(() => {})
    console.log(
      (
        await app.page
          .locator('body')
          .innerText()
          .catch(() => '')
      ).slice(-580),
    )
    throw e
  } finally {
    if (slot) await app.rpc('cloud', { action: 'remove', slot }).catch(() => {})
    await app.quit().catch(() => {})
    server.close()
    if (fs.existsSync(file)) fs.unlinkSync(file)
    fs.rmdirSync(tmp)
  }
}
main().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
