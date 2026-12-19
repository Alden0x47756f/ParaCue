const {openApp,root}=require('./window.cjs')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')

async function test(){
 const {page,quit,rpc,errors,shot,importFile}=await openApp()
 const button=name=>page.getByRole('button',{name,exact:true})
 const position=page.getByRole('slider',{name:'播放位置'})
 async function read(time,white){
   await page.waitForFunction(([label,bright])=>{
      const t=document.querySelector('.controls .time')?.textContent.trim()
      const frame=document.querySelector('img[alt="按原始时间戳解码的画面"]')
      if(!t?.startsWith(label)||!frame?.complete||!frame.naturalWidth)return false
      const c=document.createElement('canvas').getContext('2d')
      c.drawImage(frame,0,0)
      const v=c.getImageData(40,24,1,1).data[0]
      return bright?v>235:v<20
   },[time,white],{timeout:9000})
   return {time,white}
 }
 try{
   await page.getByText('新建分析',{exact:true}).waitFor({timeout:30000})
   await importFile('.dev/samples/vfr-12.mkv')
   await button('开始分析').click()
   await page.getByText('已完成',{exact:true}).first().waitFor({timeout:90000})
   await position.fill('2035')
   await position.blur()
   await page.keyboard.press('m')
   await page.getByText('位置 00:02.035',{exact:true}).waitFor()
   await page.locator('dialog input').fill('闪光复核')
   await button('保存标记').click()
   await position.fill('4851')
   await page.getByRole('button',{name:'事件',exact:false}).first().click()
   await page.locator('.entry').filter({hasText:'闪光复核'}).first().click()
   const checks=[await read('00:02.035',true)]
   await button('下一帧').click()
   checks.push(await read('00:02.100',false))
   await button('上一帧').click()
   checks.push(await read('00:02.000',true))
   await button('上一帧').click()
   checks.push(await read('00:01.933',false))
   const [j]=await rpc('sessions',{limit:1})
   assert.equal(j.dropped,0)
   assert.deepEqual(errors,[])
   fs.writeFileSync(path.join(root,'benchmarks','portable-vfr.json'),
       JSON.stringify({fixture:'VFR 96×54 generated flash/tone',checks,skipped:j.dropped},null,2)+'\n')
   console.log('VFR marker + PTS + pixel PASS')
 }catch(e){
   await shot('timing-error').catch(()=>{})
   console.error((await page.locator('body').innerText()).slice(-550))
   throw e
 }finally{await quit()}
}
test().catch(e=>{console.error(e);process.exitCode=1})
