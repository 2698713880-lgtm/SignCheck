import test from 'node:test'
import assert from 'node:assert/strict'
import {pageLayout} from '../dist/reader/pdf-layout.js'

function run(str,x,y,width,hasEOL=false) {
  return {str,width,height:12,transform:[12,0,0,12,x,y],hasEOL}
}
test('late fragments return to the right field, even when a name exceeds the rule',()=>{
  const rows=[
    run('甲⽅（培训机构）\x01',29,605,100,true),
    run('名称：________________',29,585,143,true),
    run('联系⼈：________',29,546,102),run(' ',131,546,24),
    run('联系电话：________________',155,546,167,true),
    run('乙⽅（学员）',29,501,100,true),
    run('姓名：________________',29,482,143,true),
    run('尾段保留',30,46,48,true),
    run('13900001234',215,550,66),run('张三',89,550,24),
    run('叶青禾',67,486,36),run('虚构企业培训服务有限公司',66,589,144)
  ]
  const {text,restored}=pageLayout(rows).result()
  assert.equal(restored,4)
  assert.equal(text,'甲方（培训机构）\n名称：虚构企业培训服务有限公司\n联系人：张三 联系电话：13900001234\n乙方（学员）\n姓名：叶青禾\n尾段保留')
})
test('multiple rules and out-of-order glyphs keep their own character offsets',()=>{
  const {text,restored}=pageLayout([run('自______至______',0,500,104,true),
    run('2028',71,505,24),run('27',24,505,12),run('20',12,505,12)]).result()
  assert.equal(restored,2)
  assert.equal(text,'自2027至2028')
})
test('untouched blanks, ordinary wording and adjacent lines are preserved',()=>{
  const rows=[run('签订时间：________',0,600,112),run('年',112,600,12,true),
    run('下一行原文',67,583,60,true),run('收款账号：',0,560,60),run('________',60,560,60,true)]
  const {text,restored}=pageLayout(rows).result()
  assert.equal(restored,0)
  assert.equal(text,'签订时间：________年\n下一行原文\n收款账号：________')
})
test('visible on-page fields only, no hidden, password or signature metadata',()=>{
  const rows=[run('姓名：____________',10,500,116,true),run('备注：____________',10,470,116)]
  const widget={subtype:'Widget',fieldType:'Tx',rect:[46,497,126,520],fieldValue:'林小夏'}
  const hidden={...widget,rect:[46,467,126,490],fieldValue:'do-not-import'}
  const {text}=pageLayout(rows,[widget,{...hidden,hidden:true},{...hidden,annotationFlags:32},
    {...hidden,fieldFlags:8192},{...hidden,fieldType:'Sig'},{...hidden,subtype:'Text',contentsObj:{str:'private'}}]).result()
  assert.equal(text,'姓名：林小夏\n备注：____________')
})
test('two overlapping, conflicting values stay available for manual review',()=>{
  const {text,restored}=pageLayout([run('所属：____________',10,500,116,true),
    run('第一组',46,502,36,true),run('第二组',46,503,36,true)]).result()
  assert.equal(restored,0)
  assert.match(text,/第一组\n第二组/)
})
