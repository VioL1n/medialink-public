import type {Resource} from './types'

/** TaskRequest stores at most 20 sources. Keep one per provider ahead of repeated posts. */
export function taskSources(sources:Resource['sources']){
  if(sources.length<=20)return sources
  const seen=new Set<string>(), first:Resource['sources']=[], rest:Resource['sources']=[]
  for(const source of sources){
    if(seen.has(source.provider))rest.push(source)
    else {seen.add(source.provider);first.push(source)}
  }
  return [...first,...rest].slice(0,20)
}

const qualityOrder:Record<string,number>={
  '8K':6,'4K':5,'2160P':5,'1080P':4,'1080I':3,'720P':2,'480P':1
}

export function sortResources(resources:Resource[]):Resource[]{
  return [...resources].sort((a,b)=>
    (qualityOrder[b.resolution?.trim().toUpperCase()||'']||0)-
    (qualityOrder[a.resolution?.trim().toUpperCase()||'']||0)||
    (b.match?.score||0)-(a.match?.score||0)
  )
}

export function mergeResourceResults(current:Resource[],incoming:Resource[],final=false):Resource[]{
  const keys=new Set(incoming.map(r=>r.key))
  const map=new Map(current.filter(r=>!final||keys.has(r.key)).map(r=>[r.key,r]))
  for(const r of incoming){
    const old=map.get(r.key)
    if(!old){map.set(r.key,r);continue}
    // Live sources can supply a more detailed title or a full magnet with trackers.
    const [preferred,other]=!final&&r.sources.some(s=>s.provider==='home')?[old,r]:[r,old]
    const result={...other,...preferred,
      sources:[...old.sources,...r.sources.filter(s=>!old.sources.some(a=>a.url===s.url&&a.provider===s.provider))],
      matched_queries:[...new Set([...(old.matched_queries||[]),...(r.matched_queries||[])])]
    }
    // A partial live hit can arrive between the archived result and the final merged event.
    for(const field of ['size','seeders','resolution','password','published'] as const){
      if(!result[field]&&other[field])result[field]=other[field]
    }
    map.set(r.key,result)
  }
  return sortResources([...map.values()])
}
