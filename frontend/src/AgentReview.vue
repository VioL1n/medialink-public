<script setup lang="ts">
import {computed,ref} from 'vue'
import {Check,ChevronDown,Download,Folder,Loader2,Pencil} from 'lucide-vue-next'
import FolderPicker from './FolderPicker.vue'
import MediaImage from './MediaImage.vue'
import {draftPatch} from './agent'
import type {AgentDraft, AgentEdits} from './agent'
import type {RequestFn} from './types'

const props=defineProps<{request:RequestFn;draft:AgentDraft;busy:boolean}>()
const emit=defineEmits<{save:[patch:ReturnType<typeof draftPatch>];confirm:[]}>()
// The parent keys this component by draft id and revision. Failed saves leave the edits in place.
const browsing=ref(!props.draft.target), target=ref(props.draft.target), edits=ref<AgentEdits>({})
const visibleFiles=ref(3), visibleExcluded=ref(10)
const expanded=ref(!!props.draft.naming.errors.length)
const patch=computed(()=>draftPatch(props.draft, target.value, edits.value))
const dirty=computed(()=>!!patch.value.files || patch.value.target!==undefined)
const included=(id:string)=>edits.value[id]?.included!==false
const counts=computed(()=>{
  const totals={video:0,subtitle:0}
  for(const file of props.draft.naming.files)if(included(file.id))totals[file.kind]++
  for(const file of props.draft.naming.excluded||[])if(file.kind!=='other'&&edits.value[file.id]?.included)totals[file.kind]++
  return totals
})
const selectedVideos=computed(()=>counts.value.video>0)
const firstVideo=computed(()=>props.draft.naming.files.find(f=>f.kind==='video'&&included(f.id)))
const canConfirm=computed(()=>!!target.value && selectedVideos.value && !props.draft.naming.errors.length && !dirty.value)
function edit(id:string, changes:AgentEdits[string]){
  edits.value[id]={...edits.value[id],...changes}
}
function numberValue(event:Event){
  const field=event.target as HTMLInputElement
  return field.value===''?null:field.valueAsNumber
}
function reset(){
  edits.value={}
  target.value=props.draft.target
  browsing.value=!props.draft.target
}
</script>

<template>
  <form class="agent-review" aria-label="入库确认" @submit.prevent="dirty&&selectedVideos&&!busy&&emit('save',patch)">
    <header>
      <MediaImage v-if="draft.poster" :src="draft.poster" :alt="draft.title"/>
      <div><h3>{{draft.title}} <small v-if="draft.year">({{draft.year}})</small></h3>
        <small v-if="draft.original_title&&draft.original_title!==draft.title" class="agent-original">{{draft.original_title}}</small>
        <small>{{draft.media_type==='movie'?'电影':'剧集'}}<template v-if="draft.season!=null"> · 第 {{draft.season}} 季</template> · TMDB {{draft.media_id}}</small>
      </div>
      <span>{{canConfirm?'待确认':'待核对'}}</span>
    </header>
    <p class="agent-release">{{draft.resource}}</p>
    <div class="agent-tags"><span>{{draft.kind==='magnet'?'磁力':'115 分享'}}</span><span v-if="draft.size">{{draft.size}}</span><span v-if="draft.zh">{{draft.zh}}</span></div>
    <p v-if="draft.reason" class="agent-note">{{draft.reason}}</p>
    <div class="agent-destination">
      <div><Folder :size="15"/>入库目录
        <button type="button" class="text-button" :aria-expanded="browsing" :disabled="busy" @click="browsing=!browsing"><Pencil :size="13"/>{{browsing?'收起目录':'修改目录'}}</button>
      </div>
      <p v-if="target">{{target.replace(/\/$/,'')}}<template v-if="draft.naming.folder">/{{draft.naming.folder}}</template></p>
      <p v-else class="error-text">请选择已有的入库目录。</p>
      <FolderPicker v-if="browsing" v-model="target" :request="request" read-only :disabled="busy" @update:model-value="browsing=false"/>
    </div>
    <div class="agent-file-summary">
      <h4>保留 {{counts.video}} 个视频 · {{counts.subtitle}} 个字幕</h4>
      <button type="button" class="text-button" :aria-expanded="expanded" @click="expanded=!expanded">
        {{expanded?'收起文件':'查看和修改'}}<ChevronDown :size="14"/>
      </button>
    </div>
    <p v-if="!expanded&&firstVideo?.destination" class="agent-output">规范命名 · {{firstVideo.destination.split('/').slice(1).join('/')}}{{counts.video>1?' 等':''}}</p>
    <p class="agent-note">{{draft.kind==='magnet'?'115 会下载整包，排除的文件留在暂存目录。':'115 按顶层项目转存，排除的文件不会进入媒体库。'}}</p>
    <fieldset v-if="expanded" :disabled="busy" class="agent-files">
      <div v-for="f in draft.naming.files.slice(0,visibleFiles)" :key="f.id" class="agent-file">
        <label>
          <input type="checkbox" :aria-label="'入库 '+f.source" :checked="included(f.id)" @change="edit(f.id,{included:($event.target as HTMLInputElement).checked})"/>
          <span>{{f.source}}</span>
        </label>
        <template v-if="included(f.id)">
          <p class="agent-target">→ {{f.destination||f.target||'等待补全'}}</p>
          <small v-if="f.llm_reason||f.basis">{{f.llm_reason||f.basis}}</small>
          <p v-if="f.error" class="error-text">{{f.error}}</p>
          <div v-if="f.kind==='video'" class="agent-file-fields">
            <label v-if="draft.media_type==='movie'">清晰度
              <select :aria-label="f.source+' 清晰度'" :value="edits[f.id]?.resolution===undefined?f.resolution||'':edits[f.id].resolution||''"
                @change="edit(f.id,{resolution:($event.target as HTMLSelectElement).value||null})">
                <option value="">自动识别</option>
                <option v-for="q in ['480P','576P','720P','1080P','1080I','2160P','4320P']" :key="q">{{q}}</option>
              </select>
            </label>
            <template v-else>
              <label>季<input type="number" min="0" max="1000" :aria-label="f.source+' 季号'"
                :value="edits[f.id]?.season_number===undefined?f.season_number:edits[f.id].season_number" @input="edit(f.id,{season_number:numberValue($event)})"/></label>
              <label>集<input type="number" min="1" max="9999" :aria-label="f.source+' 集号'"
                :value="edits[f.id]?.episode_number===undefined?f.episode_number:edits[f.id].episode_number" @input="edit(f.id,{episode_number:numberValue($event)})"/></label>
            </template>
          </div>
        </template>
      </div>
      <button v-if="visibleFiles<draft.naming.files.length" type="button" class="text-button" @click="visibleFiles+=20">显示更多文件<ChevronDown :size="14"/></button>
      <details v-if="draft.naming.excluded?.length">
        <summary>已排除 {{draft.naming.excluded.length}} 个文件</summary>
        <div v-for="f in draft.naming.excluded.slice(0,visibleExcluded)" :key="f.id" class="agent-file">
          <label><input type="checkbox" :aria-label="'入库 '+f.source" :checked="!!edits[f.id]?.included" :disabled="f.kind==='other'" @change="edit(f.id,{included:($event.target as HTMLInputElement).checked})"/>{{f.source}}</label>
          <small>{{f.label}} · {{f.reason}}</small>
        </div>
        <button v-if="visibleExcluded<draft.naming.excluded.length" type="button" class="text-button" @click="visibleExcluded+=20">显示更多排除项</button>
      </details>
    </fieldset>
    <p v-for="warning in draft.naming.warnings" :key="warning" class="agent-note">{{warning}}</p>
    <p v-for="error in draft.naming.errors" :key="error" class="error-text">{{error}}</p>
    <p v-if="!selectedVideos" class="error-text">请至少选择一个视频。</p>
    <p v-if="dirty" role="status" class="agent-note">保存修改后，请核对更新的目录和文件名。</p>
    <div class="agent-review-actions">
      <template v-if="dirty">
        <button type="button" class="outline" :disabled="busy" @click="reset">撤销修改</button>
        <button type="submit" class="primary" :disabled="busy||!selectedVideos"><Check :size="15"/>保存修改</button>
      </template>
      <button v-else type="button" class="primary wide" :disabled="busy||!canConfirm" @click="emit('confirm')">
        <Loader2 v-if="busy" class="spin" :size="16"/><Download v-else :size="16"/>确认入库
      </button>
    </div>
  </form>
</template>
