// Isolated fixture with a 2 s player, pre-recorded event rows and a loopback model stub.
const { openApp, wait, scratch } = require('./window.cjs')
const { studyPage } = require('./study-page.cjs')
const assert = require('node:assert/strict')
const http = require('node:http')
const path = require('node:path')
async function main() {
  assert.equal(
    process.env.EMOTIONSCOPE_QA_EXE,
    path.join(scratch, 'workbench-1217', 'qa', 'EmotionScope.exe'),
  )
  const app = await openApp()
  const { page, shot, rpc, quit, errors, importFile } = app
  const study = studyPage(page)
  const btn = (name) => page.getByRole('button', { name, exact: true }).first()
  const field = (name) => page.getByLabel(name, { exact: true }).first()
  const modal = page.locator('dialog[open]')
  const close = async () => {
    await modal.getByRole('button', { name: '关闭', exact: true }).first().click()
    await modal.waitFor({ state: 'detached' })
  }
  const popup = page.locator('#range-tools:popover-open')
  const badge = page.locator('[title="取消选区"]')
  let canCompare
  const drag = async (lane, reverse = false, lo = 0.08, hi = 0.92, cancel = false) => {
    const r = await page.locator(lane ? '.lanes .interactive' : '.mix-cursor').boundingBox()
    const curves = (await btn('详细曲线').getAttribute('aria-pressed')) === 'true'
    const left = lane ? (curves ? (r.width < 600 ? 88 : 112) : 56) : 42
    const x = (u) => Math.round(r.x + left + (r.width - left - 10) * u)
    const y = Math.round(r.y + r.height * 0.67)
    await page.mouse.move(x(reverse ? hi : lo), y)
    await page.mouse.down()
    await page.mouse.move(x(reverse ? lo : hi), y, { steps: 8 })
    if (cancel) await page.keyboard.press('Escape')
    await page.mouse.up()
    if (cancel) {
      assert.equal(await popup.count(), 0)
      return
    }
    await popup.waitFor()
    const options = await popup.locator('button').allInnerTexts()
    assert.deepEqual(
      options.map((s) => s.trim()),
      ['行为对照', ...(canCompare ? ['声画对照'] : []), '转到测谎模式', '情绪分析'],
    )
    const range = (await badge.innerText()).split(' – ')
    console.log(lane ? 'lanes' : 'stack', reverse ? 'reverse' : 'forward', range)
    return range
  }
  const checkRange = async (name, range) => {
    assert.deepEqual(
      [await field(name + '起点').inputValue(), await field(name + '终点').inputValue()],
      range,
    )
  }
  const openDialog = async (tool, name, range) => {
    await popup.getByRole('button', { name: tool, exact: true }).click()
    await modal.waitFor()
    await checkRange(name, range)
  }
  const inspectRange = async (range) => {
    await study.open('range')
    assert.equal(await study.pane.getAttribute('aria-label'), '测谎模式')
    await checkRange('观察', range)
  }
  const calls = []
  const server = http.createServer(async (req, res) => {
    let data = ''
    for await (const chunk of req) data += chunk
    const prompt = JSON.parse(JSON.parse(data).messages.at(-1).content)
    calls.push(prompt)
    const content = JSON.stringify({
      finding: {
        kind: 'open',
        reason: '可核对离开时间。',
        evidence: [{ ref: 'A', quote: prompt.records.A.text }],
        reading: '',
      },
      signals: { decision: 'use', reason: '手靠下巴的起止时间可供定位。' },
      checks: [],
    })
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ choices: [{ message: { content } }] }))
  })
  let slot
  try {
    const jobs = await rpc('sessions', { limit: 10 })
    const index = jobs.findIndex((x) => x.id === 's_workbench1217')
    assert(index >= 0, 'Run the isolated event fixture first')
    assert.deepEqual((await rpc('cloud', { action: 'profiles' })).profiles, {})
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    slot = 'custom-' + crypto.randomUUID()
    await rpc('cloud', {
      action: 'save',
      profile: {
        base_url: 'http://127.0.0.1:' + server.address().port + '/v1',
        model: 'loopback',
        protocol: 'openai',
        slot,
        label: '本机测试',
      },
    })
    await importFile('.dev/samples/silent.mp4')
    const body = page.getByRole('checkbox', { name: '肢体动作' })
    await body.waitFor()
    assert(await body.isEnabled())
    assert(!(await body.isChecked()))
    await body.check()
    await shot('workbench-1217-setup')
    await btn('返回工作台').click()
    await page
      .getByRole('button', { name: /会话记录/ })
      .first()
      .click()
    await page.locator('.row-open').nth(index).click()
    await page.locator('.mix-cursor').waitFor()
    await wait(350)
    console.log('size', await page.evaluate(() => [innerWidth, innerHeight]))
    for (const label of ['详细曲线', '平滑中'])
      assert.equal(await btn(label).getAttribute('aria-pressed'), 'true')
    await btn('分析工具').click()
    canCompare = await btn('声画对照').isVisible()
    assert.equal(await page.locator('#analysis-tools').getByRole('button', { name: /测谎模式/ }).count(), 0)
    await btn('分析详情').click()
    await modal.waitFor()
    assert(!(await modal.innerText()).includes(jobs[index].id))
    assert(!(await modal.innerText()).includes(jobs[index].asset_id))
    await close()
    const au = field('动作单元曲线')
    await au.click()
    await au.locator('option[value="AU12"]').hover()
    const tip = page.locator('.unit-tip')
    await tip.waitFor()
    assert.match(await tip.innerText(), /嘴角/)
    await shot('workbench-1217-au')
    await au.locator('option[value="AU04"]').hover()
    assert.match(await tip.innerText(), /眉/)
    await page.keyboard.press('Escape')
    await tip.waitFor({ state: 'hidden' })
    const a = await drag(false)
    await shot('workbench-1217-select')
    await openDialog('行为对照', '观察', a)
    await btn('分析行为线索').click()
    await modal
      .getByText(/手靠下巴/)
      .first()
      .waitFor()
    await close()
    await drag(false, false, 0.25, 0.55, true)
    assert.equal(await badge.innerText(), a.join(' – '))
    const b = await drag(true, true)
    await inspectRange(b)
    const mark = study.trace.locator('.mark').filter({ hasText: '手靠下巴' })
    assert.equal(await mark.count(), 1)
    await mark.click()
    await study.trace.locator('.selected-tip').waitFor()
    assert.match(await mark.innerText(), /00:00\.450 – 00:01\.451/)
    await study.review()
    await checkRange('复核', b)
    await field('复核陈述').waitFor()
    assert.match(await field('复核陈述').locator('option:checked').innerText(), /seven/)
    assert.match(await field('引用前文').locator('option:checked').innerText(), /six/)
    const preview = await study.preview()
    assert.equal(preview.windows.during.body[0].kind, 'hand_at_chin')
    await btn('发送并复核').waitFor()
    assert.equal(calls.length, 0)
    await btn('发送并复核').click()
    const finding = study.model.getByText('可核对离开时间。', { exact: true })
    await finding.waitFor()
    assert.equal(calls.length, 1)
    assert.deepEqual(calls[0], preview)
    assert.equal(calls[0].records.A.text, 'I left at seven.')
    assert.equal(calls[0].windows.during.body[0].kind, 'hand_at_chin')
    await shot('workbench-1217-finding')
    await study.back()
    await study.open()
    await study.review()
    await finding.waitFor()
    await study.back()
    await inspectRange(await drag(true, true))
    await study.back()
    await study.open()
    await btn('按播放位置').click()
    await btn('复制观察').waitFor()
    await study.review()
    await btn('查看上次复核').waitFor()
    await study.restore()
    await finding.waitFor()
    await study.back()
    const c = await drag(false, true, 0.15, 0.67)
    await openDialog('情绪分析', '分析', c)
    await close()
    const d = await drag(false, false, 0.24, 0.29)
    await inspectRange(d)
    await study.review()
    await checkRange('复核', d)
    await btn('选区只包含部分台词，补齐整句').click()
    await field('复核陈述').waitFor()
    assert.match(await field('复核陈述').locator('option:checked').innerText(), /six/)
    await study.back()
    await badge.click()
    await page.locator('.mix-cursor').click({ position: { x: 112, y: 72 } })
    assert.equal(await popup.count(), 0)
    assert.equal(await badge.count(), 0)
    await btn('读数').click()
    const posture = page.locator('.posture .card-header .detected').filter({ hasText: '手靠下巴' })
    const chart = page.locator('.mix-cursor')
    const rect = await chart.boundingBox()
    // The extended revision ends at 1451 ms. The first ended at 951 ms.
    await chart.click({ position: { x: 42 + (rect.width - 52) * 0.6, y: 72 } })
    await posture.waitFor()
    assert.equal(await posture.count(), 1)
    await chart.click({ position: { x: 42 + (rect.width - 52) * 0.9, y: 72 } })
    await posture.waitFor({ state: 'hidden' })
    await page.locator('.read-tabs').getByRole('button', { name: '肢体动作', exact: true }).click()
    const action = page.locator('.history [data-action-index]')
    await action.waitFor()
    assert.equal(await action.count(), 1)
    assert.equal(await action.getAttribute('data-rev'), '3')
    assert.equal(await action.locator('.part .time').innerText(), '00:00.450 – 00:01.451')
    await action.locator('.headline').click()
    await page.waitForFunction(() => document.querySelector('[aria-label="播放位置"]').value === '450')
    await btn('变化').click()
    await page.setViewportSize({ width: 900, height: 650 })
    await wait(200)
    await btn('放大').click()
    await wait(170)
    const zoomed = await drag(true, false, 0.42, 0.78)
    await shot('workbench-1217-narrow')
    await openDialog('情绪分析', '分析', zoomed)
    await close()
    await btn('详细曲线').click()
    await page.locator('.mix-cursor').waitFor({ state: 'hidden' })
    await drag(true, true, 0.3, 0.8)
    await page.keyboard.press('Escape')
    await popup.waitFor({ state: 'hidden' })
    assert.equal(calls.length, 1)
    assert.deepEqual(errors, [])
    console.log('PASS defaults, IDs, AU, range tools, selection bounds, local preview, explicit send')
  } catch (e) {
    await shot('workbench-1217-error').catch(() => {})
    console.error((await page.locator('body').innerText()).slice(-520))
    throw e
  } finally {
    if (slot) await rpc('cloud', { action: 'remove', slot }).catch(() => {})
    await quit()
    server.close()
  }
}
main().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
