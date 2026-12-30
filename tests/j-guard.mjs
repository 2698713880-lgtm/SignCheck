// Self-contained synthetic tests. No model downloads, files or API calls.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {selectJ} from '../dist/engine/guard.js';
import {analyze,basic} from '../dist/engine/basic.js';

function locate(t,word,k) {
  const start=t.indexOf(word);
  assert.ok(start>=0,'test fixture has no such span');
  return {start,end:start+word.length,k};
}
const model=(t,word,label)=>({...locate(t,word),label});
const values=(t,xs)=>xs.map(x=>t.slice(x.start,x.end));
const pieces=(t,xs)=>xs.map(x=>[t.slice(x.start,x.end),x.k]);

test('an identifier takes precedence over any overlapping name or address proposal',()=>{
  const t='🏠新址北河市长丰路13号，电话18800001234，银行账户000000000123456789。';
  const base=[locate(t,'18800001234','机'),locate(t,'000000000123456789','卡')];
  const {items}=selectJ(t,base,[model(t,'电话18800001234','ORG'),model(t,'000000000123456789','ADDRESS')]);
  assert.ok(base.every(x=>items.includes(x)));
  const spans=basic(t);
  assert.ok(spans.some(x=>x.start===base[0].start&&x.end===base[0].end&&x.k==='机'));
  assert.ok(spans.some(x=>x.start===base[1].start&&x.end===base[1].end&&x.k==='卡'));
});

test('a contract role can be kept, an unsupported cut into an organisation cannot',()=>{
  const t='采购方青松网络服务有限公司与甲方签署补充条款。';
  const base=[locate(t,'采购方青松网络服务有限公司','企')];
  const {items,changed}=selectJ(t,base,[],[model(t,'青松网络服务有限公司','ORG')]);
  assert.ok(changed);
  assert.deepEqual(values(t,items),['青松网络服务有限公司']);
  const bad=selectJ(t,base,[],[model(t,'网络服务有限公司','ORG')]);
  // The independent role rule may still retain the role. The full
  // organisation must survive, even if the model only found its suffix.
  assert.deepEqual(values(t,bad.items),['青松网络服务有限公司']);
});

test('an unsupported model cut cannot shorten a person or remove a city name',()=>{
  const t='代办人为欧阳嘉一，联系地址北河市长丰路18号。';
  const base=[locate(t,'欧阳嘉一','人'),locate(t,'北河市长丰路18号','址')];
  const x=selectJ(t,base,[model(t,'欧阳嘉','PERSON'),model(t,'长丰路18号','ADDRESS')]);
  assert.deepEqual(x.items,base);
});

test('delivery words, change connectors and time remain outside the selected addresses',()=>{
  const t='下午三点送达青蒲市彩虹路89号更正为白棠市星火街12号。';
  const {items}=selectJ(t,[locate(t,t.slice(0,-1),'址')]);
  assert.deepEqual(values(t,items),['青蒲市彩虹路89号','白棠市星火街12号']);
  const t2='收货地点改到长河市浅云街17号。';
  assert.deepEqual(values(t2,selectJ(t2,[locate(t2,'改到长河市浅云街17号','址')],[model(t2,'长河市浅云街17号','ADDRESS')]).items),['长河市浅云街17号']);
});

test('guard never consumes the next protected span when extending an address',()=>{
  const t='地址临江区灯桥路12号门交付。';
  const base=[locate(t,'临江区灯桥路12号','址'),locate(t,'门','号')];
  assert.deepEqual(selectJ(t,base).items,base);
  assert.deepEqual(values(t,selectJ(t,base.slice(0,1)).items),['临江区灯桥路12号门']);
});

test('company alias preserved, signing roles and refund amounts stay readable',()=>{
  const t='甲方：星景科技（青州）有限公司（简称“星景科技”），星景科技退款280元。';
  const {spans}=analyze(t,[model(t,'280','ID_NUMBER')]);
  assert.deepEqual(values(t,spans),['星景科技（青州）有限公司','星景科技','星景科技']);
  assert.equal(new Set(spans.map(x=>x.tag)).size,1);
  const t2='💡采购方（盖章）星景科技有限公司，预算780元。';
  assert.deepEqual(pieces(t2,basic(t2)),[['星景科技有限公司','企']]);
});

test('role and verb screen keeps the intended person even across a UTF-16 surrogate',()=>{
  const t='📑联系人韩星远持授权书领取材料。';
  assert.deepEqual(values(t,selectJ(t,[locate(t,'韩星远持','人')],[model(t,'韩星远','PERSON')]).items),['韩星远']);
});

test('additional local institution rule fills an uncovered field without swallowing its heading',()=>{
  const t='银行账户名称为烟溪市金照艺术创作中心，开户信息另附。';
  const {spans,alerts}=analyze(t);
  assert.deepEqual(pieces(t,spans),[['烟溪市金照艺术创作中心','企']]);
  assert.ok(alerts.includes('替换范围变化，待核对'));
});

test('empty source, fullwidth numbers and mixed scripts retain original offsets',()=>{
  assert.deepEqual(analyze('  '),{spans:[],alerts:[]});
  const t='👨‍👩‍👧‍👦联系人：严景明，手机：１８６００００４３２１。';
  assert.deepEqual(pieces(t,basic(t)),[['严景明','人'],['１８６００００４３２１','机']]);
});
