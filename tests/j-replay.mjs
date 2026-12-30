// Optional offline replay for frozen synthetic v0.7 predictions only.
// node tests/j-replay.mjs /path/to/v0.7/experiment
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import assert from 'node:assert/strict';
import {selectJ} from '../dist/engine/guard.js';
import {analyze} from '../dist/engine/basic.js';
const dir=process.argv[2];
if(!dir) {
  console.log('Provide an unpacked v0.7 experiment directory to compare saved prediction spans.');
  process.exit(0);
}
const read=name=>JSON.parse(readFileSync(join(dir,name+'.json'),'utf8'));
const all=new Map(read('data').cases.map(x=>[x.plain,x]));
const print=process.argv.includes('--diff');
const positions=spans=>spans.map(x=>x.start+'-'+x.end).join(',');
const labeled=spans=>spans.map(x=>x.start+'-'+x.end+':'+x.k).join(',');
const check=(items,t)=>{
  let pos=0;
  for(const {start,end} of items){
    assert.ok(Number.isInteger(start)&&Number.isInteger(end)&&start>=pos&&end>start&&end<=t.length);
    pos=end;
  }
};
const groups={};
for(const key of ['a','b','replay']){
  const {R,J}=read(key+'-runs');
  const texts=read('base/'+key+'_plain');
  assert.equal(texts.length,J.length);
  assert.equal(texts.length,R.length);
  texts.forEach((t,i)=>{
    const x=all.get(t);
    const group=groups[x.group]??={rows:0,matched:0,fullMatched:0,ok:0,miss:0,extra:0,accidental:0,high:0};
    group.rows++;
    const r=R[i], previous=J[i].items;
    const {items}=selectJ(t,r.items,r.M,r.mini);
    const {spans,alerts}=analyze(t,r.M,r.mini);
    check(items,t);check(spans,t);
    const same=labeled(items)===labeled(previous);
    const full=positions(spans)===positions(previous);
    if(print&&(!same||!full)){
      const explain=sp=>sp.map(c=>t.slice(c.start,c.end)+'('+c.k+')').join('/');
      console.log(x.id, 'J:',explain(previous),same?'':'selection: '+explain(items),full?'':'engine: '+explain(spans));
    }
    for(const item of r.items.filter(v=>!['人','址','企'].includes(v.k)))
      assert.ok(items.includes(item),'protected field was replaced');
    const color=txt=>{
      const bit=new Uint8Array(t.length);
      for(const p of txt)bit.fill(1,p.start,p.end);
      return bit;
    };
    const truth=color(x.gold),masked=color(spans);
    const missing=x.gold.filter(o=>masked.slice(o.start,o.end).some((b,i)=>!b&&t[i+o.start].trim()));
    group.matched+=Number(same);
    group.fullMatched+=Number(full);
    group.ok+=Number(positions(spans)===positions(x.gold));
    group.miss+=Number(missing.length>0);
    group.extra+=Number(masked.some((b,j)=>b&&!truth[j]&&t[j].trim()));
    group.high+=missing.filter(o=>'证机卡'.includes(o.label)).length;
    group.accidental+=Number(missing.length>0&&!alerts.length);
  });
}
console.table(groups);
for(const group of Object.values(groups)){
  assert.equal(group.matched,group.rows,'J selector differs from the frozen baseline');
  assert.equal(group.high,0,'high-risk numeric field was exposed');
}
