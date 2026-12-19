const { openApp, root, scratch } = require('./window.cjs')
const { execFileSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

;(async () => {
  const dir = fs.mkdtempSync(path.join(scratch, 'playback-'))
  const file = path.join(dir, '访谈与转场.mp4')
  const ffmpeg = path.join(scratch, 'portable/EmotionScope/runtime/ffmpeg/ffmpeg.exe')
  execFileSync(
    ffmpeg,
    [
      '-loglevel',
      'error',
      '-stream_loop',
      '1',
      '-i',
      path.join(scratch, 'samples/中文 访谈样片.mp4'),
      '-vf',
      "trim=end=7.6,drawbox=color=black:t=fill:enable='between(t,2.4,3.5)'",
      '-c:v',
      'libx264',
      '-pix_fmt',
      'yuv420p',
      '-c:a',
      'copy',
      file,
    ],
    { windowsHide: true },
  )
  const { page, shot, quit, errors, importFile } = await openApp()
  const button = (name) => page.getByRole('button', { name, exact: true })
  try {
    await importFile(path.relative(root, file))
    assert.equal(await button('同步观看').count(), 0)
    assert.equal(await button('后台分析').count(), 0)
    await button('开始分析').click()
    await button('读数').click()
    await button('静音').click()
    await page.waitForFunction(() => document.querySelector('video')?.currentTime > 0.1, null, {
      timeout: 50000,
    })
    const collect = page.evaluate(async () => {
      const sample = [],
        start = performance.now()
      const first = document.querySelector('.voice')
      while (performance.now() - start < 20000) {
        const v = document.querySelector('video'),
          panel = document.querySelector('.voice')
        if (!v || v.ended) break
        sample.push({
          t: v.currentTime,
          top: panel?.getBoundingClientRect().top,
          stable: first === panel,
          time: document.querySelector('.controls .time')?.innerText,
          score: document.querySelector('.facial .bigscore')?.innerText,
          legend: document.querySelector('.legend b')?.innerText,
          label: document.querySelector('.facial .summary strong')?.innerText,
          voice: document.querySelector('.voice-label')?.innerText,
          sound: panel?.querySelector('.measures')?.innerText,
          caption: document.querySelector('.viewport .caption')?.innerText,
        })
        if (v.currentTime > 10.6) break
        await new Promise((resolve) => setTimeout(resolve, 50))
      }
      return sample
    })
    await page.waitForFunction(() => document.querySelector('video')?.currentTime > 3.9)
    await shot('playback')
    const data = await collect
    const lines = data.filter((p) => p.t > 1 && p.t < 4.8)
    const tail = data.filter((p) => p.t > 8.3 && p.t < 10.1)
    const top = data.map((p) => p.top)
    const drift = Math.max(...top) - Math.min(...top)
    const coverage = lines.filter((p) => p.caption?.includes('开放时间')).length
    const pitch = lines.filter((p) => p.sound?.includes(' Hz')).length
    const tags = lines.filter((p) => p.voice === '中性').length
    console.log({
      samples: data.length,
      lines: lines.length,
      coverage,
      tags,
      pitch,
      audioTail: tail.length,
      captionsOnTail: tail.filter((p) => p.caption).length,
      drift,
      faces: [...new Set(data.map((p) => p.label))],
      voices: [...new Set(data.map((p) => p.voice))],
    })
    console.log('sample', lines[3])
    await page.getByText('已完成', { exact: true }).first().waitFor({ timeout: 10000 })
    await button('变化').click()
    await button('全部事件').click()
    await button('表情变化').click()
    await page.locator('.entry.change').first().waitFor()
    await shot('playback-events')
    assert.ok((await page.locator('.entry.change').count()) >= 2)
    assert.ok(tail.length > 8 && tail.some((p) => p.time?.startsWith('00:09.')))
    assert.ok(tail.filter((p) => p.caption && p.sound?.includes('dBFS')).length >= tail.length * 0.85)
    assert.ok(lines.every((p) => !p.score || p.score === p.legend))
    assert.ok(lines.length >= 15 && coverage >= lines.length * 0.9)
    assert.ok(tags >= lines.length * 0.9 && pitch > 4)
    assert.ok(drift < 1 && data.every((p) => p.stable))
    assert.ok(data.some((p) => p.t > 2.7 && p.t < 3.5 && p.label === '未检测到人脸'))
    assert.ok(data.some((p) => p.t > 3.9 && p.label === '愉快'))
    assert.ok(!data.some((p) => p.voice === '等待分析'))
    const bar = page.locator('.mix-cursor')
    const box = await bar.boundingBox()
    const x = box.x + 42 + (box.width - 52) * 0.15
    const y = box.y + box.height * 0.75
    await page.mouse.move(x, y)
    const values = await page.locator('.mix-tip b').allTextContents()
    assert.equal(values.length, 7)
    assert.equal(
      values.reduce((sum, value) => sum + parseInt(value), 0),
      100,
    )
    await page.mouse.click(x, y)
    await page.waitForFunction(() =>
      document.querySelector('.controls .time')?.innerText.startsWith('00:01.'),
    )
    await button('读数').click()
    await page.locator('.viewport .caption').waitFor()
    await page.mouse.move(0, 0)
    await shot('playback-seek')
    assert.deepEqual(errors, [])
    console.log('Synchronized playback, stable sidebar, captions, acoustic measurements and transitions PASS')
  } catch (e) {
    console.error(e)
    await shot('playback-error').catch(() => {})
    process.exitCode = 1
  } finally {
    await quit()
    fs.rmSync(file, { force: true })
    fs.rmdirSync(dir)
  }
})().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
