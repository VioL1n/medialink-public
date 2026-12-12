<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from 'vue'
import {ArrowRight, FileUp, Link, Loader2, X} from 'lucide-vue-next'
import type {MagnetPreview, RequestFn, Resource} from './types'

type Mode = 'link' | 'torrent'
type ParsedTorrent = {link:string; title:string; preview:MagnetPreview}
const props = defineProps<{request:RequestFn; initialMode:Mode}>()
const emit = defineEmits<{close:[]; choose:[resource:Resource, preview?:MagnetPreview]}>()
const mode = ref<Mode>(props.initialMode)
const heading = computed(()=>mode.value==='link'?'粘贴资源链接':'导入种子文件')
const link = ref(''), title = ref(''), filename = ref(''), error = ref(''), dragging = ref(false)
const closeButton = ref<HTMLButtonElement>()
let upload:AbortController|undefined

function cancelUpload(){
  upload?.abort()
  upload = undefined
  filename.value = error.value = ''
  dragging.value = false
}
onMounted(()=>closeButton.value?.focus())
onBeforeUnmount(cancelUpload)
function switchMode(next:Mode){
  if(next===mode.value)return
  cancelUpload()
  mode.value = next
}
function addLink(){
  const url = link.value.trim()
  if(!url || mode.value!=='link')return
  emit('choose',{key:'',link:url,title:title.value.trim()||'手动添加资源',kind:/^magnet:/i.test(url)?'magnet':'share',sources:[]})
}
function selectFile(event:Event){
  const input = event.target as HTMLInputElement
  parseFiles(input.files)
  // Let the same file trigger a new change after a failed or cancelled preview.
  input.value = ''
}
async function parseFiles(files?:FileList|null){
  if(!files?.length)return
  cancelUpload()
  const file = files[0]
  if(files.length!==1 || !/\.torrent$/i.test(file.name)){
    error.value = '请选择一个 .torrent 文件'
    return
  }
  if(!file.size || file.size>8*1024*1024){
    error.value = file.size?'种子文件不能超过 8 MiB':'种子文件为空'
    return
  }
  filename.value = file.name
  const controller = new AbortController()
  upload = controller
  try{
    const result = await props.request<ParsedTorrent>('/magnets/torrent','POST',file,controller.signal)
    if(controller.signal.aborted)return
    emit('choose',{
      key:'magnet:'+result.preview.infohash, kind:'magnet', link:result.link,
      title:result.title||file.name.replace(/\.torrent$/i,''), sources:[]
    },result.preview)
  }catch(e){
    if(!controller.signal.aborted){
      error.value = e instanceof Error && !(e instanceof SyntaxError)?e.message:'种子解析失败，请检查文件后重试'
    }
  }finally{
    if(upload===controller){upload=undefined; filename.value=''}
  }
}
</script>

<template>
  <div class="modal-backdrop" @click.self="emit('close')" @keydown.esc="emit('close')">
    <form role="dialog" aria-modal="true" :aria-label="heading" class="modal" @submit.prevent="addLink">
      <button ref="closeButton" class="modal-close icon-button" aria-label="关闭弹窗" type="button" @click="emit('close')"><X :size="20"/></button>
      <h2>{{heading}}</h2>
      <div class="import-modes" role="group" aria-label="添加方式">
        <button type="button" :aria-pressed="mode==='link'" @click="switchMode('link')"><Link :size="15"/>资源链接</button>
        <button type="button" :aria-pressed="mode==='torrent'" @click="switchMode('torrent')"><FileUp :size="15"/>种子文件</button>
      </div>
      <template v-if="mode==='link'">
        <label>磁力链接或 115 分享<textarea v-model="link" required placeholder="magnet:?xt=… 或 https://115.com/s/…"/></label>
        <label>资源名称（可选）<input v-model="title"/></label>
        <button class="primary wide">选择入库目录 <ArrowRight :size="17"/></button>
      </template>
      <template v-else>
        <label class="torrent-drop" :class="{dragging}"
               @dragover.prevent="dragging=true" @dragleave="dragging=false"
               @drop.prevent="dragging=false; parseFiles($event.dataTransfer?.files)">
          <input type="file" accept=".torrent,application/x-bittorrent" aria-label="选择种子文件" @change="selectFile"/>
          <FileUp :size="28"/>
          <b>选择或拖入种子文件</b>
          <small>单个 .torrent 文件，最大 8 MiB</small>
        </label>
        <p v-if="filename" role="status" class="modal-note"><Loader2 class="spin" :size="14"/> 正在解析 {{filename}}</p>
        <p v-if="error" class="error-text" role="alert">{{error}}</p>
        <p class="modal-note">支持公开的 v1 或混合种子。文件会上传到 MediaLink 解析并预览，确认入库后才会向 115 提交磁力链接。</p>
      </template>
    </form>
  </div>
</template>

<style scoped>
.import-modes {
  display: grid; grid-template-columns: 1fr 1fr; margin: 18px 0 16px;
  padding: 4px; gap: 4px; background: var(--bg); border-radius: 10px;
}
.import-modes button { min-height: 36px; border-radius: 7px; color: var(--muted); font-size: 13px; }
.import-modes button[aria-pressed=true] { background: var(--selected); color: var(--green); }
.torrent-drop {
  position: relative; display: grid; justify-items: center; gap: 7px; padding: 28px 12px;
  border: 1px dashed var(--outline); border-radius: 12px; background: var(--bg);
}
.torrent-drop input { position: absolute; inset: 0; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
.torrent-drop svg { color: var(--green); margin-bottom: 3px; }
.torrent-drop:is(.dragging,:hover,:focus-within) { background: var(--selected); border-color: var(--green); }
.modal-note:last-child { margin-bottom: 0; }
</style>
