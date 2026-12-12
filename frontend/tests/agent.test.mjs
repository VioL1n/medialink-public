import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source=await readFile(new URL('../src/agent.ts',import.meta.url),'utf8')
const {outputText}=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}})
const {displayMessage,draftPatch,latestTaskStatus}=await import('data:text/javascript;base64,'+Buffer.from(outputText).toString('base64'))

test('the transcript omits links, their identifiers and codes without hiding film preferences',()=>{
  for(const text of ['请保存 MAGNET:?xt=urn:btih:abc','https://115.com/s/abc?password=1234','115cdn.com/s/abc 口令 1234',
    'anxia.com/s/abc','访问码是1234','提取码 1234','password 1234','token=1234','btih:abc','https://example.test/abc']){
    assert.doesNotMatch(displayMessage(text),/1234|abc|:\/\//)
  }
  assert.equal(displayMessage('只要 4K，优先 115 分享'),'只要 4K，优先 115 分享')
})

test('a bare four-character share code is hidden only when a code was requested',()=>{
  assert.equal(displayMessage('a123',true),'已提供提取码')
  assert.equal(displayMessage('用a123重试',true),'已提供提取码')
  assert.equal(displayMessage('2014'),'2014')
  assert.equal(displayMessage('1080P',true),'1080P')
  assert.equal(displayMessage('星际穿越',true),'星际穿越')
})

test('polling keeps the assistant title and conceals raw links in provider errors',()=>{
  const status=latestTaskStatus({id:'1',title:'电影',progress:0,state:'queued'},
    {id:'1',title:'提取码 1234',progress:17,state:'needs_attention',error:'https://115.com/s/test'})
  assert.equal(status.progress,17)
  assert.equal(status.state,'needs_attention')
  assert.equal(status.title,'电影')
  assert.doesNotMatch(status.error,/115\.com/)
})

const draft={revision:5,target:'/movie',naming:{files:[
  {id:'movie',resolution:'1080P'},{id:'show',season_number:0,episode_number:1},
],excluded:[{id:'extra'}]}}

test('only changed fields go into a versioned patch, including explicit clears and season zero',()=>{
  assert.deepEqual(draftPatch(draft,'/movie',{movie:{resolution:'1080P'},show:{season_number:0},extra:{included:false}}),{revision:5})
  assert.deepEqual(draftPatch(draft,'/television',{movie:{resolution:null},show:{season_number:0,episode_number:3}}),{
    revision:5,target:'/television',files:[{id:'movie',resolution:null},{id:'show',episode_number:3}],
  })
})

test('file exclusions suppress stale overrides and previously excluded files can be restored',()=>{
  assert.deepEqual(draftPatch(draft,'/movie',{movie:{resolution:'2160P',included:false},extra:{included:true}}),{
    revision:5,files:[{id:'movie',included:false},{id:'extra',included:true}],
  })
  assert.deepEqual(draftPatch(draft,'/movie',{movie:{included:true}}),{revision:5})
})
