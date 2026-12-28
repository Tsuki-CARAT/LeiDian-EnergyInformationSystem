import type {Turn} from './chat'

type Stroke={event_time:string;cell_id:number;row:number;col:number;polarity:string;current_ka:number}
export type Detail={
 order:'time'|'latest'|'peak';sign:'正闪'|'负闪'|null;limited?:boolean
 page:number;size:number;total:number;items:Stroke[]
}
export type PageState={detail?:Detail;loading:boolean;error?:string}

export function shownDetail(turn:Turn,override?:Detail):Detail|undefined{
 if(turn.reply?.outcome!=='answered'||turn.trace.length!==1)return
 const step=turn.trace[0]
 if(step.tool!=='query_lightning'||!step.result.ok)return
 const d:Detail=override??step.result.data?.detail
 if(!d||!Array.isArray(d.items))return
 if(typeof d.limited==='boolean')return d
 // Conversations saved before the API distinguished a requested count from a page size.
 const q=turn.query
 const limited=d.page===1&&!/每\s*页|一页|第\s*[\d一二三四五六七八九十百两]+\s*页/.test(q)
  &&/(?:前|top)\s*[\d一二三四五六七八九十百两]+|[\d一二三四五六七八九十百两]+\s*(?:条|次|笔|名|个落雷点)/i.test(q)
 return {...d,limited}
}

// The original trace remains immutable. Never use the live cursor or the latest chat context here.
export async function fetchDetailPage(turn:Turn,page:number):Promise<Detail>{
 const d=turn.trace[0].result.data
 const first=shownDetail(turn)
 if(!first||first.limited||page<1||page>Math.ceil(first.total/first.size))throw Error('页码超出范围。')
 if(page===first.page)return first
 const {start_time,end_time,line_id}=d
 const response=await fetch('/api/tools/query_lightning',{
  method:'POST',headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(15000),
  body:JSON.stringify({start_time,end_time,line_id,detail_order:first.order,detail_sign:first.sign,
   detail_size:first.size,detail_page:page})
 })
 if(!response.ok)throw Error('无法读取明细。')
 const result=await response.json()
 const data=result.data,next:Detail=data?.detail
 if(!result.ok||!next||next.limited||data.data_version!==d.data_version||data.is_mock!==d.is_mock||
    data.start_time!==start_time||data.end_time!==end_time||data.line_id!==line_id||
    next.order!==first.order||next.sign!==first.sign||next.page!==page||
    next.size!==first.size||next.total!==first.total||!Array.isArray(next.items)||
    next.items.length!==Math.min(first.size,first.total-(page-1)*first.size)||
    !next.items.every(row=>typeof row?.event_time==='string'&&Number.isFinite(row.current_ka)))
  throw Error('明细与原查询不一致。')
 return next
}
