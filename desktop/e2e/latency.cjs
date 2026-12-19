// This QA-only WGC target is the app's own HWND. No monitor is read.
const {openApp,wait,root,scratch}=require('./window.cjs')
const assert=require('node:assert/strict')
const path=require('node:path')
const fs=require('node:fs')
async function test(){
 const {page,shot,quit,rpc,errors}=await openApp()
 let sid
 const count=Number(process.env.ES_LATENCY_COUNT||32)
 try{
   await page.waitForFunction(()=>document.querySelector('.welcome button:not(:disabled)'),null,{polling:120,timeout:35000})
   const photo=fs.readFileSync(path.join(scratch,'feat/feat/tests/data/single_face.jpg')).toString('base64')
   const rect=await page.evaluate(async photo=>{
     const panel=document.createElement('div')
     // No alpha, only our image, keep the presentation surface updating for WGC.
     panel.style='position:fixed;top:0;left:0;width:680px;height:630px;background:#242425;pointer-events:none;z-index:1000000'
     const img=new Image()
     img.id='generated-sample'
     img.style='display:block;position:absolute;left:88px;top:64px;width:480px;height:480px;visibility:hidden'
     img.src='data:image/jpeg;base64,'+photo
     await img.decode()
     panel.append(img)
     document.body.append(panel)
     setInterval(()=>{panel.style.background='rgb('+(33+Math.floor(performance.now()/25)%12)+',36,36)'},26)
     const px=n=>Math.round(n*devicePixelRatio)
     return {x:px(45),y:px(76),w:px(568),h:px(530)}
   },photo)
   const req={source:{kind:'roi',display_id:'__self__',rect_px:rect},channels:['visual'],mode:'live',modules:['face.box','face.expression','face.pose','face.shape','face.action','face.au','state.expression','system.quality'],vision:'pyfeat',retention:{signals:false}}
   const first=await page.evaluate(request=>window.__TAURI_INTERNALS__.invoke('capture_start',{request}),req)
   sid=first.id
   await page.getByRole('button',{name:/会话记录/}).click()
   await page.locator('.row-open').filter({hasText:'屏幕选区'}).first().click({timeout:14000})
   await page.waitForFunction(()=>document.querySelector('.readout')?.dataset.detection==='unavailable'||document.querySelector('.readout .notice'),null,{polling:100,timeout:40000})
   if(await page.locator('.readout .notice').count())throw Error('capture initialization failed')
   const report=await page.evaluate(async count=>{
     const img=document.querySelector('#generated-sample')
     const field=document.querySelector('.readout')
     const samples=[]
     let timeouts=0
     const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms))
     for(let i=0;i<count;i++){
       const visible=i%2===0
       const t=performance.now()
       img.style.visibility=visible?'visible':'hidden'
       let detection,expression
       while(performance.now()-t<1450){
         await new Promise(resolve=>requestAnimationFrame(resolve))
         if((field.dataset.detection==='ok')===visible)detection??=performance.now()-t
         if((field.dataset.expression==='ok')===visible)expression??=performance.now()-t
         if(detection&&expression)break
       }
       if(!detection||!expression)timeouts++
       samples.push({visible,detection,expression})
       await wait(200+Math.random()*130)
     }
     return {samples,timeouts,scale:devicePixelRatio}
   },count)
   const v=await rpc('status',{id:sid})
   await rpc('control',{id:sid,command:{action:'finish'}})
   await page.getByText('已完成',{exact:true}).first().waitFor()
   const summary={input:'QA window, alternating public Py-Feat face test still and blank background',rect,counts:v.vision_counts,dropped:v.dropped,backend:v.backend,scale:report.scale,iterations:count,timeouts:report.timeouts,metric:'DOM change in our own test window to next requestAnimationFrame with updated readout, ms',measurements:{}}
   for(const prop of ['detection','expression']){
     for(const [k,flag] of [['on',true],['off',false]]){
       const values=report.samples.filter(r=>r.visible===flag&&r[prop]).map(r=>r[prop]).sort((a,b)=>a-b)
       const p=n=>values.length?Number(values[Math.ceil(n*values.length)-1].toFixed(2)):null
       summary.measurements[prop+'_'+k]={count:values.length,p50:p(.5),p95:p(.95),max:p(1)}
     }
   }
   fs.writeFileSync(path.join(root,'benchmarks/window-latency-gpu.json'),JSON.stringify(summary,null,2)+'\n')
   console.log('WGC to WebView, timeout count',report.timeouts,summary.measurements)
   assert.deepEqual(errors,[])
   assert.equal(report.timeouts,0)
   console.log('window latency PASS')
 }catch(e){
    if(sid){const v=await rpc('status',{id:sid});console.log('last status',v.status,v.error?.code,v.source_counts,v.vision_counts)}
    await shot('latency-error').catch(()=>{})
    throw e
 }finally{await quit()}
}
test().catch(e=>{console.error(e.message||e.code);process.exitCode=1})
