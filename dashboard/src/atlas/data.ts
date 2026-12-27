export type Strike = [number,number,string]
export type Line = {id:string;kv:number;faults:number;towers:number[]}
export type Catalog = {lines:Line[];totals:number[];version:string;evaluation:string[][]}
export type Day = {frames:Strike[][];outside:number[]}
export const pad=(n:number)=>String(n).padStart(2,'0')
export const time=(i:number)=>pad(Math.floor(i/4)%24)+':'+pad(i%4*15)
export const date=(d:number)=>'2026-06-'+pad(d)
export const format=(n:number)=>n.toLocaleString('en-US')
export const pct=(n:number)=>Number.isFinite(n)?(n*100).toFixed(1)+'%':'—'
export const signed=(n:number)=>(n>0?'+':'')+n.toFixed(1)
export const N=65*71
function random(seed:number){
 let value=seed>>>0
 return ()=>{value=(value+0x6D2B79F5)|0;let t=value;t=Math.imul(t^(t>>>15),t|1);t^=t+Math.imul(t^(t>>>7),t|61);return ((t^(t>>>14))>>>0)/4294967296}
}
export function demoCatalog():Catalog{
 const lines=Array.from({length:8},(_,line)=>{
  const x0=5+(line%4)*16,y0=7+Math.floor(line/4)*28
  const towers=Array.from({length:24},(_,i)=>{
   const t=i/23,x=Math.round(x0+t*14),y=Math.round(y0+Math.sin(t*Math.PI*2+line)*8+t*12)
   return Math.max(0,Math.min(N-1,y*71+x))
  })
  return {id:'模拟线路-'+String.fromCharCode(65+line),kv:10,faults:line%4,towers}
 })
 const totals=Array.from({length:30*96},(_,slot)=>{
  const day=Math.floor(slot/96)+1,index=slot%96,hour=index/4,r=random(day*7919+index*104729)
  const center=4+(day*7%17),amp=day%5===0?15:day%3===0?8:4
  const pulse=Math.exp(-(((hour-center)/2.2)**2))*amp
  return Math.max(0,Math.round(.5+r()*1.8+pulse*(.25+r()*.45)))
 })
 return {lines,totals,version:'synthetic-demo-v1',evaluation:[]}
}
export function demoDay(day:number):Day{
 if(!Number.isInteger(day)||day<1||day>30)throw Error('演示日期超出范围')
 const rng=random(day*104729+202606),frames:Strike[][]=[],outside:number[]=[]
 const center=4+(day*7%17),amp=day%5===0?15:day%3===0?8:4
 for(let index=0;index<96;index++){
  const hour=index/4,pulse=Math.exp(-(((hour-center)/2.2)**2))*amp
  const count=Math.max(0,Math.round(.5+rng()*1.8+pulse*(.25+rng()*.45)))
  const focusX=8+Math.floor(rng()*54),focusY=8+Math.floor(rng()*48)
  const frame:Strike[]=[]
  for(let i=0;i<count;i++){
   const x=Math.max(0,Math.min(70,Math.round(focusX+(rng()-.5)*18)))
   const y=Math.max(0,Math.min(64,Math.round(focusY+(rng()-.5)*16)))
   const seconds=Math.floor(rng()*900),millis=Math.floor(rng()*1000)
   const magnitude=Number((1+rng()*34+(rng()<.06?rng()*28:0)).toFixed(1))*(rng()<.48?-1:1)
   frame.push([y*71+x,magnitude,pad(Math.floor(seconds/3600))+':'+pad(Math.floor(seconds/60)%60)+':'+pad(seconds%60)+'.'+String(millis).padStart(3,'0')])
  }
  frames.push(frame);outside.push(Math.floor(rng()*3))
 }
 return {frames,outside}
}
export function load<T>(key:string):Promise<T>{
 if(key==='index')return Promise.resolve(demoCatalog() as T)
 const match=/^day(\d+)$/.exec(key)
 if(match)return Promise.resolve(demoDay(Number(match[1])) as T)
 return Promise.reject(Error('未知的本地合成演示资源'))
}
export function replayFrameForChat(isLive:boolean,playing:boolean,hasFrame:boolean,stamp:string):string|null{
 if(!isLive||!playing||!hasFrame||!stamp)return null
 return stamp.replace(' ','T')+':00+08:00'
}
export async function loadRange(d:number,version:string,extended:boolean){
 const days=extended?[d-1,d,d+1].filter(n=>n>0&&n<31):[d]
 for(const key of pending.keys())if(key.startsWith('day')&&!resolve.has(key)&&!days.includes(+key.slice(3)))pending.delete(key)
 const result=await Promise.all(days.map(n=>load<Day>('day'+n)))
 const today=result[days.indexOf(d)]
 return {today,previous:days[0]<d?result[0].frames.slice(-4):[],next:days.at(-1)!>d?result.at(-1)!.frames:[],version}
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
// Transparent persistence reference. Only closed windows preceding the origin are inputs.
export function forecast(history:Strike[][],start:number,size:number){
 if(history.length!==4)return null
 const counts=new Float64Array(N),peaks=new Float64Array(N)
 for(const f of history)for(const [id,v] of f){counts[id]++;peaks[id]=Math.max(peaks[id],Math.abs(v))}
 const decay=Math.exp(-start/24)
 const expected=blur(counts,1).map(n=>n*size/4*decay)
 return {expected,prob:expected.map(n=>1-Math.exp(-n)),strength:peaks}
}
export function verify(prob:Float64Array,truth:Strike[][],size:number){
 if(truth.length!==size)return null
 const obs=summarise(truth.flat())
 let hit=0,miss=0,empty=0
 for(let i=0;i<N;i++){
  if(prob[i]>=.35){if(obs.count[i])hit++;else empty++}
  else if(obs.count[i])miss++
 }
 return {obs,hit,miss,empty,pod:hit/(hit+miss),far:empty/(hit+empty),csi:hit/(hit+miss+empty)}
}
export function streamFrame(d:number,msg:any){
 const o=msg.observation,i=msg.frame_index
 if(msg.mode!=='observation_replay'||msg.status!=='playing'||!Number.isInteger(i)||i<0||i>=96||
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
