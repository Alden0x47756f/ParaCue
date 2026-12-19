// Runs only on the disposable QA portable staging tree.
const { openApp, wait, root } = require('./window.cjs')
const path = require('node:path')
const fs = require('node:fs')
const assert = require('node:assert/strict')

async function test() {
  assert.equal(
    path.resolve(process.env.EMOTIONSCOPE_QA_EXE).toLowerCase(),
    path.resolve(root, '.dev/portable/EmotionScope/EmotionScope.exe').toLowerCase(),
  )
  let app = await openApp({ skipWelcome: false })
  try {
    if ((await app.rpc('settings')).benchmark_seen) {
      await app.rpc('configure', { changes: { benchmark_seen: false } })
      await app.quit()
      app = await openApp({ skipWelcome: false })
    }
    const welcome = app.page.getByRole('dialog', { name: '首次使用' })
    await welcome.waitFor()
    await wait(850)
    await app.shot('welcome')
    await welcome.getByRole('button', { name: '跳过' }).click()
    await welcome.waitFor({ state: 'detached' })
    for (let i = 0; i < 30 && !(await app.rpc('settings')).benchmark_seen; i++) await wait(100)
    assert((await app.rpc('settings')).benchmark_seen)
    assert.deepEqual(app.errors, [])
    await app.quit()
    app = await openApp({ skipWelcome: false })
    const { page, shot, errors } = app
    const btn = (name) => page.getByRole('button', { name, exact: true })
    const folder = page.getByLabel('文件夹路径')
    async function go(destination) {
      await folder.fill(destination)
      await folder.press('Enter')
      await page.waitForFunction((dir) => {
        const input = document.querySelector('input[aria-label="文件夹路径"]')
        return (
          input &&
          !input.disabled &&
          input.value.toLowerCase() === dir.toLowerCase() &&
          document.querySelector('dialog.picker .primary')?.textContent.trim() !== '前往'
        )
      }, destination)
    }
    assert.equal(await page.getByRole('dialog', { name: '首次使用' }).count(), 0)
    await btn('设置').click()
    await btn('模型').click()
    await btn('选择目录').click()
    await go(path.join(root, 'models'))
    await btn('选择文件夹').click()
    await folder.waitFor({ state: 'detached' })
    assert.equal(
      (await page.getByLabel('模型目录').inputValue()).toLowerCase(),
      path.join(root, 'models').toLowerCase(),
    )
    await btn('取消').click()
    const sample = path.join(root, '.dev/samples')
    await btn('导入文件').first().click()
    await go(sample)
    await btn('中文 访谈样片.mp4').click()
    await btn('quiet.wav').click({ modifiers: ['Control'] })
    assert.equal(await page.getByText('已选 2 个文件').count(), 0)
    await btn('打开').click()
    await btn('开始分析').waitFor()
    assert.equal(await page.getByLabel('画面', { exact: true }).count(), 0)
    await btn('返回工作台').click()
    await btn('导入文件').first().click()
    await btn('中文 访谈样片.mp4').dblclick()
    await btn('开始分析').click()
    await page.waitForFunction(() => document.querySelector('video')?.currentTime > 0.5, null, {
      timeout: 50000,
    })
    await btn('暂停播放').click()
    await btn('返回工作台').click()
    await btn('继续分析').waitFor()
    await shot('leave')
    await btn('继续分析').click()
    await btn('导出').click()
    await btn('选择保存位置').click()
    const out = fs.mkdtempSync(path.join(root, '.dev/picker-'))
    const sentinel = path.join(out, 'sample.jsonl')
    fs.writeFileSync(sentinel, 'keep', { flag: 'wx' })
    await go(out)
    const input = page.getByLabel('文件名', { exact: true })
    await input.fill('sample')
    await btn('保存').click()
    await page.getByText(/已有同名文件/).waitFor()
    assert.equal(fs.readFileSync(sentinel, 'utf8'), 'keep')
    await input.fill('样例')
    await btn('保存').click()
    await page.waitForFunction(() => !document.querySelector('dialog'))
    assert(fs.existsSync(path.join(out, '样例.jsonl')))
    await btn('返回工作台').click()
    await btn('结束并离开').click()
    await page.locator('.welcome').waitFor()
    assert.deepEqual(errors, [])
    await app.rpc('configure', { changes: { benchmark_seen: false } })
    await app.quit()
    app = await openApp({ skipWelcome: false })
    await app.page.getByRole('button', { name: '开始测试', exact: true }).click()
    const stop = app.page.getByRole('button', { name: '停止测试' })
    await stop.waitFor({ timeout: 20000 })
    assert.equal((await app.rpc('benchmark_status')).status, 'running')
    await stop.click()
    await stop.waitFor({ state: 'detached', timeout: 25000 })
    assert.equal((await app.rpc('settings')).benchmark_seen, true)
    assert.deepEqual(app.errors, [])
    console.log(
      'Welcome once, test and cancel, folder picker, multi-import, custom leave and save, name conflict PASS',
    )
  } finally {
    await app.quit()
  }
}
test().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
