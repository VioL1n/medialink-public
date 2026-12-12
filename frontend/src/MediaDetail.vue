<script setup lang="ts">
import {computed,onBeforeUnmount,ref,watch} from 'vue'
import {ArrowLeft,ChevronDown,Film,Loader2,Star} from 'lucide-vue-next'
import MediaImage from './MediaImage.vue'
import ResourceSearch from './ResourceSearch.vue'
import {homeItems,ratingList} from './homeFeed'
import type {HomeFeed,HomeItem,Media,RequestFn,Resource,SearchSource} from './types'

const props=defineProps<{
  request:RequestFn;type:'movie'|'tv';id:number;sources:SearchSource[];configured:boolean
  homeCard?:HomeItem
}>()
const emit=defineEmits<{choose:[resource:Resource];open:[media:Media];back:[];settings:[];unauthorized:[]}>()
const media=ref<Media|null>(null), loading=ref(false), error=ref(''), season=ref('all')
const fallbackCard=ref<HomeItem>()
const card=computed(()=>{
  const item=fallbackCard.value??props.homeCard
  return item?.media?.type===props.type&&item.media.id===props.id?item:undefined
})
const marks={tmdb:'TMDB',douban:'豆瓣',imdb:'IMDb',mal:'MAL',heat:'评分人数'}
const scoreOrder=['tmdb','douban','imdb','mal']
const scores=computed(()=>{
  const detail=media.value
  if(!detail)return []
  const item:HomeItem=card.value??{id:detail.type+'/'+detail.id,detail:'',kind:detail.type,title:detail.title,tags:[]}
  const ratings={...item.ratings}
  if(detail.rating)ratings.tmdb=detail.rating
  return ratingList({...item,ratings}).filter(r=>r.kind!=='heat')
    .sort((a,b)=>scoreOrder.indexOf(a.kind)-scoreOrder.indexOf(b.kind))
})
const alternateTitles=computed(()=>{
  const item=media.value
  return [...new Set([item?.english_title,item?.original_title].filter(t=>t&&t!==item?.title))].join(' · ')
})
const lengthLabel=computed(()=>{
  const item=media.value
  if(!item)return ''
  if(item.type==='movie')return item.runtime?item.runtime+' 分钟':''
  return [item.season_count&&item.season_count+' 季',item.episode_count&&item.episode_count+' 集']
    .filter(Boolean).join(' · ')
})

const synopsis=ref<HTMLElement>(), expanded=ref(false), canExpand=ref(false)
watch(synopsis,(el,_,onCleanup)=>{
  if(!el)return
  const observer=new ResizeObserver(()=>{
    canExpand.value=el.scrollHeight>3*parseFloat(getComputedStyle(el).lineHeight)+1
  })
  observer.observe(el)
  onCleanup(()=>observer.disconnect())
},{flush:'post'})

async function cachedCard(type:Media['type'],id:number){
  const feed=await props.request<HomeFeed>('/home').catch(()=>null)
  if(!feed)return
  return homeItems(feed).find(item=>item.media?.type===type&&item.media.id===id)
}

let generation=0
async function load(){
  const token=++generation, {type,id}=props
  media.value=null;season.value='all';loading.value=true;error.value=''
  fallbackCard.value=undefined;expanded.value=false;canExpand.value=false
  // A direct link has no selected poster. Resolve its search scope before auto-search starts.
  const lookup=props.sources.length&&!card.value?cachedCard(type,id):undefined
  try{
    const [data,item]=await Promise.all([props.request<Media>(`/tmdb/${type}/${id}`),lookup])
    if(token!==generation)return
    if(item?.search_only)fallbackCard.value=item
    media.value=data
  }catch(e:any){
    if(token!==generation)return
    error.value=e.message
    if(e.status===401)return
    const item=await (lookup??cachedCard(type,id))
    if(token!==generation||!item)return
    fallbackCard.value=item
    media.value={type,id,title:item.title,votes:0,overview:item.overview||'',year:item.year??undefined,
      english_title:item.english_title??undefined,poster:item.poster??undefined,backdrop:item.backdrop??undefined}
  }finally{
    if(token===generation)loading.value=false
  }
}
watch(()=>[props.type,props.id],load,{immediate:true})
onBeforeUnmount(()=>generation++)
</script>

<template>
  <section class="cinema-page media-detail">
    <button class="cinema-back" @click="emit('back')"><ArrowLeft :size="16"/>返回海报墙</button>
    <div v-if="loading" class="cinema-loading"><Loader2 class="spin" :size="22"/>正在载入影片资料</div>
    <div v-else-if="error&&!media" class="cinema-setup">
      <Film :size="32"/><h2>影片资料暂不可用</h2><p>{{error}}</p>
      <button class="cinema-button" @click="load">重新加载</button>
      <button class="cinema-button secondary" @click="emit('settings')">设置</button>
    </div>
    <template v-else-if="media">
      <div v-if="error" class="cinema-notice" role="alert">
        <span>TMDB 资料加载失败，正在显示首页卡片。仍可在下方搜索资源。{{error}}</span>
        <button @click="load">重试加载资料</button>
      </div>
      <header class="detail-hero">
        <MediaImage v-if="media.backdrop||card?.backdrop" class="detail-backdrop" :src="media.backdrop||card?.backdrop||undefined" alt="" aria-hidden="true" eager/>
        <div class="detail-shade" aria-hidden="true"/>
        <MediaImage class="detail-poster" :src="media.poster||card?.poster||undefined" :alt="media.title" eager/>
        <div class="detail-copy">
          <div class="detail-kicker">
            <span>{{card?.kind==='anime'?'动漫':media.type==='movie'?'电影':'剧集'}}</span>
            <span v-if="media.year">{{media.year}}</span>
            <span v-if="lengthLabel">{{lengthLabel}}</span>
          </div>
          <h1>{{media.title}}</h1>
          <p v-if="alternateTitles" class="detail-alias">{{alternateTitles}}</p>
          <div class="detail-facts">
            <div v-if="scores.length" class="detail-scores" aria-label="影片评分">
              <span v-for="(score,i) in scores" :key="score.kind" :title="score.title">
                <Star v-if="i===0" :size="15" fill="currentColor" :stroke-width="1.5"/>
                <b>{{score.label}}</b> {{marks[score.kind]}}
                <small v-if="score.kind==='tmdb'&&media.votes">{{media.votes.toLocaleString()}} 人评分</small>
              </span>
            </div>
            <span v-if="media.genres?.length" class="detail-genres">{{media.genres.join(' / ')}}</span>
          </div>
        </div>
        <div class="detail-description">
          <p v-if="media.creators?.length" class="detail-creators">{{media.type==='movie'?'导演':'主创'}} {{media.creators.join(' / ')}}</p>
          <p id="media-overview" ref="synopsis" class="detail-overview" :class="{expanded}">
            <span v-if="media.overview_language==='en'&&media.overview">英文简介 · </span>{{media.overview||'暂时没有影片简介。'}}
          </p>
          <button v-if="canExpand" class="synopsis-toggle" :aria-expanded="expanded" aria-controls="media-overview" @click="expanded=!expanded">
            {{expanded?'收起简介':'展开简介'}}<ChevronDown :size="14"/>
          </button>
          <p v-if="media.stale" class="detail-cache">缓存资料 · {{new Date((media.updated||0)*1000).toLocaleString('zh-CN')}}</p>
          <p v-if="media.warning" class="detail-cache">{{media.warning}}</p>
        </div>
      </header>
      <ResourceSearch :request="request" :live-only="card?.search_only" :sources="sources" :configured="configured" :media="media"
        :season="season==='all'?undefined:Number(season)" auto @choose="emit('choose',$event)" @open="emit('open',$event)"
        @settings="emit('settings')" @unauthorized="emit('unauthorized')">
        <template #scope>
          <select v-if="media.type==='tv'" v-model="season" class="season-selector" aria-label="剧集季数">
            <option value="all">整部剧集</option>
            <option v-for="s in media.seasons" :key="s.number" :value="String(s.number)">
              {{s.number===0?'特别篇':'第 '+s.number+' 季'}} · {{s.episodes||0}} 集
            </option>
          </select>
        </template>
      </ResourceSearch>
      <p class="resource-disclaimer">入库前请核对版本、年份和季数。</p>
      <section v-if="media.cast?.length" class="cast-section">
        <h2>主要演员</h2>
        <div class="cast-strip">
          <article v-for="person in media.cast" :key="person.name+person.character">
            <MediaImage :src="person.portrait" :alt="person.name"/>
            <h3>{{person.name}}</h3><p v-if="person.character">{{person.character}}</p>
          </article>
        </div>
      </section>
    </template>
  </section>
</template>
