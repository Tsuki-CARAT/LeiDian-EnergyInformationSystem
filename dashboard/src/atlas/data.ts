import {json} from '../forecast'
export type Strike = [number,number,string]
export type Line = {id:string;kv:number;faults:number;towers:number[]}
export type Day = {frames:Strike[][];outside:number[]}
export const pad=(n:number)=>String(n).padStart(2,'0')
export const time=(i:number)=>pad(Math.floor(i/4)%24)+':'+pad(i%4*15)
export const date=(d:number)=>'2026-06-'+pad(d)
export const format=(n:number)=>n.toLocaleString('en-US')
export const pct=(n:number|null)=>n!==null&&Number.isFinite(n)?(n*100).toFixed(1)+'%':'—'
export const signed=(n:number)=>(n>0?'+':'')+n.toFixed(1)
export const N=65*71
const pending=new Map<string,Promise<any>>()
const resolve=new Map<string,(v:any)=>void>()
export function load<T>(key:'shanghai'):Promise<T>{
 if(!pending.has(key)){
  const p=new Promise<T>((ok,fail)=>{
   const script=document.createElement('script')
   ;(window as any).stormAtlas=(name:string,obj:unknown)=>resolve.get(name)?.(obj)
   resolve.set(key,obj=>{resolve.delete(key);ok(obj)})
   script.src=new URL('../../public/atlas/shanghai.js',import.meta.url).href
   const bad=()=>{pending.delete(key);resolve.delete(key);script.remove();fail(Error('本地数据不可用，请重新生成离线数据。'))}
   script.onerror=bad
   script.onload=()=>{if(resolve.has(key))bad();else script.remove()}
   document.head.appendChild(script)
  })
  pending.set(key,p)
 }
 return pending.get(key)!
}
export function replayFrameForChat(isLive:boolean,playing:boolean,hasFrame:boolean,stamp:string):string|null{
 if(!isLive||!playing||!hasFrame||!stamp)return null
 return stamp.replace(' ','T')+':00+08:00'
}
export async function loadRange(d:number,version:string){
 const body=await json('/api/dashboard/day?day='+date(d))
 if(!body.ok||body.day!==date(d)||body.version!==version||body.frames?.length!==96||body.outside?.length!==96||
    !body.frames.every((f:Strike[])=>Array.isArray(f)&&f.every(([id,ka,t])=>Number.isInteger(id)&&id>=0&&id<N&&Number.isFinite(ka)&&typeof t==='string')))
  throw Error('观测日期、数据版本或格点记录不一致。')
 return {today:body as Day,version}
}
export function summarise(events:Strike[]){
 const count=new Float64Array(N),power=new Float64Array(N)
 const bins=Array.from({length:5},()=>[0,0,0])
 let positive=0,negative=0,peak=0,sum=0,active=0
 for(const [id,v] of events){
  const mag=Math.abs(v)
  if(!count[id]++)active++
  power[id]=Math.max(power[id],mag)
  if(v>0)positive++
  if(v<0)negative++
  sum+=mag;peak=Math.max(mag,peak)
  bins[mag<5?0:mag<10?1:mag<20?2:mag<40?3:4][v>0?0:v<0?1:2]++
 }
 return {count,power,bins,positive,negative,active,peak,mean:sum/events.length}
}
export function blur(a:Float64Array,sigma:number){
 if(sigma<.01)return a
 const r=Math.ceil(3*sigma),w=Array.from({length:r+1},(_,i)=>Math.exp(-i*i/(2*sigma*sigma)))
 function pass(v:Float64Array,width:number,stride:number){
  const out=new Float64Array(N)
  for(let i=0;i<N;i++){
   const x=Math.floor(i/stride)%width
   let s=0,k=0
   for(let j=Math.max(-x,-r);j<=Math.min(r,width-1-x);j++){s+=v[i+j*stride]*w[Math.abs(j)];k+=w[Math.abs(j)]}
   out[i]=s/k
  }
  return out
 }
 return pass(pass(a,71,1),65,71)
}
export const products=['1h × 24','3h × 8','1h & 3h']
export function interval(product:number,h:number){
 const size=product===1||product===2&&h===1?12:4
 const start=product===2?0:h*size
 return {start,size,label:start/4+' – '+(start+size)/4+' 小时'}
}
export const levels=['蓝','黄','橙','红']
export const colors=['#76abff','#f6dc72','#ff9847','#ff606b']
export function rank(lines:Line[],prob:Float64Array,top=false,limit=.35,multiplier=1){
 return lines.map(line=>{
  const all=line.towers.map(t=>prob[t])
  const values=top?[...all].sort((a,b)=>b-a).slice(0,10):all
  const score=values.reduce((a,b)=>a+b,0)/values.length*(line.kv/10)*(1+Math.min(5,line.faults)*.04*multiplier)
  return {...line,score,level:score>=.5?3:score>=.35?2:score>=.2?1:0,exposed:all.filter(v=>v>=limit).length}
 }).sort((a,b)=>b.score-a.score)
}
export function streamFrame(d:number,msg:any){
 const o=msg.observation,i=msg.frame_index
 if(msg.is_mock!==false||msg.source_kind!=='csv_historical_observation'||msg.mode!=='observation_replay'||msg.status!=='playing'||!Number.isInteger(i)||i<0||i>=96||
    o?.schema_version!=='observation.frame.v2'||msg.frame_time!==o.frame_time||
    Date.parse(o.frame_time)!==Date.parse(date(d)+'T'+time(i)+':00+08:00'))throw Error('回放时间不匹配')
 const events:Strike[]=o.events.filter((v:any)=>v.in_grid).map((v:any)=>{
  if(!Number.isInteger(v.cell_id)||v.cell_id<0||v.cell_id>=N||!Number.isFinite(v.current_ka))throw Error('观测字段不完整')
  const ms=Date.parse(v.event_time)
  if(!(ms>=Date.parse(o.frame_time)&&ms<Date.parse(o.frame_time)+900000))throw Error('观测时段不匹配')
  return [v.cell_id,v.current_ka,new Date(ms+28800000).toISOString().slice(11,23)]
 })
 if(events.length!==o.summary.in_grid_count)throw Error('入格次数不一致')
 return {events,index:i,outside:o.summary.out_of_grid_count}
}
