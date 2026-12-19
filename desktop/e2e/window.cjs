// Exercise a private Tauri QA build, never the user's browser.
const { chromium }=require('@playwright/test')
const fs=require('node:fs')
const cp=require('node:child_process')
const path=require('node:path')
const net=require('node:net')
const assert=require('node:assert/strict')
const root=path.resolve(__dirname,'../..')
const scratch=path.join(root,'.dev')
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms))
const out=path.join(scratch,'shots')
fs.mkdirSync(out,{recursive:true})
async function openApp({skipWelcome=true}={}){
 const srv=net.createServer()
 await new Promise((res,rej)=>srv.listen(0,'127.0.0.1',res).once('error',rej))
 const port=srv.address().port
 await new Promise(res=>srv.close(res))
 const child=cp.spawn(process.env.EMOTIONSCOPE_QA_EXE||path.join(scratch,'EmotionScope-QA.exe'),['--headless'],{cwd:scratch,windowsHide:true,stdio:'ignore',env:{...process.env,EMOTIONSCOPE_QA_PORT:String(port)}})
 let browser,page
 for(let i=0;i<100;i++){
   if(child.exitCode!==null)throw Error('Desktop exited with '+child.exitCode)
   await wait(165)
   if(!browser){
     try{
       const version=await (await fetch('http://127.0.0.1:'+port+'/json/version')).json()
       if(!version.Browser?.includes('Edg'))continue
       browser=await chromium.connectOverCDP(version.webSocketDebuggerUrl,{timeout:4000})
     }catch{continue}
   }
   page=browser.contexts().flatMap(c=>c.pages()).find(p=>/^https?:\/\/tauri\.localhost/.test(p.url()))
   if(page)break
 }
 if(!page){
   console.log('webviews',browser?.contexts().flatMap(c=>c.pages().map(p=>p.url())))
   child.kill()
   throw Error('No app page')
 }
 const errors=[]
 page.setDefaultTimeout(8000)
 page.on('pageerror',e=>{errors.push(e.message);console.error('error',e.message)})
 page.on('console',m=>{if(['error','warning'].includes(m.type()))console.error('console',m.text().slice(0,380))})
 async function shot(name){
   await wait(250)
   await page.screenshot({path:path.join(out,name+'.png'),scale:'css',timeout:7000})
   fs.writeFileSync(path.join(out,name+'.txt'),await page.locator('body').innerText())
 }
 async function rpc(method,params={}){
   return page.evaluate(({method,params})=>window.__TAURI_INTERNALS__.invoke('rpc',{method,params}),{method,params})
 }
 async function importFile(name){
   await page.evaluate(name=>window.__TAURI_INTERNALS__.invoke('plugin:event|emit',{event:'open-file',payload:name}),path.resolve(root,name))
   await page.getByText('分析设置',{exact:true}).waitFor()
 }
 async function quit(){
   if(!page.isClosed())await page.evaluate(()=>{void window.__TAURI_INTERNALS__.invoke('window_action',{action:'exit'})}).catch(()=>{})
   for(let i=0;i<100&&child.exitCode===null;i++)await wait(150)
   console.log('exit',child.exitCode)
   if(child.exitCode===null)child.kill()
   await browser.close().catch(()=>{})
 }
 try {
   await page.locator('header.bar[data-initialized=true]').waitFor({timeout:35000})
   const welcome = page.getByRole('dialog',{name:'首次使用'})
   if(skipWelcome && await welcome.isVisible()){
     await welcome.getByRole('button',{name:'跳过',exact:true}).click()
     await welcome.waitFor({state:'detached'})
   }
 } catch(e) {
   await quit()
   throw e
 }
 return {page,shot,rpc,quit,child,browser,errors,importFile}
}
module.exports={wait,openApp,root,scratch,out}
if(require.main===module)(async()=>{
 const {page,shot,rpc,quit,errors,importFile}=await openApp()
 try{
   await page.getByText('新建分析',{exact:true}).waitFor()
   await page.getByRole('button',{name:'导入文件',exact:true}).first().waitFor()
   await page.waitForFunction(()=>!document.querySelector('.welcome button')?.disabled)
   console.log('window',await page.evaluate(()=>[innerWidth,innerHeight,devicePixelRatio]))
   await shot('home')
   await importFile('.dev/samples/中文 访谈样片.mp4')
   await wait(750)
   await shot('setup')
   console.log('media',await page.evaluate(()=>[...document.querySelectorAll('video')].map(n=>[n.readyState,n.videoWidth,n.error?.message])))
   await page.getByRole('button',{name:'开始分析',exact:true}).click()
   await page.getByText('已完成',{exact:true}).first().waitFor({timeout:90000})
   await wait(700)
   await shot('result')
   await page.getByRole('button',{name:'事件',exact:false}).first().click()
   await shot('events')
   await page.locator('.entry').first().click()
   await wait(650)
   await shot('jump')
   console.log('jump position',await page.locator('.controls .time').innerText())
   await page.getByRole('button',{name:'下一帧',exact:true}).click()
   await wait(480)
   console.log('next position',await page.locator('.controls .time').innerText())
   await page.getByRole('button',{name:'转写',exact:true}).click()
   await shot('transcript')
   await page.getByRole('button',{name:'读数',exact:true}).click()
   await shot('readout')
   await page.locator('.lanes .interactive').click({button:'right'})
   await page.locator('.marker-menu:popover-open button').click()
   await page.locator('dialog input').fill('复核 01')
   await page.getByRole('button',{name:'保存标记'}).click()
   await wait(500)
   await page.getByRole('button',{name:'放大',exact:true}).click()
   await shot('zoom')
   await page.getByRole('button',{name:'导出',exact:true}).click()
   await shot('export')
   await page.keyboard.press('Escape')
   await page.getByRole('button',{name:'会话记录',exact:true}).click()
   await shot('history')
   await page.getByRole('button',{name:'设置',exact:true}).click()
   await shot('settings')
   console.log('errors',errors)
   assert.equal(errors.length,0)
 }catch(e){
   console.error(String(e).slice(0,780))
   await shot('error').catch(()=>{})
   console.log('body',(await page.locator('body').innerText().catch(()=>'' )).slice(0,750))
   process.exitCode=1
 }finally{await quit()}
})().catch(e=>{console.error(e);process.exitCode=1})
