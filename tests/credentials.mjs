import {test} from 'node:test'
import assert from 'node:assert/strict'
import {credential,modelName} from '../dist/credentials.mjs'
test('plain, Bearer and exported values',()=>{
 for(const p of ['deepseek','qcc','pkulaw']){
   for(const v of ['demo-key','\ufeff"demo-key"\u200b',' Bearer demo-key ', 'authorization: BEARER   demo-key', 'API Key: demo-key', 'Authorization： "Bearer demo-key"']){
     assert.equal(credential(p,v),'demo-key')
   }
 }
 assert.equal(credential('qcc','export QCC_API_KEY="demo-key"'),'demo-key')
 assert.throws(()=>credential('pkulaw','export QCC_API_KEY="demo-key"'))
})
test('pasted server configuration selects matching vendor without trusting endpoints',()=>{
 const config=JSON.stringify({mcpServers:{
  company:{url:'https://agent.qcc.com/mcp/company/stream',headers:{authorization:'Bearer qcc-fixture'}},
  law:{url:'https://apim-gateway.pkulaw.com/mcp-law/mcp',headers:{Authorization:'Bearer pku-fixture'}}}})
 assert.equal(credential('qcc',config),'qcc-fixture')
 assert.equal(credential('pkulaw',config),'pku-fixture')
 assert.throws(()=>credential('deepseek',config))
 assert.throws(()=>credential('qcc',config.replace('agent.qcc.com/','agent.qcc.com.test.invalid/')))
 assert.throws(()=>credential('qcc',config.replace('/company/','/unified/')))
 assert.throws(()=>credential('qcc',JSON.stringify({apiKey:'key-one',headers:{Authorization:'Bearer key-two'}})))
})
test('URLs, hidden characters, truncated credentials and templates are rejected without echoing',()=>{
 for(const x of ['https://agent.qcc.com/mcp/company/stream','https://agent.qcc.com/mcp/unified/stream','one two','masked...','demo****','<API_KEY>','Bearer','sk-\u0000bad','{"apiKey":"', '${API_KEY}']){
   assert.throws(()=>credential('qcc',x),e=>!e.message.includes(x))
 }
})
test('model is validated only when relevant',()=>{
 for(const m of ['DeepSeek V4.1 Flash','deepseek-flash',''])assert.equal(modelName(m),'deepseek-flash')
 assert.equal(modelName('deepseek-v4-pro'),'deepseek-v4-pro')
 assert.throws(()=>modelName('not a model'))
})

