import type {HomeFeed,HomeItem,HomeSection} from './types'

export type Chip = {kind:'magnet'|'cloud'|'online';label:string;title:string}
  | {kind:'quality';label:string;title:string}
export type Rating = {kind:'douban'|'imdb'|'mal'|'tmdb'|'heat';label:string;title:string}

const KINDS:Record<HomeItem['kind'],string>={movie:'电影',tv:'剧集',anime:'动漫',show:'综艺'}
const ORIGINS:Record<string,string>={yts:'YTS',eztv:'EZTV',mikan:'蜜柑计划',telegram:'Telegram',tmdb:'TMDB',douban:'豆瓣'}

export function kindLabel(item:HomeItem){return KINDS[item.kind]||'影视'}

export function homeItems(feed:HomeFeed){
  return [...feed.sections.flatMap(s=>[...s.items,...(s.more_items||[])]),...feed.featured]
}

export function cardTitle(item:HomeItem){
  const origins=item.origins?.map(key=>ORIGINS[key]||key).join('、')
  return [item.title,origins].filter(Boolean).join(' · ')
}

export function cardYear(item:HomeItem){
  if(item.year&&item.updated_year&&item.updated_year!==item.year){
    return `${item.year} 首播 · ${item.updated_year} 更新`
  }
  return item.year
}

/** Resource counts first, then quality labels. */
export function resourceChips(item:HomeItem):Chip[]{
  if(item.search_only)return []
  const counts=item.counts||{magnet:0,cloud:0,online:0}
  const chips:Chip[]=[]
  if(counts.magnet>0)chips.push({kind:'magnet',label:String(counts.magnet),title:`已收录 ${counts.magnet} 个磁力资源`})
  if(counts.cloud>0)chips.push({kind:'cloud',label:String(counts.cloud),title:`已收录 ${counts.cloud} 个网盘分享`})
  if(counts.online>0)chips.push({kind:'online',label:String(counts.online),title:`已收录 ${counts.online} 个在线播放源`})
  const quality=(item.qualities||[]).join(' ')
  if(quality)chips.push({kind:'quality',label:quality,title:'收录画质 '+quality})
  return chips
}

const ratingTitles={douban:'豆瓣评分',imdb:'IMDb 评分',mal:'MyAnimeList 评分',tmdb:'TMDB 评分'}
type ScoreKind=keyof typeof ratingTitles
function scoreLabel(kind:ScoreKind,value:number):Rating{
  return {kind,label:value.toFixed(1),title:ratingTitles[kind]}
}

export function ratingList(item:HomeItem):Rating[]{
  const list:Rating[]=[]
  for(const kind of Object.keys(ratingTitles) as ScoreKind[]){
    const value=item.ratings?.[kind]
    if(value)list.push(scoreLabel(kind,value))
  }
  if(item.heat)list.push({kind:'heat',label:item.heat,title:'评分人数'})
  return list
}

/** A Douban subject keeps its own identity even if a local release supplies artwork. */
export function openTarget(item:HomeItem):{media:{type:'movie'|'tv';id:number}}|{search:string}|{douban:HomeItem}{
  if(item.id.startsWith('douban/'))return {douban:item}
  return item.media?{media:item.media}:{search:item.title}
}

// A successful empty response has a timestamp. Only a missing first build can trigger a POST.
export function needsFirstBuild(feed:HomeFeed){
  return !feed.updated&&!feed.error&&!feed.refreshing
    &&!feed.featured.length&&!feed.sections.some(section=>section.items.length||section.more_items?.length)
}

export type HomeFilters={
  sort:'default'|'recent'|'rating'|'popular'|'year'
  resource:'all'|'indexed'|'magnet'|'cloud'
  quality:'all'|'4K'|'1080P'|'720P'|'DV'
  minRating:number
}
export const defaultFilters:HomeFilters={sort:'default',resource:'all',quality:'all',minRating:0}

export function hasSearchOnly(feed:HomeFeed|null){
  return !!feed&&homeItems(feed).some(item=>item.search_only)
}

export function requiresResources({resource,quality}:HomeFilters){
  return resource!=='all'||quality!=='all'
}

export function matchesFilters(item:HomeItem,filters:HomeFilters){
  if(rating(item)<filters.minRating)return false
  if(item.search_only)return !requiresResources(filters)
  const {resource,quality}=filters
  return (resource==='all'||resource==='indexed'||!!item.counts?.[resource])&&matchesQuality(item,quality)
}

const ratingOrder=['tmdb','douban','imdb','mal'] as const
function ratingKey(item:HomeItem){
  if(item.origins?.includes('douban')&&item.ratings?.douban)return 'douban'
  return ratingOrder.find(key=>item.ratings?.[key])
}

function rating(item:HomeItem){
  const key=ratingKey(item)
  return (key&&item.ratings?.[key])||0
}

/** Display the same source used by ranking, without rounding the value used for filtering. */
export function primaryRating(item:HomeItem):Rating|undefined{
  const key=ratingKey(item)
  const value=key&&item.ratings?.[key]
  return key&&value?scoreLabel(key,value):undefined
}

function matchesQuality(item:HomeItem,quality:HomeFilters['quality']){
  if(quality==='all')return true
  const tags=(item.qualities||[]).join(' ').toUpperCase()
  if(quality==='4K')return /4K|2160P/.test(tags)
  if(quality==='DV')return /\bDV\b|DOVI|DOLBY\s*VISION|杜比视界/.test(tags)
  return tags.includes(quality)
}

function voteCount(item:HomeItem){
  const heat=item.heat?.replaceAll(',','')||''
  return (parseFloat(heat)||0)*(heat.includes('万')?10000:1)
}

/** Keep the service's ranked order on ties. Filter the full set before slicing the visible posters. */
export function sectionItems(section:HomeSection,filters:HomeFilters){
  const all=[...section.items,...(section.more_items||[])]
  const result=all.filter(item=>matchesFilters(item,filters))
  if(filters.sort==='default')return result
  const metrics={
    recent:(item:HomeItem)=>item.search_only?-1:item.updated||0,
    year:(item:HomeItem)=>item.year||0,
    rating,
    popular:all.some(item=>item.popularity!=null)?(item:HomeItem)=>item.popularity??-1:voteCount,
  }
  const metric=metrics[filters.sort]
  return result.sort((a,b)=>metric(b)-metric(a))
}

export function updatedLabel(updated:number|null|undefined,now=Date.now()){
  if(!updated)return ''
  const minutes=Math.max(0,Math.floor((now-updated*1000)/60000))
  if(minutes<1)return '刚刚更新'
  if(minutes<60)return `${minutes} 分钟前更新`
  const hours=Math.floor(minutes/60)
  return hours<24?`${hours} 小时前更新`:new Date(updated*1000).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})+' 更新'
}
