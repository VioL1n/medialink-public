<script setup lang="ts">
import {onMounted,ref} from 'vue'
import {ArrowLeft,ArrowUpRight,Loader2,Star} from 'lucide-vue-next'
import MediaImage from './MediaImage.vue'
import ResourceSearch from './ResourceSearch.vue'
import {homeItems,kindLabel} from './homeFeed'
import type {HomeFeed,HomeItem,Media,RequestFn,Resource,SearchSource} from './types'

const props=defineProps<{
  id:string;initial?:HomeItem;request:RequestFn;sources:SearchSource[];configured:boolean
}>()
const emit=defineEmits<{
  choose:[resource:Resource,title:string];open:[media:Media];back:[];settings:[];unauthorized:[]
}>()
const card=ref(props.initial?.id===props.id?props.initial:undefined)
const error=ref('')
onMounted(async()=>{
  if(card.value)return
  // A reloaded URL must resolve against the current board, never a numeric TMDB ID.
  try{
    const feed=await props.request<HomeFeed>('/home')
    card.value=homeItems(feed).find(item=>item.id===props.id)
    if(!card.value)error.value='这部作品已不在当前榜单中，请返回首页重新选择。'
  }catch(e:any){error.value=e.message}
})
</script>

<template>
  <section class="cinema-page media-detail">
    <button class="cinema-back" @click="emit('back')"><ArrowLeft :size="16"/>返回海报墙</button>
    <div v-if="error" class="cinema-notice" role="alert">{{error}}</div>
    <div v-else-if="!card" class="cinema-loading"><Loader2 class="spin" :size="22"/>正在载入榜单资料</div>
    <template v-else>
      <header class="detail-hero douban-detail">
        <MediaImage v-if="card.backdrop||card.poster" class="detail-backdrop" :class="{diffuse:!card.backdrop}"
          :src="card.backdrop||card.poster||undefined" alt="" aria-hidden="true" eager/>
        <div class="detail-shade" aria-hidden="true"/>
        <MediaImage class="detail-poster" :src="card.poster||undefined" :alt="card.title" eager/>
        <div class="detail-copy">
          <div class="detail-kicker">
            <span>{{kindLabel(card)}}</span><span v-if="card.year">{{card.year}}</span>
            <span v-if="card.broadcast">播出 · {{card.broadcast}}</span>
            <span v-if="card.status">收录 · {{card.status}}</span>
          </div>
          <h1>{{card.title}}</h1>
          <p class="detail-alias">{{card.tags.join(' / ')}}</p>
          <div class="detail-facts">
            <div class="detail-scores">
              <span v-if="card.ratings?.douban"><Star :size="15" fill="currentColor"/>
                <b>{{card.ratings.douban.toFixed(1)}}</b> 豆瓣
                <small v-if="card.heat">{{Number(card.heat).toLocaleString()}} 人评分</small>
              </span>
              <span v-else>豆瓣暂无评分</span>
            </div>
            <a :href="card.detail" target="_blank" rel="noreferrer noopener">豆瓣条目 <ArrowUpRight :size="13"/></a>
          </div>
        </div>
        <div class="detail-description">
          <p v-if="card.credits" class="detail-creators">{{card.credits}}</p>
          <p v-if="card.overview" class="detail-overview">{{card.overview}}</p>
        </div>
      </header>
      <ResourceSearch class="detail-resources" :initial="card.title" :default-use-tmdb="false"
        :indexed-media="card.media||undefined"
        :request="request" :sources="sources" :configured="configured"
        @choose="emit('choose',$event,$event.matched_queries?.[0]||card.title)" @open="emit('open',$event)"
        @settings="emit('settings')" @unauthorized="emit('unauthorized')"/>
      <p class="resource-disclaimer">按片名查找资源。入库前请核对年份、季数和版本，需要自动命名时再关联 TMDB。</p>
    </template>
  </section>
</template>
