<script setup lang="ts">
import {computed,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {ArrowRight,Film,Sparkles} from 'lucide-vue-next'
import HomeFeed from './HomeFeed.vue'
import CategoryBrowse from './CategoryBrowse.vue'
import AnimeSchedule from './AnimeSchedule.vue'
import type {HomeItem,Media,RequestFn} from './types'
const props=defineProps<{request:RequestFn;configured:boolean;enabled:boolean;agentEnabled:boolean;animeTab?:number}>()
const emit=defineEmits<{open:[media:Pick<Media,'type'|'id'> & {homeCard?:HomeItem}];search:[title:string];douban:[item:HomeItem];settings:[];subscriptions:[];agent:[text:string]}>()
const prompt=ref('')
function launchAgent(){
  emit('agent',props.agentEnabled?prompt.value.trim():'')
  prompt.value=''
}
const modes={home:'首页',anime:'每日番剧',browse:'分类浏览'}
const mode=ref<keyof typeof modes>('home')
const visible=ref(!document.hidden)
const active=computed(()=>props.enabled&&visible.value)
function visibilityChanged(){visible.value=!document.hidden}
onMounted(()=>document.addEventListener('visibilitychange',visibilityChanged))
onBeforeUnmount(()=>document.removeEventListener('visibilitychange',visibilityChanged))
watch(()=>props.animeTab,()=>mode.value='anime')
</script>
<template><section class="cinema-page discover-page">
  <h1 class="sr-only">发现</h1>
  <div class="discovery-mode" role="group" aria-label="发现浏览方式">
    <button v-for="(label,key) in modes" :key="key" :aria-pressed="mode===key" @click="mode=key">{{label}}</button>
    <form v-if="mode==='home'" class="agent-launch" autocomplete="off" @submit.prevent="launchAgent">
      <input v-model="prompt" aria-label="AI 入库请求" maxlength="10000" placeholder="告诉我想看的影片或粘贴资源链接…" :readonly="!agentEnabled" @click="!agentEnabled&&launchAgent()"/>
      <button type="submit" aria-label="入库助手" title="入库助手" aria-haspopup="dialog">
        <Sparkles :size="16" aria-hidden="true"/><span>入库助手</span>
      </button>
    </form>
  </div>
  <HomeFeed @douban="emit('douban',$event)" v-show="mode==='home'" :request="request" :enabled="active&&mode==='home'" @open="emit('open',$event)" @search="emit('search',$event)" @settings="emit('settings')"/>
  <AnimeSchedule v-show="mode==='anime'" :request="request" :enabled="active&&mode==='anime'" @open="emit('open',$event)" @search="emit('search',$event)" @subscriptions="emit('subscriptions')"/>
  <div v-show="mode==='browse'">
    <div v-if="!configured" class="cinema-setup"><Film :size="38"/><h2>连接 TMDB 后可分类浏览</h2><p>在设置中填写 API Key 或 Read Access Token。</p><button class="cinema-button" @click="emit('settings')">配置 TMDB <ArrowRight :size="17"/></button></div>
    <CategoryBrowse v-else :enabled="active&&configured&&mode==='browse'" :request="request" @open="emit('open',$event)" @settings="emit('settings')"/>
  </div>
</section></template>
<style scoped>
.agent-launch { display: flex; width: min(46%, 480px); margin-left: auto; gap: 8px; align-items: flex-start; }
.agent-launch input { height: 35px; font-size: 13px; background: var(--panel); }
.agent-launch input:read-only { cursor: pointer; }
.discovery-mode .agent-launch button {
  min-height: 34px;
  padding: 5px 12px;
  gap: 6px;
  border: 1px solid var(--selected-line);
  border-radius: 9px;
  background: var(--selected);
  color: var(--green);
  font-size: 13px;
  white-space: nowrap;
}
.discovery-mode .agent-launch button:hover { background: var(--selected-line); color: var(--ink); }
@container (max-width: 650px) {
  .agent-launch { width: auto; }
  .agent-launch input { display: none; }
}
@container (max-width: 334px) {
  .discovery-mode .agent-launch button { width: 34px; padding: 0; }
  .agent-launch span { display: none; }
}
</style>
