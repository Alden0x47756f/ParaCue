const {openApp,wait}=require('./window.cjs')
const cp=require('node:child_process')
const assert=require('node:assert/strict')
async function check(){
 const {page,browser,quit,rpc,errors}=await openApp()
 let play
 try{
   await page.waitForFunction(()=>document.querySelector('.welcome button:not(:disabled)'),null,{polling:150,timeout:35000}).catch(async e=>{console.log((await page.locator('body').innerText()).slice(-350));throw e})
   const invoke=(command,params={})=>page.evaluate(({command,params})=>window.__TAURI_INTERNALS__.invoke(command,params),{command,params})
   const poll=async(id,condition,seconds=22)=>{
     let s
     for(let i=0;i<seconds*5;i++){
       s=await rpc('status',{id})
       if(condition(s))return s
       if(s.error)throw Error(JSON.stringify(s.error))
       await wait(200)
     }
     throw Error('Timeout '+JSON.stringify([s.status,s.progress_ms,s.source_counts,s.error]))
   }
   play=cp.spawn('ffplay',['-hide_banner','-loglevel','error','-nodisp','-volume','0','-f','lavfi','-i','anullsrc=channel_layout=stereo:sample_rate=48000','-autoexit','-t','110'],{stdio:'ignore',windowsHide:true})
   await wait(1100)
   const devices=await invoke('capture_devices')
   const d=devices.find(x=>x.kind==='display')
   assert(d)
   const proc=devices.find(x=>x.kind==='process'&&x.device_id.startsWith(play.pid+'-'))
   console.log('device enumeration',d.w,d.h,d.scale,'own silent player found',!!proc)
   if(!process.env.ES_SKIP_OVERLAY){
     await invoke('pick_region',{displayId:d.device_id})
     const ctx=browser.contexts()[0]
     for(let i=0;i<25&&ctx.pages().length===1;i++)await wait(100)
     const overlay=ctx.pages().find(p=>p!==page)
     assert(overlay)
     await overlay.waitForSelector('.target',{timeout:3500})
     console.log('overlay',await overlay.evaluate(()=>[location.hash,innerWidth,innerHeight,devicePixelRatio]))
     await overlay.mouse.move(40,45)
     await overlay.mouse.down()
     await overlay.mouse.move(290,270)
     await overlay.mouse.up().catch(()=>{})
     await wait(300)
     assert(overlay.isClosed())
   }
   if(!process.env.ES_SKIP_SCREEN){
     // Test build permits one special capture target, always its own window handle.
     await page.evaluate(()=>{
       const cover=document.createElement('div')
       cover.style='position:fixed;inset:0;background:rgb(15,135,225);z-index:9999999;pointer-events:none'
       document.body.append(cover)
       setInterval(()=>{cover.style.background='rgb(15,'+(125+(Date.now()%70))+',225)'},33)
     })
     const src={kind:'roi',display_id:'__self__',rect_px:{x:80,y:120,w:480,h:260}}
     const request={source:src,channels:['visual'],mode:'live',modules:['face.box','system.quality'],vision:'mediapipe',retention:{signals:false}}
     const {id}=await invoke('capture_start',{request})
     await poll(id,s=>s.progress_ms>1100,15)
     const pixel=await page.evaluate(async id=>{
       const frame=await window.__TAURI_INTERNALS__.invoke('source_frame',{params:{id}})
       const v=new DataView(frame)
       return [v.getUint32(0,true),v.getUint32(4,true),...new Uint8Array(frame,8,4)]
     },id)
     console.log('WGC sample',pixel)
     assert.equal(pixel[0],480)
     assert.equal(pixel[1],260)
     assert(pixel[2]<50&&pixel[3]>100&&pixel[4]>200,'expected synthetic blue')
     const ctl=action=>rpc('control',{id,command:{action}})
     await ctl('pause');await wait(490)
     const before=(await rpc('status',{id})).progress_ms
     await wait(550)
     assert.equal((await rpc('status',{id})).progress_ms,before)
     await ctl('resume')
     const live=await poll(id,s=>s.progress_ms>before+800&&s.segment_id===1)
     await ctl('finish')
     await poll(id,s=>s.status==='completed')
     console.log('screen',live.source_counts,live.progress_ms,live.segment_id,'dropped',live.dropped)
     await rpc('delete',{id})
   }
   if(!process.env.ES_SKIP_AUDIO){
     assert(proc,'test process must be present')
     const source={kind:'process',device_id:proc.device_id}
     const request={source,channels:['audio'],mode:'live',modules:['audio.prosody','audio.vad','system.quality'],retention:{signals:false}}
     const {id}=await invoke('capture_start',{request})
     const v=await poll(id,s=>s.progress_ms>1005,10)
     console.log('own process WASAPI',v.source_counts,v.audio_blocks,v.progress_ms)
     play.kill()
     const done=await poll(id,s=>s.status==='failed')
     assert.equal(done.error.code,'CAPTURE_PROCESS')
     console.log('process exit',done.error.code)
     await rpc('delete',{id})
   }
   assert.deepEqual(errors,[])
   console.log('native capture PASS')
 }finally{
   if(play&&!play.killed)play.kill()
   await quit()
 }
}
check().catch(e=>{console.error(e);process.exitCode=1})
