// Cross-check the app, packaged CLI, loopback REST and SSE using only test fixtures.
const {openApp,wait,root,scratch}=require('./window.cjs')
const path=require('node:path')
const fs=require('node:fs')
const net=require('node:net')
const assert=require('node:assert/strict')
const cp=require('node:child_process')
const exe=path.join(path.dirname(process.env.EMOTIONSCOPE_QA_EXE||path.join(root,'desktop/src-tauri/target/release/EmotionScope.exe')),'emotionscope-cli.exe')
function cli(...args){
 const r=cp.spawnSync(exe,args,{encoding:'utf8',windowsHide:true,cwd:scratch,timeout:25000,maxBuffer:10*1024**2})
 if(r.error)throw r.error
 if(r.status!==0)throw Object.assign(Error('CLI exit '+r.status+' '+r.stderr.slice(0,250)),{exit:r.status})
 return r.stdout.split(/\r?\n/).filter(Boolean).map(x=>JSON.parse(x))
}
async function test(){
 const {page,rpc,quit,errors}=await openApp()
 let opened=false
 try{
   await page.waitForFunction(()=>document.querySelector('.welcome button:not(:disabled)'),null,{polling:150,timeout:35000})
   const list=await rpc('sessions',{limit:120})
   const session=list.find(j=>j.name==='中文 访谈样片.mp4'&&j.status==='completed'&&j.request.mode==='live'&&j.request.follow_player&&j.segment_id===0&&j.request.channels.length===2)
   assert(session,'Run window.cjs or flows.cjs first')
   const id=session.id,at_ms=1400,topics=['face.expression','audio.vad','face.action']
   const p='sessions/'+id
   const snap=await rpc('snapshot',{id,query:{at_ms,topics}})
   assert(snap.data.some(e=>e.topic==='face.expression'))
   assert.equal((await rpc('http_status')).port,null)
   const visible=cli('sessions','--json','--limit','2')[0].data
   assert.equal(visible.length,2)
   assert(visible.every(v=>!v.name&&!v.path&&!v.request))
   const status=cli('status','--session',id,'--json')[0].data
   assert.equal(status.id,id)
   const cmd=cli('snapshot','--session',id,'--topics',topics.join(','),'--at-ms',String(at_ms),'--json')[0]
   assert.deepEqual(snap,cmd)
   for(const topic of ['face.mesh','speech.text','user.marker']){
     assert.throws(()=>cli('events','--session',id,'--topics',topic,'--json'),{exit:3})
   }
   const fromCli=cli('watch','--session',id,'--topics','face.action','--track-id','f1','--jsonl')
   assert(fromCli.length>0)
   assert.equal((await rpc('http_status')).port,null)
   console.log('CLI matches desktop, no HTTP, sensitive fields denied')
   const server=net.createServer()
   await new Promise((resolve,reject)=>server.listen(0,'127.0.0.1',resolve).once('error',reject))
   const port=server.address().port
   await new Promise(res=>server.close(res))
   const base='http://127.0.0.1:'+port+'/api/v1/'
   const grant={port,permissions:['read','export'],topics,sessions:[id],assets:[],ttl:60}
   let {token}=await rpc('http_on',grant)
   opened=true
   const req=(url,options={})=>fetch(base+url,{headers:{Authorization:'Bearer '+token},signal:AbortSignal.timeout(12000),...options})
   assert.equal((await req(p,{headers:{}})).status,401)
   for(const topic of ['face.mesh','speech.text','user.marker']){
     assert.equal((await req(p+'/events?topics='+topic)).status,403)
   }
   assert.equal((await req(p,{method:'DELETE'})).status,403)
   assert.equal((await req('assets/'+session.asset_id)).status,403)
   assert.equal((await req('sessions/s_not_authorized')).status,403)
   assert.deepEqual((await (await req('sessions')).json()).data.map(j=>j.id),[id])
   assert.deepEqual(await (await req(p+'/snapshot?at_ms=1400&topics='+topics.join(','))).json(),snap)
   const sse=await (await req(p+'/stream?track_id=f1&topics=face.action')).text()
   const seen=sse.split('\n').filter(s=>s.startsWith('data: ')).map(s=>JSON.parse(s.slice(6)))
   assert.deepEqual(seen,fromCli)
   const resumed=await (await req(p+'/stream?track_id=f1&topics=face.action',{headers:{Authorization:'Bearer '+token,'Last-Event-ID':String(seen[0].seq)}})).text()
   assert(!resumed.includes('id: '+seen[0].seq+'\n'))
   const csv=await (await req(p+'/export?topics=face.action&format=csv')).text()
   assert(csv.includes('data.peak_ms')&&csv.includes(seen[0].event_id))
   const lines=await (await req(p+'/export?topics=face.action&format=jsonl&track_id=f1')).text()
   assert.deepEqual(lines.trim().split('\n').map(s=>JSON.parse(s)).map(e=>e.event_id).sort(),seen.map(e=>e.event_id).sort())
   console.log('REST, SSE reconnect, JSONL and CSV match',seen.length,'actions')
   await rpc('http_off')
   opened=false
   const next=await rpc('http_on',{...grant,ttl:1})
   opened=true
   assert.equal((await req(p)).status,401)
   token=next.token
   assert.equal((await req(p)).status,200)
   await wait(1500)
   assert.equal((await rpc('http_status')).port,null)
   await assert.rejects(req(p))
   console.log('revocation and expiry PASS')
   assert.deepEqual(errors,[])
 }finally{
   if(opened)await rpc('http_off').catch(()=>{})
   await quit()
 }
}
test().catch(e=>{console.error(e.message||e.code);process.exitCode=1})
