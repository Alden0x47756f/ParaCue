// Exercise only the isolated QA app with silent, project-provided Py-Feat fixtures.
const { openApp, root, scratch } = require('./window.cjs')
const { execFileSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

function fixture(file) {
  const ffmpeg = path.join(scratch, 'portable/EmotionScope/runtime/ffmpeg/ffmpeg.exe')
  const source = (name) => [
    '-loop',
    '1',
    '-framerate',
    '20',
    '-i',
    path.join(scratch, 'feat/feat/tests/data', name),
  ]
  // Target on left, then empty frame, then distractor at target's previous
  // position. Finally the target comes back on the other side.
  execFileSync(
    fs.existsSync(ffmpeg) ? ffmpeg : 'ffmpeg',
    [
      '-loglevel',
      'error',
      ...source('0-f1-su-ph.jpg'),
      ...source('0-f15-hao-ph.jpg'),
      '-filter_complex',
      '[0:v]scale=440:440,setsar=1,split[a][a2];[1:v]scale=440:440,setsar=1,split[b][b2];' +
        '[a][b]hstack[x];[b2][a2]hstack[y];' +
        "[x][y]overlay=enable='gte(t,3)',drawbox=c=black:t=fill:enable='between(t,3,4)'," +
        "drawbox=x=440:w=440:c=black:t=fill:enable='between(t,4,5.5)'," +
        "drawbox=x=0:w=440:c=black:t=fill:enable='gte(t,8.5)'",
      '-t',
      '12',
      '-an',
      '-c:v',
      'libx264',
      '-pix_fmt',
      'yuv420p',
      '-preset',
      'ultrafast',
      file,
    ],
    { windowsHide: true, timeout: 20000 },
  )
}

async function test() {
  const dir = fs.mkdtempSync(path.join(scratch, 'focus-'))
  const file = path.join(dir, '双人遮挡与换位.mp4')
  let qa
  try {
    fixture(file)
    qa = await openApp()
    const { page, rpc, importFile, shot, errors } = qa
    const btn = (name) => page.getByRole('button', { name, exact: true })
    const at = (t) =>
      page.waitForFunction((sec) => document.querySelector('video')?.currentTime > sec, t, { timeout: 35000 })
    await importFile(path.relative(root, file))
    await btn('更多选项').click()
    await page.getByLabel('视觉模型').selectOption('mediapipe')
    await btn('开始分析').click()
    await at(0.1)
    const choose = btn('点击画面选择跟踪对象')
    await choose.waitFor()
    async function pickLeft() {
      const rect = await choose.boundingBox()
      await choose.click({
        position: { x: rect.width / 2 - Math.min(rect.width, 2 * rect.height) / 4, y: rect.height / 2 },
      })
    }
    await pickLeft()
    const lock = btn('取消锁定跟踪对象')
    await lock.waitFor()
    await choose.waitFor({ state: 'hidden' })
    const [{ id, backend, name }] = await rpc('sessions', { limit: 1 })
    assert.equal(name, path.basename(file))
    assert.equal(backend.sface.backend, 'cpu')
    assert(!backend.sface.reason)
    await at(4.5)
    assert(await lock.isVisible())
    assert(!(await choose.isVisible()))
    await page.getByText('正在找回所选人脸', { exact: true }).waitFor()
    await at(6.3)
    await page.locator('.readout[data-detection="ok"]').waitFor()
    await shot('focus-recovered')
    const { data } = await rpc('events', { id, query: { topics: ['face.box'], limit: 1000 } })
    const visible = data.filter((r) => r.status === 'ok')
    const left = visible.filter((r) => r.start_ms < 3000)
    const right = visible.filter((r) => r.start_ms >= 5550)
    assert(left.length >= 5 && left.every((r) => r.data.xywh[0] < 0.5))
    assert(right.length >= 5 && right.every((r) => r.data.xywh[0] > 0.5))
    assert(!visible.some((r) => r.start_ms >= 3000 && r.start_ms < 5500))
    await lock.click()
    await lock.waitFor({ state: 'hidden' })
    await choose.waitFor()
    // Unlock a second time when only one person remains. Automatic single
    // tracking should resume without another manual click.
    await pickLeft()
    await lock.waitFor()
    await at(9.2)
    await page.locator('.readout[data-detection="unavailable"]').waitFor()
    await lock.click()
    await lock.waitFor({ state: 'hidden' })
    await page.locator('.readout[data-detection="ok"]').waitFor()
    assert(!(await choose.isVisible()))
    assert((await rpc('status', { id })).backend.sface === undefined)
    assert.deepEqual(errors, [])
    console.log(
      'Face choice, loss, distractor rejection, shifted return and unlock PASS',
      left.length,
      right.length,
    )
  } catch (error) {
    if (qa) await qa.shot('focus-error').catch(() => {})
    throw error
  } finally {
    if (qa) await qa.quit()
    if (fs.existsSync(file)) fs.unlinkSync(file)
    fs.rmdirSync(dir)
  }
}
test().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
