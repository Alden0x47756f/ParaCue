// Use actual local files in WebView2. No mocked paths, file picker or analysis jobs.
const { openApp, root } = require('./window.cjs')
const assert = require('node:assert/strict')
const path = require('node:path')

async function test() {
  const { page, errors, quit } = await openApp()
  try {
    const cdp = await page.context().newCDPSession(page)
    const card = page.locator('.welcome .drop')
    const video = path.join(root, '.dev/samples/中文 访谈样片.mp4')
    const audio = path.join(root, '.dev/samples/quiet.wav')
    const image = path.join(root, 'desktop/src-tauri/icons/icon.png')
    const setup = page.getByText('分析设置', { exact: true })
    const imports = []
    page.on('request', (request) => {
      if (request.url().endsWith('/rpc') && request.postDataJSON()?.method === 'import')
        imports.push(request.postDataJSON().params.path)
    })
    await card.waitFor()
    async function drag(files, cancel = false, blocked = false) {
      const box = await card.boundingBox()
      const send = (type) =>
        cdp.send('Input.dispatchDragEvent', {
          type,
          x: box.x + box.width / 2,
          y: box.y + box.height / 3,
          data: { items: [], files, dragOperationsMask: 1 },
        })
      await send('dragEnter')
      await send('dragOver')
      if (!blocked) await card.getByText('松开即可导入').waitFor()
      await send(cancel ? 'dragCancel' : 'drop')
    }
    await drag([video], true)
    await card.getByText('拖入视频、音频或图片').waitFor()
    assert.equal(await setup.count(), 0)
    await drag([video, audio])
    await page.getByText('一次只能导入一个文件。').waitFor()
    await page.getByRole('button', { name: '关闭提示' }).click()
    await drag([path.dirname(video)])
    await page.getByText('请拖入一个视频、音频或图片文件。').waitFor()
    await page.getByRole('button', { name: '关闭提示' }).click()
    await page.getByRole('button', { name: '网页视频' }).click()
    await page.getByRole('dialog').waitFor()
    await drag([video], false, true)
    await page.getByRole('button', { name: '取消', exact: true }).click()
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    assert.deepEqual(imports, [])
    for (const file of [video, audio, image]) {
      await drag([file])
      await setup.waitFor()
      assert.ok((await page.locator('.work .file h2').innerText()).includes(path.parse(file).name))
      assert.equal(await page.locator('iframe[src="/drop.html"]').count(), 0)
      await page.getByRole('button', { name: '返回工作台' }).click()
      await card.waitFor()
    }
    assert.deepEqual(imports, [video, audio, image])
    assert.deepEqual(errors, [])
    console.log('PASS WebView2 drop, cancel, multiple files, folder, modal, one import per media file')
  } finally {
    await quit()
  }
}
test().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
