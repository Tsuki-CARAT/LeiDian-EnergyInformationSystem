import {adapt,gradeLowerBounds,type Frame,type Product,type Point} from './course'

export type ForecastRange={product:Product;head:number;start:string;frames:number;stage:string;count_available:boolean;intensity_available:boolean}
export type Verification={
 source_kind:string
 meta:Record<string,unknown>&{frame_time:string;product:Product;head:number;model_version:string;sidecar_sha256:string}
 lightning_points:{row:number;col:number;cell_id:number;event_time:string;current_ka:number}[]
 actual_count:number[][]
 actual_peak_ka:number[][]
 grades:Record<string,number[][]>
 grade_lower_bounds:Record<string,number[]>
 metrics:{tp:number;fp:number;fn:number;tn:number;POD:number|null;FAR:number|null;CSI:number|null}
}
export type ForecastView=Omit<Frame,'lines'|'sourceMeta'|'verification'>&{
 lines:{line_id:string;risk_level:string;risk_score:number;tower_count:number;exposed_towers:number;tower_prob_mean:number;cells:number[]}[]
 sourceMeta:Record<string,unknown>&{frame_time:string;product:Product;head:number;model_version:string;sidecar_sha256:string;valid_start:string;valid_end:string;threshold:number;stage:string}
 conditionalCount:number[][]
 conditionalPeak:number[][]
 gradeLowerBounds:Record<string,number[]>
 verification:Verification|null
 verificationError:string
}
const gridShape=(v:unknown)=>Array.isArray(v)&&v.length===65&&v.every(row=>Array.isArray(row)&&row.length===71&&row.every(v=>Number.isFinite(v)&&v>=0))

export async function json(url:string,signal?:AbortSignal){
 let response:Response
 try{response=await fetch(url,{cache:'no-store',signal})}
 catch{throw Error('无法连接本机网关，请检查服务是否已启动。')}
 let body:unknown
 try{body=await response.json()}catch{throw Error('服务返回了无法读取的数据。')}
 if(!response.ok){
  const problem=body as {error?:string;detail?:string}
  throw Error(problem?.error||problem?.detail||'本地数据接口不可用。')
 }
 return body as Record<string,any>
}

export async function loadForecastRanges():Promise<ForecastRange[]>{
 const body=await json('/api/capabilities')
 const data=body.data
 if(body.ok!==true||!data||!Array.isArray(data.forecast_ranges))throw Error('本地预测能力信息缺失。')
 return data.forecast_ranges.filter((r:ForecastRange)=>r.stage==='frozen'&&r.frames>0)
}

export async function loadFrozenForecast(time:string,product:Product,head:number,signal?:AbortSignal):Promise<ForecastView>{
 const q=new URLSearchParams({time,product,head:String(head)})
 const payload=await json('/api/forecast?'+q,signal)
 const meta=payload.meta
 if(payload.ok!==true||!meta||meta.is_mock!==false||meta.stage!=='frozen'||meta.product!==product||meta.head!==head||meta.frame_time!==time){
  throw Error('预测帧缺失、错版或不是冻结的真实预测，已清空当前显示。')
 }
 if(payload.frame?.is_mock!==false||payload.frame.product!==product||Date.parse(payload.frame.frame_time)!==Date.parse(time)||!Number.isFinite(meta.threshold)||!(Date.parse(meta.valid_start)<Date.parse(meta.valid_end))||!meta.model_version||!meta.sidecar_sha256||payload.frame?.model_version!==meta.model_version||!Array.isArray(payload.rank)||!gridShape(payload.conditional_count)||!gridShape(payload.conditional_peak_ka)){
  throw Error('冻结预测字段不完整，已清空当前显示。')
 }
 const base=adapt(payload.frame)
 const frame:ForecastView={
  ...base,
  lines:payload.rank.map((r:{line_id:string;risk_level:string;risk_score:number;tower_count:number;exposed_towers:number;tower_prob_mean:number})=>({
   line_id:r.line_id,risk_level:r.risk_level,risk_score:r.risk_score,tower_count:r.tower_count,
   exposed_towers:r.exposed_towers,tower_prob_mean:r.tower_prob_mean,cells:[]
  })),
  points:[],sourceMeta:meta,conditionalCount:payload.conditional_count,
  conditionalPeak:payload.conditional_peak_ka,gradeLowerBounds,verification:null,verificationError:''
 }
 if(meta.verification_available===false){
  frame.verificationError='有效窗超出 6 月实况范围，完整同窗校验不可用。'
  return frame
 }
 const vq=new URLSearchParams({...Object.fromEntries(q.entries()),sidecar_sha256:meta.sidecar_sha256})
 try{
  const check=await json('/api/forecast/verification?'+vq,signal) as unknown as Verification
  if(check.source_kind!=='post_event_verification'||check.meta.sidecar_sha256!==meta.sidecar_sha256||check.meta.frame_time!==meta.frame_time||check.meta.product!==product||check.meta.head!==head||check.meta.model_version!==meta.model_version||check.meta.valid_start!==meta.valid_start||check.meta.valid_end!==meta.valid_end||!gridShape(check.actual_count)||!gridShape(check.actual_peak_ka)||!Array.isArray(check.lightning_points)||!check.grade_lower_bounds||!['probability','conditional_count','conditional_peak_ka'].every(k=>gridShape(check.grades?.[k])&&Array.isArray(check.grade_lower_bounds[k]))) {
   frame.verificationError='同窗校验版本不一致，已清空实况与指标。'
   return frame
  }
  if(!check.metrics||check.lightning_points.some(e=>!Number.isInteger(e.cell_id)||e.cell_id<0||e.cell_id>=4615||!Number.isFinite(e.current_ka)||!(Date.parse(e.event_time)>=Date.parse(meta.valid_start)&&Date.parse(e.event_time)<Date.parse(meta.valid_end))))throw Error('同窗事件字段或时间无效。')
  frame.verification=check
  frame.gradeLowerBounds=check.grade_lower_bounds
  frame.points=check.lightning_points.map(e=>[e.cell_id,null,new Date(Date.parse(e.event_time)+8*3600000).toISOString().slice(11,19),e.current_ka] as Point)
 }catch(e){
  frame.verificationError=e instanceof Error?`同窗校验不可用，已清空实况与指标。${e.message}`:'同窗校验不可用，已清空实况与指标。'
 }
 return frame
}
