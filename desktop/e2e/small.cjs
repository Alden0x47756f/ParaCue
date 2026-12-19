// Only the explicitly selected QA child is captured. It emits digital silence.
const {openApp,wait}=require('./window.cjs')
const cp=require('node:child_process')
const assert=require('node:assert/strict')
const fs=require('node:fs')
async function test(){
 const {page,quit,rpc,errors,shot}=await openApp()
 let child
 try{
   await page.waitForFunction(()=>document.querySelector('.welcome button:not(:disabled)'),null,{polling:150,timeout:35000})
   const btn=name=>page.getByRole('button',{name,exact:true})
   const size=()=>page.evaluate(()=>[innerWidth,innerHeight])
   const old=await size()
   child=cp.spawn('ffplay',['-hide_banner','-loglevel','error','-nodisp','-volume','0','-f','lavfi','-i','anullsrc=channel_layout=stereo:sample_rate=48000','-autoexit','-t','105'],{stdio:'ignore',windowsHide:true})
   await wait(1500)
   const devices=await page.evaluate(()=>window.__TAURI_INTERNALS__.invoke('capture_devices'))
   const target=devices.find(d=>d.kind==='process'&&d.device_id.startsWith(child.pid+'-'))
   assert(target&&child.exitCode===null,'Own isolated test audio child not present')
   for(const recording of [false,true]){
     await btn('录制声音').click()
     const selects=page.locator('dialog .capture select')
     await selects.first().selectOption('process')
     await selects.nth(1).selectOption(target.device_id)
     const button=btn(recording?'录制并分析':'开始采集')
     assert.equal(await btn('先录后算').count(),0)
     if(recording)await page.getByLabel('在本机保存本次录制供回看').check()
     assert.equal(await selects.first().inputValue(),'process')
     assert.equal(await selects.nth(1).inputValue(),target.device_id)
     assert.equal(child.exitCode,null)
     await button.click()
     await btn('置顶小窗').waitFor({timeout:30000})
     const first=(await rpc('sessions',{limit:1}))[0]
     assert.equal(first.request.mode,'live')
     assert.equal(first.request.retention.media,recording)
     assert.equal(first.request.source.device_id,target.device_id)
     const id=first.id
     const status=()=>rpc('status',{id})
     for(let i=0;i<100;i++){if((await status()).progress_ms>=650)break;await wait(200)}
     assert((await status()).progress_ms>=600)
     await btn('置顶小窗').click()
     await btn('恢复主窗口').waitFor()
     await shot(recording?'compact-record':'compact')
     const small=await size()
     console.log('compact dimensions',small)
     assert(small[0]<510&&small[1]<205)
     if(!recording){
       await btn('暂停').click()
       await btn('恢复').waitFor()
       await wait(350)
       await btn('恢复').click()
       await btn('暂停').waitFor()
       await wait(650)
       await btn('添加标记').click()
       await wait(350)
       assert.equal((await rpc('events',{id,query:{topics:['user.marker']}})).data.length,1)
       await btn('恢复主窗口').click()
       await btn('置顶小窗').waitFor()
       await wait(420)
       assert.deepEqual(await size(),old)
     }
     await btn('结束').click()
     await page.getByText('已完成',{exact:true}).first().waitFor({timeout:35000})
     await wait(420)
     const done=await status()
     assert.equal(done.status,'completed')
     assert.deepEqual(await size(),old)
     let file
     if(recording){
       const asset=await rpc('asset',{asset_id:done.asset_id})
       assert(asset.cache&&asset.path&&fs.existsSync(asset.path))
       file=asset.path
       await btn('播放').click()
       await wait(270)
       assert(await page.locator('video').evaluate(n=>n.currentTime>.08))
       await btn('暂停播放').click()
       await shot('recorded')
     }else{assert(!done.asset_id)}
     console.log('recorded',recording,done.progress_ms,'ms',done.segment_id,'last segment')
     await btn('返回工作台').click()
     await btn('录制声音').waitFor()
     await rpc('delete',{id})
     if(file)assert(!fs.existsSync(file))
   }
   assert.deepEqual(errors,[])
   console.log('small PASS')
 }catch(e){
   const alert=await page.locator('[role=alert]').allTextContents().catch(()=>[])
   console.error('alerts',alert)
   throw e
 }finally{
   if(child&&!child.killed)child.kill()
   await quit()
 }
}
test().catch(e=>{console.error(e);process.exitCode=1})
