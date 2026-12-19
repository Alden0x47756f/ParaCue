// The analysis and inspection pages share one player. The statement editor lives
// in a page tab, even when entered from a timeline range or an edited reply.
const assert = require('node:assert/strict')

function studyPage(page) {
  const modes = page.locator('.work-modes button')
  const pane = page.locator('.study-pane')
  const trace = page.locator('.trace')
  const model = pane.locator('.model')
  const button = (name) => pane.getByRole('button', { name, exact: true })
  const method = (name) => pane.locator('.methods').getByRole('button', { name, exact: true })
  const open = async (origin = 'mode') => {
    const player = await page.locator('.player').elementHandle()
    if (origin === 'mode') await modes.nth(1).click()
    else if (origin === 'range')
      await page.locator('#range-tools:popover-open').getByRole('button', { name: '转到测谎模式', exact: true }).click()
    else if (origin === 'line') await page.getByRole('button', { name: '核对原话', exact: true }).click()
    else throw Error('Unknown inspection route ' + origin)
    await pane.waitFor()
    await trace.waitFor()
    assert.equal(await modes.count(), 2)
    assert.equal(await modes.first().getAttribute('aria-pressed'), 'false')
    assert.match(await modes.nth(1).innerText(), /测谎模式/)
    assert.equal(await modes.nth(1).getAttribute('aria-pressed'), 'true')
    assert.equal(await page.locator('dialog[open]').count(), 0)
    assert.equal(await page.locator('.player').count(), 1)
    assert(await player.evaluate((node) => node === document.querySelector('.player')))
    await player.dispose()
    if (origin === 'line') {
      await model.waitFor()
      await pane.locator('.methods button.active').filter({ hasText: '大模型复核' }).waitFor()
    } else {
      await pane.locator('.methods button.active').filter({ hasText: '本地观察' }).waitFor()
      await button('复制观察').waitFor()
      assert.equal(await model.count(), 0)
    }
  }
  const review = async () => {
    await method('大模型复核').click()
    await model.waitFor()
    await pane.locator('.methods button.active').filter({ hasText: '大模型复核' }).waitFor()
  }
  const preview = async () => {
    await button('预览发送内容').click()
    await button('返回编辑').waitFor()
    const details = model.locator('details').filter({ has: page.locator('pre') })
    await details.locator('summary').click()
    const data = JSON.parse(await details.locator('pre').innerText())
    await details.locator('summary').click()
    return data
  }
  const restore = async () => {
    const previous = button('查看上次复核')
    const edit = button('返回编辑')
    // An exact range is restored automatically. A new range offers the last report.
    await previous.or(edit).first().waitFor()
    if (await previous.isVisible()) await previous.click()
    await edit.waitFor()
  }
  const back = async () => {
    await modes.first().click()
    await pane.waitFor({ state: 'detached' })
    assert.equal(await modes.first().getAttribute('aria-pressed'), 'true')
    assert.equal(await modes.nth(1).getAttribute('aria-pressed'), 'false')
    await page.getByRole('button', { name: '分析工具', exact: true }).waitFor()
  }
  return { open, review, preview, restore, back, pane, trace, model, method }
}

module.exports = { studyPage }
