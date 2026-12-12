<script setup lang="ts">
import {computed,onBeforeUnmount,ref,watch} from 'vue'
import {ArrowRight,ChevronDown,ChevronUp,Info,Loader2,Pause,Play,RefreshCw,RotateCcw,Search,Star} from 'lucide-vue-next'
import MediaImage from './MediaImage.vue'
import HomePosterGrid from './HomePosterGrid.vue'
import {defaultFilters,hasSearchOnly,kindLabel,matchesFilters,needsFirstBuild,openTarget,primaryRating,requiresResources,sectionItems,updatedLabel} from './homeFeed'
import type {HomeFeed,HomeItem,Media,RequestFn} from './types'

const props=defineProps<{request:RequestFn;enabled:boolean}>()
const emit=defineEmits<{open:[media:Pick<Media,'type'|'id'> & {homeCard?:HomeItem}];search:[title:string];douban:[item:HomeItem];settings:[]}>()
const feed=ref<HomeFeed|null>(null), refreshing=ref(false), error=ref('')
const active=ref(0), hovering=ref(false), now=ref(Date.now())
const paused=ref(window.matchMedia('(prefers-reduced-motion: reduce)').matches)
const showHelp=ref(false)
const filters=ref({...defaultFilters})
const hasLiveTitles=computed(()=>hasSearchOnly(feed.value))
const featured=computed(()=>(feed.value?.featured||[]).filter(item=>matchesFilters(item,filters.value)))
const hero=computed(()=>featured.value[active.value])
const heroScore=computed(()=>hero.value&&primaryRating(hero.value))
const missingBackdrops=ref(new Set<string>())
const wideImage=computed(()=>{
  const url=hero.value?.backdrop
  return url&&!missingBackdrops.value.has(url)?url:undefined
})
function backdropError(event:Event){
  const image=event.target
  if(wideImage.value&&image instanceof HTMLImageElement&&image.getAttribute('src')===wideImage.value){
    missingBackdrops.value.add(wideImage.value)
  }
}
function heroTags(item:HomeItem,compact=false){
  const kind=kindLabel(item)
  const tags=item.tags.filter(tag=>tag!==kind)
  if(compact)return [item.year,...tags.slice(0,2)].filter(Boolean).join(' · ')||kind
  return [kind,item.year,...tags.slice(0,3)].filter(Boolean).join(' · ')
}
const expanded=ref<Record<string,boolean>>({})
const hasSections=computed(()=>feed.value?.sections.some(section=>section.items.length||section.more_items?.length))
const sections=computed(()=>(feed.value?.sections||[]).map(section=>{
  const items=sectionItems(section,filters.value)
  return {...section,total:items.length,items:expanded.value[section.key]?items:items.slice(0,12)}
}).filter(section=>section.total>0))
const isFiltered=computed(()=>requiresResources(filters.value)||filters.value.minRating>0)
const empty=computed(()=>!feed.value?.featured.length&&!hasSections.value)
const busy=computed(()=>refreshing.value||feed.value?.refreshing)
const douban=computed(()=>!!feed.value?.source_updates?.douban)
const updateText=computed(()=>{
  if(busy.value)return '正在更新'
  if(feed.value?.pending)return '等待更新'
  return [feed.value?.stale?'缓存':'',updatedLabel(feed.value?.updated,now.value)].filter(Boolean).join(' · ')
})
watch(filters,()=>expanded.value={},{deep:true})
watch(featured,items=>{if(active.value>=items.length)active.value=0})
watch(hasLiveTitles,available=>{
  if(!available&&filters.value.resource==='indexed')filters.value.resource='all'
})
function reset(){filters.value={...defaultFilters}}

let rotation:number|undefined, clock:number|undefined, poll:number|undefined
let request:AbortController|null=null, attemptedBuild=false
function stopPolling(){
  clearInterval(rotation)
  clearInterval(clock)
  clearTimeout(poll)
}
function cancelRequest(){
  request?.abort()
  request=null
}
async function load(force=false){
  if(!props.enabled||refreshing.value||(force&&busy.value))return
  clearTimeout(poll)
  cancelRequest()
  const controller=new AbortController()
  request=controller
  refreshing.value=force
  if(force)attemptedBuild=true
  error.value=''
  try{
    const next=await props.request<HomeFeed>(force?'/home/refresh':'/home',force?'POST':'GET',undefined,controller.signal)
    if(controller.signal.aborted)return
    feed.value=next
    if(force){active.value=0;missingBackdrops.value.clear()}
    if(props.enabled&&!attemptedBuild&&needsFirstBuild(next)){
      request=null
      void load(true)
      return
    }
  }catch(e:any){
    if(!controller.signal.aborted)error.value=e.message
  }finally{
    if(controller===request){
      request=null
      refreshing.value=false
      // Only re-read the cache during scheduled refreshes.
      // A failed or empty refresh waits for the regular backend retry or a manual retry.
      const wait=error.value?60000:(feed.value?.refreshing||feed.value?.pending)?5000:300000
      if(props.enabled)poll=window.setTimeout(()=>load(),wait)
    }
  }
}
function open(item:HomeItem){
  const target=openTarget(item)
  if('douban' in target)emit('douban',target.douban)
  else if('media' in target)emit('open',{...target.media,homeCard:item})
  else emit('search',target.search)
}
function openHero(){if(hero.value)open(hero.value)}
function rotate(){if(!paused.value&&!hovering.value&&featured.value.length>1)active.value=(active.value+1)%featured.value.length}

watch(()=>props.enabled,enabled=>{
  stopPolling()
  if(!enabled){
    // Let a requested build finish when switching pages. Never start a second one on return.
    if(!refreshing.value)cancelRequest()
    return
  }
  now.value=Date.now()
  hovering.value=false
  void load()
  rotation=window.setInterval(rotate,7000)
  clock=window.setInterval(()=>now.value=Date.now(),60000)
},{immediate:true})
onBeforeUnmount(()=>{stopPolling();cancelRequest()})
</script>

<template>
  <div class="home-feed">
    <div v-if="error||feed?.error" class="cinema-notice" role="alert">
      <span>{{error||('暂时无法更新：'+feed?.error)}}<template v-if="feed?.updated">，正在显示 {{updatedLabel(feed.updated,now)}} 的内容</template></span>
      <button :disabled="busy" @click="load(true)">重试</button><button @click="emit('settings')">设置</button>
    </div>
    <div v-else-if="feed?.warnings?.length" class="cinema-notice" role="status">
      <span>部分来源暂时不可用：{{feed.warnings.join('；')}}</span>
      <button :disabled="busy" @click="load(true)">重试</button><button @click="emit('settings')">设置</button>
    </div>
    <div v-if="hero" class="home-hero" :class="{multiple:featured.length>1}"
      @pointerenter="hovering=$event.pointerType==='mouse'" @pointerleave="hovering=false">
      <button class="home-hero-main" :class="{'poster-hero':douban&&!wideImage}" :aria-label="hero.title+'，'+(hero.search_only?'实时搜，':'')+(hero.media?'查看详情':'搜索资源')" @click="openHero"
        @focus="($event.target as HTMLElement).matches(':focus-visible') && (paused=true)">
        <MediaImage class="home-backdrop" :src="wideImage||hero.poster||undefined" :alt="hero.title" eager @error.capture="backdropError"/>
        <MediaImage v-if="douban&&!wideImage&&hero.poster" class="hero-poster" :src="hero.poster" alt="" aria-hidden="true" eager/>
        <span class="home-hero-copy">
          <span class="home-hero-meta">
            <span v-if="heroScore" class="home-rating" :title="heroScore.title"><Star :size="13" fill="currentColor"/>{{heroScore.label}}<template v-if="douban&&heroScore.kind==='tmdb'"> TMDB</template></span>
            <span v-if="hero.search_only" class="home-live"><Search :size="13" aria-hidden="true"/>实时搜</span>
            <span>{{heroTags(hero)}}</span>
          </span>
          <strong>{{hero.title}}</strong>
          <span v-if="hero.overview||hero.credits" class="home-hero-overview">{{hero.overview||hero.credits}}</span>
          <span class="cinema-button">{{hero.media?'查看详情':'搜索资源'}} <ArrowRight :size="16"/></span>
        </span>
      </button>
      <template v-if="featured.length>1">
        <div class="home-featured" role="group" aria-label="切换推荐影片" @focusin="paused=true">
          <button v-for="(item,index) in featured" :key="item.id" :title="item.title+(item.search_only?' · 实时搜':'')" :aria-pressed="index===active"
            @click="index===active?open(item):active=index">
            <MediaImage :src="item.poster||undefined" :alt="item.title" aria-hidden="true"/>
            <span><strong><template v-if="item.search_only"><Search :size="13" aria-hidden="true"/><span class="sr-only">实时搜</span></template>{{item.title}}</strong><small>{{heroTags(item,true)}}</small></span>
          </button>
        </div>
        <button class="home-rotation" :aria-label="paused?'继续轮播':'暂停轮播'" @click="paused=!paused">
          <component :is="paused?Play:Pause" :size="13" fill="currentColor"/>
        </button>
      </template>
    </div>
    <div v-if="feed" class="home-toolbar">
      <div v-if="hasSections||hasLiveTitles" class="discovery-selects" role="group" aria-label="筛选首页影片">
        <select v-model="filters.sort" aria-label="首页排序">
          <option value="default">{{douban?'豆瓣榜单':'热门优先'}}</option><option value="recent">资源更新</option>
          <option value="rating">评分最高</option><option value="popular">热度最高</option>
          <option value="year">上映年份</option>
        </select>
        <select v-model="filters.resource" aria-label="首页资源类型">
          <option value="all">全部资源</option><option v-if="hasLiveTitles" value="indexed">只看已收录</option>
          <option value="cloud">115 分享</option><option value="magnet">磁力链接</option>
        </select>
        <select v-model="filters.quality" aria-label="首页画质">
          <option value="all">全部画质</option><option value="4K">4K</option>
          <option value="1080P">1080P</option><option value="720P">720P</option><option value="DV">杜比视界</option>
        </select>
        <select v-model="filters.minRating" aria-label="首页最低评分">
          <option :value="0">全部评分</option>
          <option v-for="score in [6,7,8,9]" :key="score" :value="score">{{score}} 分以上</option>
        </select>
      </div>
      <button v-if="isFiltered||filters.sort!=='default'" class="home-reset" @click="reset"><RotateCcw :size="13"/>重置</button>
      <span class="home-updated">
        <span role="status">{{douban?'自建首页 · 豆瓣热门':'自建首页'}}<template v-if="updateText"> · {{updateText}}</template></span>
        <button class="icon-button" title="来源与排序说明" aria-label="来源与排序说明" :aria-expanded="showHelp" aria-controls="home-help" @click="showHelp=!showHelp"><Info :size="15"/></button>
        <button class="icon-button" :disabled="busy" title="立即更新" aria-label="立即更新" @click="load(true)"><RefreshCw :size="15" :class="{spin:busy}"/></button>
      </span>
      <div v-show="showHelp" id="home-help" class="home-help">
        <p v-if="douban">热门电影、剧集、动漫和综艺按豆瓣榜单顺序展示，每 30 分钟更新。最近更新按近 14 天的资源收录时间排列。</p>
        <p v-else>热门优先从近 14 天已收录的影片、TMDB 周榜及近期华语和日韩作品中选片，综合热度、评分人数和资源更新时间排序。</p>
        <p v-if="hasLiveTitles">“实时搜”表示首页暂无收录记录。打开详情后会用已启用的来源查找资源，可能没有结果。</p>
        <p v-if="douban&&feed.source_updates?.local">豆瓣榜单{{updatedLabel(feed.source_updates.douban,now)}} · 本地索引{{updatedLabel(feed.source_updates.local,now)}}</p>
        <p>海报显示已收录的资源数量，实际命中以详情页为准。</p>
        <p v-if="douban">榜单优先显示豆瓣评分，热度按评分人数排序。播出进度来自豆瓣，已收录的资源进度另行标注。点击作品按片名搜索，无需匹配 TMDB。</p>
        <p v-else>评分优先使用 TMDB，缺少时依次使用豆瓣、IMDb、MAL。热度优先使用 TMDB，整栏缺少热度时按评分人数排序。</p>
      </div>
    </div>
    <section v-for="section in sections" :key="section.key" class="home-section">
      <div class="home-section-heading">
        <h2>{{douban?section.title:kindLabel(section.items[0])}}
          <small>{{section.total}} 部<template v-if="section.stale"> · 缓存 · {{updatedLabel(section.updated,now)}}</template></small>
        </h2>
        <button v-if="section.total>12" class="home-more" :aria-expanded="!!expanded[section.key]" :aria-controls="'home-grid-'+section.key" @click="expanded[section.key]=!expanded[section.key]">
          {{expanded[section.key]?'收起':'查看更多'}}<component :is="expanded[section.key]?ChevronUp:ChevronDown" :size="15"/>
        </button>
      </div>
      <HomePosterGrid :id="'home-grid-'+section.key" :items="section.items" @open="open"/>
    </section>
    <div v-if="!sections.length&&(hasSections||(hasLiveTitles&&!hero))" class="browse-empty">
      <h2>没有符合条件的影片</h2>
      <button class="cinema-button secondary" @click="reset">清空筛选</button>
    </div>
    <div v-else-if="empty&&(!feed||busy)&&!error" class="cinema-loading"><Loader2 class="spin" :size="24"/>正在加载热门推荐和最近更新</div>
    <div v-else-if="empty&&!error&&!feed?.error" class="cinema-loading">暂时没有新收录的资源</div>
  </div>
</template>
