<script setup lang="ts">
import {computed} from 'vue'
import {Cloud,Magnet,Play,Search,Star} from 'lucide-vue-next'
import MediaImage from './MediaImage.vue'
import {cardTitle,cardYear,kindLabel,primaryRating,resourceChips} from './homeFeed'
import type {HomeItem} from './types'
const props=defineProps<{items:HomeItem[]}>()
const emit=defineEmits<{open:[item:HomeItem]}>()
const icons={magnet:Magnet,cloud:Cloud,online:Play}
const posters=computed(()=>props.items.map(item=>{
  const chips=resourceChips(item)
  return {
    item,score:primaryRating(item),counts:chips.filter(chip=>chip.kind!=='quality'),
    quality:chips.find(chip=>chip.kind==='quality'),
    meta:[cardYear(item),...item.tags.filter(tag=>tag!==kindLabel(item)).slice(0,2)].filter(Boolean).join(' · ')
  }
}))
</script>

<template>
  <div class="poster-grid home-grid">
    <button v-for="{item,score,counts,quality,meta} in posters" :key="item.id" class="poster-card home-card" :title="cardTitle(item)" @click="emit('open',item)">
      <div class="poster-cover">
        <MediaImage :src="item.poster||undefined" :alt="item.title" aria-hidden="true"/>
        <span v-if="score" class="home-rating" :title="score.title">
          <span v-if="item.origins?.includes('douban')&&score.kind==='tmdb'">TMDB</span>
          <Star v-else :size="11" fill="currentColor" aria-hidden="true"/><span class="sr-only">{{score.title}}</span>{{score.label}}
        </span>
        <span v-if="item.search_only" class="home-live" title="暂无收录记录，可在详情页搜索资源"><Search :size="12" aria-hidden="true"/>实时搜</span>
        <span v-else-if="quality" class="home-quality" :title="quality.title">{{quality.label}}</span>
        <span v-if="item.broadcast||(!item.search_only&&(counts.length||item.status))" class="home-chips">
          <span v-if="item.broadcast" class="home-broadcast" title="豆瓣播出进度">播出 · {{item.broadcast}}</span>
          <span v-for="chip in counts" :key="chip.kind" class="home-chip" :class="chip.kind" :title="chip.title">
            <component :is="icons[chip.kind]" :size="13" aria-hidden="true"/>
            <span aria-hidden="true">{{chip.label}}</span><span class="sr-only">{{chip.title}}</span>
          </span>
          <span v-if="!item.search_only&&item.status" class="home-status" :title="item.status">{{item.broadcast?'收录 · ':''}}{{item.status}}</span>
        </span>
      </div>
      <h3>{{item.title}}</h3>
      <p v-if="meta" class="home-tags">{{meta}}</p>
    </button>
  </div>
</template>
