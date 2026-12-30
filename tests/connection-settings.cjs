// Exercise the actual loopback server with a fresh temporary tab.
// Only local settings are saved. Intercept ALL remote connection tests at browser request time.
const {chromium}=require('playwright'),assert=require('node:assert/strict')
;(async()=>{
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,chromiumSandbox:true,args:['--disable-background-networking','--disable-extensions','--disable-sync','--no-first-run','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
 const base='http://127.0.0.1:8769/'
 const p=await browser.newPage({viewport:{width:1240,height:820}})
 p.setDefaultTimeout(4000)
 const faults=[],saved=[],probes=[],others=[]
 p.on('pageerror',e=>faults.push(e.message))
 await p.route('**/*',async route=>{
  const req=route.request(),url=req.url()
  if(!url.startsWith(base)){others.push('outside');return route.abort()}
  if(req.method()==='POST'){
   const data=req.postDataJSON()
   if(url.endsWith('/probe')){
     probes.push(data.provider)
     return route.fulfill({json:{ok:true,message:'测试响应：已收到当前服务的连接检查。'}})
   }
   if(url.endsWith('/settings'))saved.push(data)
   else if(!url.endsWith('/status')&&!url.endsWith('/clear')){others.push('business');return route.abort()}
  }
  await route.continue()
 })
 try{
  await p.goto(base)
  const click=key=>p.locator(`[data-a="${key}"]`).first().click()
  const probe=async name=>{
    await click('probe:'+name)
    await p.locator('#result-'+name+'.good').waitFor()
  }
  const q='#QCC_API_KEY',pk='#PKULAW_TOKEN',ds='#DEEPSEEK_API_KEY'
  await click('settings')
  await p.fill('#model','invalid model')
  await p.fill(ds,'Bearer fixture-ds')
  await p.fill(q,'Authorization: Bearer fixture-qcc')
  await p.fill(pk,'https://mcp.pkulaw.com/console')
  await probe('qcc')
  assert.deepEqual(saved,[{QCC_API_KEY:'fixture-qcc'}])
  assert.equal(await p.inputValue(pk),'https://mcp.pkulaw.com/console')
  assert.equal(await p.inputValue(ds),'Bearer fixture-ds')
  await click('probe:pkulaw')
  await p.locator('#result-pkulaw.warn').waitFor()
  assert.match(await p.textContent('#result-pkulaw'),/网址/)
  assert.equal(saved.length,1);assert.equal(probes.length,1)
  await click('probe:deepseek')
  assert.match(await p.textContent('#result-deepseek'),/模型/)
  assert.equal(saved.length,1);assert.equal(probes.length,1)
  await p.fill('#model','deepseek-flash')
  await probe('deepseek')
  assert.deepEqual(saved.at(-1),{DEEPSEEK_API_KEY:'fixture-ds',DEEPSEEK_MODEL:'deepseek-flash'})
  await p.fill(pk,JSON.stringify({mcpServers:{law:{url:'https://apim-gateway.pkulaw.com/mcp-law/mcp',headers:{Authorization:'Bearer fixture-pku'}}}}))
  await probe('pkulaw')
  assert.deepEqual(saved.at(-1),{PKULAW_TOKEN:'fixture-pku'})
  assert.deepEqual(probes,['qcc','deepseek','pkulaw'])
  await p.fill(q,'fixture****')
  await p.fill(pk,'Bearer fixture-pku-2')
  await p.click('#settings [type="submit"]')
  await p.locator('#service-msg.warn').waitFor()
  assert.equal(saved.at(-1).PKULAW_TOKEN,'fixture-pku-2')
  assert(!saved.at(-1).QCC_API_KEY)
  await p.fill(q,'')
  await p.click('#settings [type="submit"]')
  await p.waitForSelector('#settings',{state:'detached'})
  await click('settings')
  assert.equal(await p.locator('#settings .pill.done').count(),3)
  await click('wipeKeys')
  await p.getByText(/已清除临时配置/).waitFor()
  assert.deepEqual(others,[]);assert.deepEqual(faults,[])
  console.log('All 3 independent checks passed. Invalid model and URL isolated. No outbound or paid requests.')
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})

