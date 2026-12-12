import type {Naming, Resource} from './types'

export type AgentTask = {id:string; title:string; state:string; progress:number; error?:string|null}
export type AgentDraft = {
  id:string; revision:number; title:string; year?:number; media_type:'movie'|'tv'; media_id:number
  season?:number; resource:string; kind:'magnet'|'share'; size?:string; zh?:string; reason?:string
  target:string; naming:Naming; poster?:string; original_title?:string
}
export type AgentAction = 'more'|'versions'|'media'|'retry'|'cancel'
export type AgentInput = {text:string}|{choice_id:string}|{action:AgentAction}
export type AgentResult = {
  message:string; choices?:{id:string; label:string; detail?:string; poster?:string}[]
  more?:boolean; draft?:AgentDraft; tasks?:AgentTask[]; manual?:Resource
  retry?:boolean; versions?:boolean; media?:boolean; password_required?:boolean; keep_previous?:boolean
}

// Only the authenticated POST needs the original link. Never copy it or its code into the transcript.
export function displayMessage(text:string, passwordRequired=false) {
  if (passwordRequired && /(?<![a-zA-Z0-9])[a-zA-Z0-9]{4}(?![a-zA-Z0-9])/.test(text)) return '已提供提取码'
  if (/magnet\s*:/i.test(text)) return '已提供磁力链接'
  if (/(?:115(?:cdn)?|anxia)\.com\/s\//i.test(text)) return '已提供 115 分享'
  if (/[a-z][a-z\d+.-]{1,15}:\/\/|(?:share|urn:btih|btih):|[a-f\d]{32,64}/i.test(text)) return '已提供资源链接'
  if (/(提取码|访问码|密码|口令|接收码|\b(?:pass(?:word)?|pwd|token|api[_ -]?key)\b|\bcode\s*[:=])/i.test(text)) return '已提供访问凭据'
  return text
}

// The task list can include original release titles and upstream errors with share links.
export function latestTaskStatus(task:AgentTask, current?:AgentTask):AgentTask {
  if(!current)return task
  const error=current.error||''
  return {...task,state:current.state,progress:current.progress,
    error:displayMessage(error)===error?error:'任务出现异常，请查看详情。'}
}

type Edit = {included?:boolean; resolution?:string|null; season_number?:number|null; episode_number?:number|null}
export type AgentEdits = Record<string,Edit>

// Send only overrides. An omitted value preserves the server's existing decision.
export function draftPatch(draft:AgentDraft, target:string, edits:AgentEdits) {
  const files:(Edit & {id:string})[]=[]
  for(const [id,edit] of Object.entries(edits)) {
    const file=draft.naming.files.find(f=>f.id===id)
    if(!file) {
      if(edit.included)files.push({id,included:true})
      continue
    }
    if(edit.included===false) { files.push({id,included:false}); continue }
    const fields:Edit={}
    if(edit.resolution!==undefined && edit.resolution!==(file.resolution||null)) fields.resolution=edit.resolution
    if(edit.season_number!==undefined && edit.season_number!==(file.season_number??null)) fields.season_number=edit.season_number
    if(edit.episode_number!==undefined && edit.episode_number!==(file.episode_number??null)) fields.episode_number=edit.episode_number
    if(Object.keys(fields).length) files.push({id,...fields})
  }
  return {revision:draft.revision,...(target===draft.target?{}:{target}),...(files.length?{files}:{})}
}
