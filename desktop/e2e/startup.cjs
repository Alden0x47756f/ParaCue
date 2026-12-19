const {openApp,wait}=require('./window.cjs')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
async function test(){
  const data=path.resolve(path.dirname(process.env.EMOTIONSCOPE_QA_EXE),'data')
  for(let i=1;i<=5;i++){
    const start=Date.now()
    const {page,rpc,quit,child,errors}=await openApp()
    try{
      await page.waitForFunction(()=>document.querySelector('.welcome button:not(:disabled)'),null,{polling:100,timeout:20000})
      const config=await rpc('settings')
      assert.equal(config.network,'local_only')
      const result=await rpc('capabilities')
      assert(Object.values(result.models).every(m=>m.ready))
      for(let j=0;j<15;j++)await Promise.all(['settings','sessions','http_status'].map(m=>rpc(m)))
      assert.deepEqual(errors,[])
      console.log('ready',i,Date.now()-start,'ms','all models verified')
    }catch(e){
      console.error((await page.locator('body').innerText()).slice(-155))
      throw e
    }finally{await quit()}
    assert.equal(child.exitCode,0)
    await wait(160)
    assert(!fs.existsSync(path.join(data,'control.json'))&&!fs.existsSync(path.join(data,'engine.json')),'endpoints still published')
  }
}
test().catch(e=>{console.error(e);process.exitCode=1})
