export type Context=Record<string,any>
export type Job={step:number;tool:string;agent:string;args:Context;status?:string}
export type Step=Job & {
 iteration:number;elapsed_ms:number;decision?:string;reason?:string
 result:{ok:boolean;caveats?:string[];summary?:string;data?:any;sources?:string[];error?:string}
}
export type FollowUpOption={value:string;label:string;detail?:string}
export type FollowUpQuestion={key:string;label:string;question:string;detail?:string;hint?:string;options?:FollowUpOption[]}
export type Clarification={
 questions?:FollowUpQuestion[];time_unavailable?:boolean
 prompt?:string;question?:string;detail?:string;hint?:string;missing?:string[];options?:FollowUpOption[]
 line_ids?:string[];forecast_ranges?:Range[];observation_range?:Pick<Range,'start'|'end_exclusive'>
}
export type Reply={
 clarification?:Clarification;resume_context?:Context;analysis?:unknown;query:string;context:Context;answer:string;outcome:string;trace:Step[];is_mock:boolean
 plan?:(Job & {subgraph:string})[];sources?:string[];model_attempts?:number;model_responses?:number
}
export type Turn={
 query:string;phase:string;context:Context;plan:Job[];trace:Step[];active?:Job
 elapsed:number;error?:string;reply?:Reply;skipped?:boolean;cancelled?:boolean;omitted?:string[];questionCount?:number
}
export type Progress=
 | {type:'planning'|'dispatch'|'answering'}
 | {type:'plan';steps:Job[];context:Context}
 | ({type:'tool_start'} & Job)
 | {type:'tool_end'|'review';row:Step}
 | {type:'final';result:Reply;elapsed_ms?:number}
 | {type:'error';error:string}

export function updateTurn(turn:Turn,event:Progress,expectedMock:boolean){
 switch(event.type){
  case 'plan':
   turn.plan=event.steps
   turn.context=event.context
   break
  case 'tool_start':
   turn.active=event
   turn.plan[event.step-1]=event
   break
  case 'tool_end':
  case 'review':
   turn.trace[event.row.step-1]=event.row
   turn.active=undefined
   break
  case 'error':throw Error(event.error)
  case 'final':{
   const body=event.result
   if(!Array.isArray(body.trace)||!body.context||typeof body.answer!=='string')throw Error('问答返回格式异常。')
   if(body.is_mock!==expectedMock)throw Error('问答数据模式已变化，请刷新后核对数据源。')
   turn.reply=body
   turn.trace=body.trace.map((row,i)=>({...row,step:row.step??i+1}))
   turn.plan=body.plan?.map(j=>({...j,agent:j.subgraph}))??turn.trace
   turn.elapsed=event.elapsed_ms??turn.elapsed
   turn.active=undefined
   break
  }
 }
 turn.phase=event.type
}

export async function readChat(response:Response,receive:(event:Progress)=>void){
 if(!response.ok){
  const body=await response.json().catch(()=>null)
  throw Error(body?.error||'问答服务不可用，请检查本机网关。')
 }
 if(!response.headers?.get('content-type')?.includes('application/x-ndjson')){
  receive({type:'final',result:await response.json()})
  return
 }
 const reader=response.body!.getReader(),decoder=new TextDecoder()
 let pending=''
 try{
  while(true){
   const {value,done}=await reader.read()
   pending+=decoder.decode(value,{stream:!done})
   const lines=pending.split('\n')
   pending=done?'':lines.pop()!
   for(const line of lines){
    if(!line.trim())continue
    const event=JSON.parse(line) as Progress
    receive(event)
    if(event.type==='final')return
   }
   if(done)throw Error('连接中断，未收到最终回答。')
  }
 }finally{await reader.cancel().catch(()=>{})}
}

export const products=Object.entries({'1h_3h':2,'1h_24':24,'3h_8':8}).flatMap(([product,n])=>
 Array.from({length:n},(_,i)=>{
  const head=i+1
  const [name,window]=product==='1h_3h'?['短临预测','未来'+(i?3:1)+'小时']:
   product==='1h_24'?['逐小时预测','第'+head+'小时']:['三小时分段预测','未来'+i*3+'–'+head*3+'小时']
  return {product,head,key:product+' · 第'+head+'头',label:name+' · '+window,text:name+window}
 })
)
export type Range={start:string;end_exclusive:string;product:string;head:number}
export type Capabilities={line_ids:string[];is_mock:boolean;time:Range;forecast_ranges:Range[]}
export function makeSamples(line:string,time:string,window:string,cell:number|null,observationHours:number){
 const period=time+' 起的'+window
 const grid=cell===null?line+' 走廊':'格点 '+cell
 return [
  ['联合研判','layers','综合实况与格点预测','结合起报前'+observationHours+'小时实况落雷与格点概率，研判 '+line+' 线路在 '+period+'雷电风险。'],
  ['重点线路','sort','查看线路风险排行',period+'中，哪些线路需要重点值守？'],
  ['历史落雷','bolt','统计全域与线路走廊落雷','查询 '+time+' 起'+observationHours+'小时全域实况落雷，并统计 '+line+' 走廊落雷。'],
  ['网格预测','grid','查询选中格点或线路走廊',grid+' 在 '+period+'落雷概率是多少？'],
  ['防雷措施','tower','查找线路防护建议',line+' 线路有哪些防雷措施建议？'],
  ['预警报告','download','汇总风险与处置建议','结合起报前'+observationHours+'小时实况，生成 '+line+' 线路在 '+period+'雷电预警报告。'],
  ['当前帧落雷','live','按发送时的回放帧查询','当前回放帧全域落雷情况如何？'],
  ['多轮追问','ask','结合上文继续提问',line+' 风险怎么样？'],
  ['能力边界','info','了解数据和工具的适用范围','目前支持哪些查询和预测产品？']
 ]
}
