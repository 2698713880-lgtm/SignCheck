// Generate synthetic fixtures with tests/pdf_fixtures.py before running this test.
// Browser traffic is limited to static files from the local app.
const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const base='http://127.0.0.1:8769/'
const dir=process.argv[2]||'/private/tmp/signcheck-pdf-fixtures'
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,chromiumSandbox:true,
    args:['--disable-background-networking','--disable-extensions','--disable-sync','--no-first-run','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
  try{
    const ctx=await browser.newContext({serviceWorkers:'block',viewport:{width:1250,height:775}})
    const page=await ctx.newPage()
    const errors=[]
    page.setDefaultTimeout(30000)
    page.on('pageerror',e=>errors.push(e.message))
    await ctx.route('**/*',r=>{
      const req=r.request()
      if(req.url()===base+'api/status')return r.fulfill({json:{configured:{}}})
      if(!req.url().startsWith(base)||req.method()!=='GET'||req.url().includes('/api/')){
        errors.push('Unexpected network request')
        return r.abort()
      }
      return r.continue()
    })
    const click=k=>page.locator(`[data-a="${k}"]:visible`).first().click()
    await page.goto(base+'?v=pdf#chat')
    await page.waitForSelector('#msg')
    for(const [type,name,amount,count] of [['overlay','江明远','7820',2],['form','林知夏','6380',3],['mixed','叶青禾','9260',2]]){
      await page.setInputFiles('#files',dir+'/lease-'+type+'.pdf')
      if(type==='mixed'){
        await page.locator('#ocr,#maskedPreview').first().waitFor({timeout:100000})
        assert.equal(await page.locator('#ocr').count(),1,'mixed PDFs require OCR review')
        assert.match(await page.inputValue('#ocr'),/承租人：\s*叶青禾/)
        assert.match(await page.inputValue('#ocr'),/租金：\s*9260/)
        await click('read')
      }
      await page.waitForSelector('#maskedPreview')
      const info=await page.innerText('.pdf-info')
      assert(info.includes(count+' 处填写内容'))
      assert(info.startsWith((type==='overlay'?2:1)+' 页'))
      const masked=await page.textContent('#maskedPreview')
      assert(!masked.includes(name)&&masked.includes(amount))
      assert(!/基础规则/.test(await page.innerText('#active')))
      await click('expandCopy')
      assert(await page.locator('#maskedPreview').evaluate(el=>el.clientHeight>=el.scrollHeight-2))
      await click('expandCopy')
      await click('original')
      const text=await page.textContent('#modal .reviewText')
      assert(text.replace(/\s/g,'').includes('承租人：'+name))
      assert(text.replace(/\s/g,'').includes('租金：'+amount+'元'))
      assert.equal(text.split(name).length,2)
      assert.equal(text.split(amount).length,2)
      if(type==='form'){
        assert.match(text,/房屋地址：\s*云杉花园五号楼/)
        assert.match(text,/备注：\s*_{3,}/)
        assert(!/HIDDEN-|PASS-/.test(text))
      }
      if(type==='overlay'){
        assert.match(text,/车位费用另计/)
        assert.match(text,/末页交接清单/)
      }
      await click('close')
      await click('abort')
      console.log('Verified '+type+' PDF, local original, masked preview and expanded view')
    }
    assert.deepEqual(errors,[])
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})

