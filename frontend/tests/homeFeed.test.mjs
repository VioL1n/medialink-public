import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source=await readFile(new URL('../src/homeFeed.ts',import.meta.url),'utf8')
const {outputText}=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}})
const {resourceChips,ratingList,primaryRating,openTarget,updatedLabel,kindLabel,cardTitle,cardYear,defaultFilters,needsFirstBuild,sectionItems,hasSearchOnly}=await import('data:text/javascript;base64,'+Buffer.from(outputText).toString('base64'))
const item=(extra={})=>({id:'movie/42',detail:'',kind:'movie',title:'魔法情缘',tags:[],...extra})

test('resource chips skip empty counts and join quality labels',()=>{
  const chips=resourceChips(item({counts:{magnet:36,cloud:193,online:0},qualities:['4K','BD']}))
  assert.deepEqual(chips.map(chip=>[chip.kind,chip.label]),[['magnet','36'],['cloud','193'],['quality','4K BD']])
  assert.deepEqual(resourceChips(item()),[])
})

test('ratings keep source order and show heat as given',()=>{
  const list=ratingList(item({ratings:{douban:5.1,imdb:6,mal:7.45},heat:'1.9万'}))
  assert.deepEqual(list.map(rating=>rating.label),['5.1','6.0','7.5','1.9万'])
  assert.deepEqual(ratingList(item()),[])
  const local=ratingList(item({ratings:{tmdb:8.25,imdb:7.5},heat:'2876'}))
  assert.deepEqual(local.map(rating=>[rating.kind,rating.label]),[['imdb','7.5'],['tmdb','8.3'],['heat','2876']])
})

test('the main score matches the rating filter, skipping missing scores and vote counts',()=>{
  const movie=item({ratings:{tmdb:6.99,douban:7.4,imdb:7.5,mal:7.6},heat:'8.8万'})
  assert.deepEqual(primaryRating(movie),{kind:'tmdb',label:'7.0',title:'TMDB 评分'})
  assert.deepEqual(sectionItems({items:[movie]},{...defaultFilters,minRating:7}),[])
  movie.ratings.tmdb=0
  assert.equal(primaryRating(movie).kind,'douban')
  delete movie.ratings.douban
  assert.equal(primaryRating(movie).kind,'imdb')
  delete movie.ratings.imdb
  assert.equal(primaryRating(movie).kind,'mal')
  delete movie.ratings.mal
  assert.equal(primaryRating(movie),undefined)
  assert.equal(primaryRating(item()),undefined)
})

test('linked titles open details and others search by title',()=>{
  assert.deepEqual(openTarget(item({media:{type:'movie',id:42}})),{media:{type:'movie',id:42}})
  assert.deepEqual(openTarget(item({media:null})),{search:'魔法情缘'})
  assert.equal(kindLabel(item({kind:'anime'})),'动漫')
})

test('update time is relative for the last day',()=>{
  const now=Date.UTC(2026,9,16,12)
  assert.equal(updatedLabel(null,now),'')
  assert.equal(updatedLabel(now/1000-20,now),'刚刚更新')
  assert.equal(updatedLabel(now/1000-25*60,now),'25 分钟前更新')
  assert.equal(updatedLabel(now/1000-3*3600,now),'3 小时前更新')
})

test('initial build is never forced for a cached empty page, a refresh in progress or a failure',()=>{
  const initial={source:'local',status:'ready',refreshing:false,featured:[],sections:[]}
  assert.equal(needsFirstBuild(initial),true)
  assert.equal(needsFirstBuild({...initial,updated:100}),false)
  assert.equal(needsFirstBuild({...initial,refreshing:true}),false)
  assert.equal(needsFirstBuild({...initial,featured:[item()]}),false)
  assert.equal(needsFirstBuild({...initial,error:'刷新失败'}),false)
  assert.equal(needsFirstBuild({...initial,sections:[{items:[item()]}]}),false)
})

test('filters include the reserve posters before slicing and preserve trusted order by default',()=>{
  const primary=Array.from({length:12},(_,i)=>item({id:String(i),counts:{magnet:1},qualities:['1080P']}))
  const reserve=item({id:'extra',counts:{cloud:1},ratings:{tmdb:8.1},qualities:['2160p','DV']})
  const section={items:primary,more_items:[reserve]}
  assert.deepEqual(sectionItems(section,defaultFilters),[...primary,reserve])
  for(const quality of ['4K','DV']){
    assert.deepEqual(sectionItems(section,{...defaultFilters,resource:'cloud',quality,minRating:8}),[reserve])
  }
  assert.deepEqual(sectionItems(section,{...defaultFilters,resource:'magnet',quality:'1080P'}),primary)
  assert.deepEqual(sectionItems(section,{...defaultFilters,quality:'720P'}),[])
  assert.equal(sectionItems(section,{...defaultFilters,sort:'rating'})[0],reserve)
  assert.equal(section.items.length,12)
  assert.equal(section.items[0].id,'0')
})

test('sort by primary rating, release year, resource time, popularity, and fallback vote count',()=>{
  const first=item({id:'A',ratings:{tmdb:6.1,imdb:9.9},year:2023,updated:200,popularity:8,heat:'1.2万'})
  const second=item({id:'B',ratings:{douban:8},year:2022,updated:300,popularity:30,heat:'3000'})
  const third=item({id:'C',ratings:{imdb:7},year:2026})
  const section={items:[first,second,third]}
  const ids=sort=>sectionItems(section,{...defaultFilters,sort}).map(it=>it.id).join('')
  assert.equal(ids('recent'),'BAC')
  assert.equal(ids('rating'),'BCA')
  assert.equal(ids('year'),'CAB')
  assert.equal(ids('popular'),'BAC')
  assert.deepEqual(sectionItems(section,{...defaultFilters,minRating:7}),[second,third])
  delete first.popularity
  delete second.popularity
  assert.equal(ids('popular'),'ABC')
  assert.equal(ids('default'),'ABC')
})

test('card metadata distinguishes first air from last update and explains counts',()=>{
  assert.equal(cardTitle(item({origins:['telegram','mikan']})),'魔法情缘 · Telegram、蜜柑计划')
  assert.equal(cardYear(item({year:2023,updated_year:2026})),'2023 首播 · 2026 更新')
  assert.equal(cardYear(item({year:2026,updated_year:2026})),2026)
  assert.equal(resourceChips(item({counts:{magnet:4}}))[0].title,'已收录 4 个磁力资源')
})

test('TMDB recommendations open details without promising indexed releases',()=>{
  const media={type:'movie',id:42}
  const live=item({search_only:true,origins:['tmdb'],media})
  assert.equal(cardTitle(live),'魔法情缘 · TMDB')
  assert.deepEqual(openTarget(live),{media})
  assert.deepEqual(resourceChips(live),[])
  assert.deepEqual(resourceChips({...live,counts:{magnet:2},qualities:['4K']}),[])
  assert.equal(hasSearchOnly(null),false)
  assert.equal(hasSearchOnly({featured:[],sections:[{items:[item()]}]}),false)
  assert.equal(hasSearchOnly({featured:[live],sections:[]}),true)
  assert.equal(hasSearchOnly({featured:[],sections:[{items:[],more_items:[live]}]}),true)
})

test('live titles keep server order but sort after undated releases and never match resource filters',()=>{
  const live=item({search_only:true,ratings:{tmdb:8.3},popularity:120})
  const undated=item({id:'old',counts:{magnet:1},qualities:['4K']})
  const recent=item({id:'new',counts:{cloud:2},updated:200})
  const section={items:[live,undated],more_items:[recent]}
  const filter=choices=>sectionItems(section,{...defaultFilters,...choices})
  assert.deepEqual(filter({}),[live,undated,recent])
  assert.deepEqual(filter({sort:'recent'}),[recent,undated,live])
  assert.deepEqual(filter({sort:'popular',minRating:8}),[live])
  assert.deepEqual(filter({resource:'indexed'}),[undated,recent])
  assert.deepEqual(filter({resource:'cloud'}),[recent])
  assert.deepEqual(filter({resource:'magnet'}),[undated])
  assert.deepEqual(filter({quality:'4K'}),[undated])
  assert.deepEqual(sectionItems({items:[live]},{...defaultFilters,resource:'indexed'}),[])
})

test('Douban keeps its own route, rating, and order even with a local resource link',()=>{
  const movie=item({id:'douban/123',origins:['douban','yts'],media:{type:'movie',id:42},
    ratings:{tmdb:8.9,douban:7.2},heat:'125'})
  const show=item({id:'douban/124',kind:'show',origins:['douban'],search_only:true,ratings:{},heat:'202'})
  assert.equal(kindLabel(show),'综艺')
  assert.deepEqual(openTarget(movie),{douban:movie})
  assert.deepEqual(openTarget(show),{douban:show})
  assert.equal(primaryRating(movie).kind,'douban')
  const s={items:[movie,show]}
  assert.deepEqual(sectionItems(s,defaultFilters),[movie,show])
  assert.deepEqual(sectionItems(s,{...defaultFilters,minRating:8}),[])
  assert.deepEqual(sectionItems(s,{...defaultFilters,sort:'popular'}),[show,movie])
  assert.deepEqual(sectionItems(s,{...defaultFilters,resource:'indexed'}),[movie])
})
