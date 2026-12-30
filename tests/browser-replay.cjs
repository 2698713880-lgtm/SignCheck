// Regression only. The only input required is the previous offline report of synthetic cases.
// NODE_PATH=... node tests/browser-replay.cjs ../*v0.7.html
const {chromium}=require('playwright'),fs=require('fs'),assert=require('node:assert/strict')
const cases=JSON.parse(fs.readFileSync(process.argv[2],'utf8').split('<script id="source" type="application/json">')[1].split('</script>')[0]).cases
;(async()=>{
 const b=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,chromiumSandbox:true,args:['--disable-background-networking','--disable-extensions','--disable-sync','--no-first-run','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
 const p=await b.newPage(),origin='http://127.0.0.1:8769/'
 const hits=[]
 p.on('request',r=>{if(r.method()!=='GET'||!r.url().startsWith(origin))hits.push(r.url())})
 try{
  await p.goto(origin+'mask.html')
  await p.waitForSelector('#model.ready')
  const runs=await p.evaluate(async texts=>{
    const model=new Worker('/engine/worker.js',{type:'module'})
    const results=[]
    for(const text of texts){
      results.push(await new Promise((ok,bad)=>{
        model.onmessage=({data:d})=>{if(d.type==='result')ok(d);if(d.type==='error')bad(Error('model failed'))}
        model.onerror=bad
        model.postMessage({id:results.length,type:'scan',text})
      }))
    }
    model.terminate()
    return results
  },cases.map(x=>x.plain))
  const stats={}
  const offsets=xs=>xs.map(x=>x.start+'-'+x.end).join(',')
  for(const [i,t] of cases.entries()){
   const r=runs[i],s=stats[t.group]??={n:0,exact:0,miss:0,unflaggedMiss:0,over:0}
   const bit=xs=>{
     let out=new Uint8Array(t.plain.length)
     for(let x of xs)out.fill(1,x.start,x.end)
     return out
   }
   const golden=bit(t.gold),masked=bit(r.spans)
   const leak=golden.some((v,j)=>v&&!masked[j]&&t.plain[j].trim())
   s.n++;s.exact+=Number(offsets(t.gold)===offsets(r.spans));s.miss+=Number(leak)
   s.unflaggedMiss+=Number(leak&&!r.alerts.length)
   s.over+=Number(masked.some((v,j)=>v&&!golden[j]&&t.plain[j].trim()))
  }
  assert.equal(runs.length,cases.length)
  assert.deepEqual(hits,[])
  console.table(stats)
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})

