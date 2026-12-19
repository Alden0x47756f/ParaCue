const {openApp,root,wait}=require('./window.cjs')
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
async function test(){
 const {page,rpc,quit,errors,shot,importFile}=await openApp()
 const btn=name=>page.getByRole('button',{name,exact:true})
 const slider=page.getByRole('dialog').getByRole('slider',{name:'GPU 并行帧数'})
 const history=[]
 let last
 async function until(test,deadline=150000){
   const end=Date.now()+deadline
   while(Date.now()<end){
     const [j]=await rpc('sessions',{limit:1})
     if(j&&j.id!==last){
       if(j.status==='failed')throw Error(j.error.message)
       if(test(j)){
         const row={status:j.status,n:j.vision_counts?.frames,requested:j.request.gpu_batch,model:j.backend.pyfeat}
         console.log(row.status,row.n,row.requested,row.model?.batch_limit)
         history.push(row)
         return j
       }
       if(j.status==='completed')throw Error('completed before resize '+JSON.stringify(j.backend))
     }
     await wait(120)
   }
   throw Error('timed out')
 }
 try{
   await page.getByText('新建分析',{exact:true}).waitFor({timeout:30000})
   last=(await rpc('sessions',{limit:1}))[0]?.id
   await importFile('.dev/gpu-study/长片 1080p.mp4')
   await btn('开始分析').click()
   const first=await until(j=>j.backend.pyfeat?.batch_peak>0&&j.progress_ms>=1000)
   assert.equal(first.request.mode,'live')
   assert.equal(first.request.follow_player,true)
   assert(first.backend.pyfeat.batch_limit<=8)
   assert.equal(first.backend.decoder.backend,'cuda')
   assert.equal(first.backend.sensevoice.backend,'cuda')
   await btn('暂停播放').click()
   await wait(650)
   const paused=await rpc('status',{id:first.id})
   await wait(800)
   const frozen=await rpc('status',{id:first.id})
   assert.equal(frozen.progress_ms,paused.progress_ms)
   assert.equal(frozen.vision_counts.frames,paused.vision_counts.frames)
   await btn('播放').click()
   await until(j=>j.progress_ms>paused.progress_ms+300)
   await btn('详情').click()
   assert.equal(await slider.count(),0)
   await page.getByText('各环节累计耗时',{exact:true}).click()
   await page.getByText('人脸检测 YuNet',{exact:true}).scrollIntoViewIfNeeded()
   await shot('gpu-live-timing')
   await page.keyboard.press('Escape')
   const final=await until(j=>j.status==='completed')
   assert.equal(final.vision_counts.frames,2253)
   assert.equal(final.dropped,0)
   assert.equal((await rpc('settings')).gpu_batch,64)
   assert.deepEqual(errors,[])
   fs.writeFileSync(path.join(root,'benchmarks','portable-dynamic.json'),JSON.stringify({
     history,frames:final.vision_counts,dropped:final.dropped,costs:final.costs_ms,devices:final.backend,
     source:'1920x1080 H.264, AAC, repeated fixtures'
   },null,2)+'\n')
   console.log('Realtime playback and pause PASS')
 }catch(error){
   console.error(error)
   await shot('dynamic-error').catch(()=>{})
   console.log((await page.locator('body').innerText()).slice(-590))
   process.exitCode=1
 }finally{await quit()}
}
test().catch(e=>{console.error(e);process.exitCode=1})
