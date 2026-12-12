<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,ref,watch} from 'vue'
import {ArrowRight,ArrowUp,ArrowUpRight,ChevronRight,History,Loader2,RefreshCw,Settings,Sparkles,X} from 'lucide-vue-next'
import AgentReview from './AgentReview.vue'
import MediaImage from './MediaImage.vue'
import {displayMessage,latestTaskStatus} from './agent'
import type {AgentAction,AgentDraft,AgentInput,AgentResult,AgentTask,draftPatch} from './agent'
import type {RequestFn,Resource} from './types'
import './agent.css'

const props=defineProps<{open:boolean;enabled:boolean;request:RequestFn;tasks:AgentTask[];labels:Record<string,string>}>()
const emit=defineEmits<{close:[];settings:[];unauthorized:[];task:[id:string];submitted:[task:AgentTask];manual:[resource:Resource]}>()
const examples=['帮我把《星际穿越》入库，优先 4K REMUX。','找一下《辐射》第二季，只要有中文字幕的。','搜搜有没有《沙丘2》的 115 资源。','把这个磁力链接入库 ', '刚才那部电影下载到哪了？']
const actions:Record<AgentAction,string>={more:'换一批',versions:'换版本',media:'换影片',retry:'重试',cancel:'取消'}
const dialog=ref<HTMLDialogElement>(), log=ref<HTMLElement>(), input=ref<HTMLTextAreaElement>()
const messages=ref<{text:string;user?:boolean;tasks?:AgentTask[]}[]>([])
const session=ref(''), text=ref(''), progress=ref(''), error=ref('')
const active=ref<AgentResult>(), busy=ref(false), saving=ref(false)
const pending=computed(()=>busy.value||saving.value)
const availableActions=computed(()=>(['more','versions','media','retry','cancel'] as const).filter(action=>{
  const current=active.value
  return action==='cancel'?!!(current?.choices?.length||current?.draft||current?.manual):current?.[action]
}))
const taskMap=computed(()=>new Map(props.tasks.map(task=>[task.id,task])))
const latestTask=(task:AgentTask)=>latestTaskStatus(task,taskMap.value.get(task.id))
const awaitingCode=computed(()=>active.value?.password_required||active.value?.manual?.kind==='share')
let events:EventSource|undefined, generation=0
let controller:AbortController|undefined

watch(()=>props.open,open=>{
  if(!open){dialog.value?.close();return}
  dialog.value?.showModal()
  if(window.matchMedia('(pointer: fine)').matches)input.value?.focus()
})
watch(()=>props.enabled,enabled=>{if(!enabled)reset()})
function close(){emit('close')}
function pickExample(example:string){text.value=example;input.value?.focus()}
function revealLatest(){
  void nextTick(()=>{
    if(!log.value)return
    const last=log.value.querySelector<HTMLElement>('.agent-message:last-of-type')
    log.value.scrollTop=last?last.offsetTop-16:log.value.scrollHeight
  })
}
function stop(){
  events?.close()
  events=undefined
  busy.value=false
  progress.value=''
}
function reset(){
  generation++
  controller?.abort()
  saving.value=false
  stop()
  session.value=''
  text.value=''
  error.value=''
  messages.value=[]
  active.value=undefined
}
onBeforeUnmount(reset)
async function clear(){
  if(saving.value)return
  const id=session.value
  reset()
  input.value?.focus()
  if(!id)return
  const token=generation
  try{await props.request('/agent/sessions/'+id,'DELETE')}
  catch(e:any){if(token===generation&&e.status!==404)error.value='当前页面已清空，服务端清理失败。'}
}
function failure(e:any){
  if(e.status===404||(e.status===409&&/已更新|过期|失效/.test(e.message)))active.value=undefined
  if(e.status===404)session.value=''
  error.value=e.message||'暂时无法连接入库助手，请稍后重试。'
}
function showResult(result:AgentResult){
  if(!result.keep_previous)active.value=result
  messages.value.push({text:result.message,tasks:result.tasks})
  progress.value=''
  revealLatest()
}
async function turn(body:AgentInput,label:string){
  if(pending.value||!props.enabled)return
  const token=++generation
  const current=session.value
  controller=new AbortController()
  error.value=''
  busy.value=true
  messages.value.push({text:label,user:true})
  progress.value='正在处理…'
  revealLatest()
  try{
    const job=await props.request<{id:string;session_id:string}>('/agent/turns','POST',{session_id:current||undefined,...body},controller.signal)
    if(token!==generation)return
    session.value=job.session_id
    const stream=events=new EventSource('/api/v1/agent/turns/'+job.id+'/events')
    const live=()=>generation===token&&events===stream
    const read=(type:string,receive:(data:any)=>void)=>{
      stream.addEventListener(type,(event:MessageEvent)=>{
        if(!live())return
        try{receive(JSON.parse(event.data))}catch{stop();active.value=undefined;error.value='无法读取助手回复，请重新发送。'}
      })
    }
    read('progress',data=>{progress.value=data.message})
    read('result',showResult)
    read('failure',data=>{stop();if(!data.keep_previous)active.value=undefined;error.value=data.message})
    stream.addEventListener('done',()=>{if(live())stop()})
    stream.addEventListener('auth_required',()=>{if(live()){stop();emit('unauthorized')}})
    stream.onerror=async()=>{
      if(!live())return
      if(progress.value){active.value=undefined;error.value='连接中断，请重新发送消息。'}
      stop()
      try{
        const state=await props.request('/auth/state')
        if(generation===token&&!state.authenticated)emit('unauthorized')
      }catch{/* Authenticated requests also clear expired sessions. */}
    }
  }catch(e:any){
    if(token!==generation)return
    stop()
    const bareCode='text' in body&&label==='已提供提取码'
    failure(e)
    if(e.status===404&&current&&'text' in body&&!text.value){
      // The server rejected this turn before starting a job. Never replay it automatically.
      messages.value.pop()
      // A bare code must stay recognizable as a credential after the old session is gone.
      text.value=bareCode?body.text.replace(/(?<![a-zA-Z0-9])[a-zA-Z0-9]{4}(?![a-zA-Z0-9])/g,'提取码 $&'):body.text
      error.value=bareCode?'对话已过期，请补上原分享链接后再发送。':'对话已过期，已恢复输入。请核对后重新发送。'
      if(props.open)input.value?.focus()
    }
  }
}
function send(){
  const value=text.value.trim()
  if(!value||pending.value||!props.enabled)return
  text.value=''
  void turn({text:value},displayMessage(value,awaitingCode.value))
}
function start(message:string){
  if(!message||!props.enabled)return
  if(pending.value){pickExample(message);return}
  void turn({text:message},displayMessage(message,awaitingCode.value))
}
defineExpose({start})
function keydown(event:KeyboardEvent){
  if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing&&event.keyCode!==229){
    event.preventDefault()
    send()
  }
}
async function revise(patch?:ReturnType<typeof draftPatch>){
  const draft=active.value?.draft
  if(!draft||pending.value)return
  const token=++generation
  saving.value=true
  error.value=''
  const path='/agent/drafts/'+draft.id
  try{
    if(patch){
      const next=await props.request<AgentDraft>(path,'PATCH',patch)
      if(token===generation&&active.value){
        active.value.draft=next
        const notice=next.naming.errors.length?'修改已保存，请继续核对文件和命名。'
          :next.target?'修改已保存，请核对更新后的方案再确认入库。':'修改已保存，请继续选择入库目录。'
        const note=messages.value.at(-1)
        if(note&&!note.user&&note.text===active.value.message)note.text=notice
        else messages.value.push({text:notice})
        active.value.message=notice
      }
    }else{
      const task=await props.request<AgentTask>(path+'/confirm','POST',{revision:draft.revision})
      if(token!==generation)return
      showResult({message:task.state==='completed'?'该资源已入库。':'已添加入库任务。',tasks:[task]})
      emit('submitted',task)
    }
    revealLatest()
  }catch(e:any){if(token===generation)failure(e)}
  finally{if(token===generation)saving.value=false}
}
</script>

<template>
  <dialog ref="dialog" class="agent-panel" aria-labelledby="agent-title" @click.self="close" @cancel.prevent="close">
    <div class="agent-sheet">
      <header class="agent-header">
        <Sparkles :size="19" aria-hidden="true"/><h2 id="agent-title">入库助手</h2>
        <button v-if="messages.length||error" type="button" class="text-button" :disabled="saving" @click="clear"><History :size="15"/>清空对话</button>
        <button type="button" class="icon-button" aria-label="关闭入库助手" @click="close"><X :size="19"/></button>
      </header>
      <div ref="log" class="agent-log">
        <div v-if="!enabled||!messages.length" class="agent-start">
          <h3>想看什么？</h3>
          <p>告诉我片名、季数和画质偏好，也可以粘贴磁力链接或 115 分享。确认方案后才会创建入库任务。</p>
          <template v-if="!enabled">
            <button type="button" class="primary" @click="close();emit('settings')"><Settings :size="16"/>设置入库助手<ArrowRight :size="16"/></button>
            <small>在服务连接中配置大模型并启用首页入库助手。</small>
          </template>
          <template v-else>
            <h4>试试这样问</h4>
            <button v-for="example in examples" type="button" class="agent-example" :key="example" @click="pickExample(example)">
              {{example}}<ArrowUpRight :size="15" aria-hidden="true"/>
            </button>
          </template>
        </div>
        <article v-for="(message,index) in messages" :key="index" class="agent-message" :class="{user:message.user}">
          <p>{{message.text}}</p>
          <div v-for="task in message.tasks?.map(latestTask)" :key="task.id" class="agent-task">
            <h3>{{task.title}}</h3>
            <div><span>{{labels[task.state]||task.state}}</span><small>{{Math.round(task.progress)}}%</small></div>
            <div class="progress-track"><i :style="{width:Math.min(100,Math.max(0,task.progress))+'%'}"/></div>
            <p v-if="task.error" class="error-text">{{task.error}}</p>
          <button class="text-button" type="button" @click="emit('task',task.id)">查看详情<ArrowUpRight :size="14"/></button>
          </div>
        </article>
        <div v-if="progress" role="status" class="agent-progress"><Loader2 class="spin" :size="14"/>{{progress}}</div>
        <div v-if="active" v-show="!progress" class="agent-results">
          <button v-for="(choice,index) in active.choices" :key="choice.id" type="button" class="agent-choice" :disabled="pending"
            :aria-label="choice.label" @click="turn({choice_id:choice.id},choice.label)">
            <MediaImage v-if="choice.poster" :src="choice.poster" :alt="choice.label"/>
            <span v-else class="agent-index">{{index+1}}</span>
            <span><b>{{choice.label}}</b><small v-if="choice.detail">{{choice.detail}}</small></span><ChevronRight :size="16"/>
          </button>
          <AgentReview v-if="active.draft" :key="active.draft.id+'-'+active.draft.revision" :draft="active.draft"
            :request="request" :busy="pending" @save="revise" @confirm="revise()"/>
          <button v-if="active.manual" type="button" class="outline wide" :disabled="pending" @click="close();emit('manual',active.manual)">
            转到手动入库<ArrowRight :size="16"/>
          </button>
          <div v-if="availableActions.length" class="agent-more">
            <button v-for="action in availableActions" :key="action" type="button" class="outline" :disabled="pending" @click="turn({action},actions[action])">
              <RefreshCw v-if="action==='more'||action==='retry'" :size="13"/>{{actions[action]}}
            </button>
          </div>
        </div>
      </div>
      <div v-if="error" role="alert" class="agent-error">{{error}}<button type="button" class="icon-button" aria-label="关闭提示" @click="error=''"><X :size="15"/></button></div>
      <form v-if="enabled" class="agent-compose" @submit.prevent="send">
        <div>
          <textarea ref="input" v-model="text" rows="2" maxlength="10000" aria-label="消息" placeholder="输入片名、资源要求或链接…" autocomplete="off" @keydown="keydown"/>
          <button type="submit" class="primary" aria-label="发送" :disabled="pending||!text.trim()"><Loader2 v-if="pending" class="spin" :size="17"/><ArrowUp v-else :size="18"/></button>
        </div>
        <small>仅保留当前会话 · 请核对资源和目录后再确认</small>
      </form>
    </div>
  </dialog>
</template>
