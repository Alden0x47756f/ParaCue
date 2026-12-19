const {openApp,root,wait}=require('./window.cjs')
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
async function test(){
 const {page,rpc,quit,errors}=await openApp()
 async function until(check,ms=95000){
    const end=Date.now()+ms
    while(Date.now()<end){
      const state=await rpc('benchmark_status')
      if(state.status==='failed') throw Error(JSON.stringify(state))
      if(check(state))return state
      await wait(220)
    }
    throw Error('status timeout')
 }
 try{
   await page.getByText('新建分析',{exact:true}).waitFor({timeout:30000})
   const sessions=await rpc('sessions',{limit:1})
   await rpc('benchmark')
   await until(state=>state.progress>0)
   await rpc('cancel_benchmark')
   await until(state=>state.status==='cancelled',15000)
   const fixture=path.join(root,'.dev','samples','中文 访谈样片.mp4')
   await rpc('benchmark',{path:fixture})
   const result=await until(v=>v.status==='completed')
   assert.match(result.backend,/CUDA/)
   assert(result.metrics.pipeline.samples>1200)
   assert(result.metrics.speech.samples>0)
   assert(result.actual_seconds>=59)
   assert.equal(result.synthetic,false)
   assert.equal(sessions[0]?.id,(await rpc('sessions',{limit:1}))[0]?.id)
   assert.deepEqual(errors,[])
   fs.writeFileSync(path.join(root,'benchmarks','portable-profiler.json'),JSON.stringify(result,null,2)+'\n')
   console.log('profile + cancel PASS',result.backend,result.frames,result.skipped,result.metrics.pipeline)
 }finally{await quit()}
}
test().catch(e=>{console.error(e);process.exitCode=1})
