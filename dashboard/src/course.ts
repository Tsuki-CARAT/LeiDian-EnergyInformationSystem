import sample from '../../model_training/mock/probability_frame.mock.json'

export const products={'1h_24':'1h×24','3h_8':'3h×8','1h_3h':'1h&3h'}
export type Product=keyof typeof products
export const colors:Record<string,string>={'红':'#ff6479','橙':'#ff9955','黄':'#ffdf6e','蓝':'#52b6ff','未知':'#9faabc'}
export const gradeLowerBounds:Record<string,number[]>={probability:[.2,.35,.5],conditional_count:[2,5,10],conditional_peak_ka:[10,30,60]}
export const pct=(v:number)=>(v*100).toFixed(1)+'%'
export type Point=[number,number|null,string,number|null?,string?]
export type Frame=ReturnType<typeof adapt>&{
 sourceMeta?:Record<string,unknown>&{model_version?:string;stage?:string;threshold?:number;frame_time?:string;product?:string;head?:number}
 conditionalCount?:number[][];conditionalPeak?:number[][]
 gradeLowerBounds?:Record<string,number[]>
 verification?:{actual_count:number[][];actual_peak_ka:number[][];grades:Record<string,number[][]>;metrics:{tp:number;fp:number;fn:number;tn:number;POD:number|null;FAR:number|null;CSI:number|null}}|null
 verificationError?:string
}
export const pad=(v:number)=>String(v).padStart(2,'0')
export const clock=(i:number)=>pad(Math.floor(i/4))+':'+pad(i%4*15)
export const beijing=(iso:string)=>new Date(Date.parse(iso)+8*3600000).toISOString().slice(0,19).replace('T',' ')
const valid=(v:number)=>Number.isFinite(v)&&v>=0&&v<=1
const level:Record<string,string>={high:'红',medium:'橙',low:'蓝',unknown:'未知'}
// The demo and validator use the contract, never metadata from the sample file.
const schemaVersion='1.0.0'
const gridSpec={
 rows:65,cols:71,resolution_km:2,
 cell_id_formula:'row * 71 + col',coordinate_origin:'bottom_left_zero_based'
} as const
type FrameInput=Omit<typeof sample,'model_version'>&{model_version:string|null}
export function adapt(raw:FrameInput,paths:Record<string,number[]>={}){
 const grid=raw?.grid
 if(raw?.schema_version!==schemaVersion)throw Error('schema_version 缺失或无效，帧版本须为 '+schemaVersion)
 if(!grid||typeof grid!=='object'||Array.isArray(grid))throw Error('grid 缺失或无效，无法读取网格配置')
 for(const key of Object.keys(gridSpec) as (keyof typeof gridSpec)[]){
  if(grid[key]!==gridSpec[key])throw Error('grid.'+key+' 缺失或无效，应为 '+gridSpec[key])
 }
 if(typeof raw.product!=='string'||!Object.hasOwn(products,raw.product))throw Error('product 产品线缺失或无效')
 if(typeof raw.is_mock!=='boolean')throw Error('is_mock 数据来源标识缺失或无效')
 if(!Object.hasOwn(raw,'model_version'))throw Error('model_version 必填字段缺失')
 if(raw.model_version!==null&&typeof raw.model_version!=='string')throw Error('model_version 类型无效，须为字符串或 null')
 if(!Number.isFinite(Date.parse(raw.frame_time))||! /T\d\d:(00|15|30|45):00(?:\.0+)?(?:Z|[+-]\d\d:\d\d)$/.test(raw.frame_time))throw Error('帧时间须按 15 分钟对齐')
 if(!Array.isArray(raw.probability_grid)||raw.probability_grid.length!==65||!raw.probability_grid.every(r=>Array.isArray(r)&&r.length===71&&r.every(valid)))throw Error('probability_grid 缺失或无效，概率场须为 65×71，概率在 0 到 1 之间')
 if(!Array.isArray(raw.lightning_points)||raw.lightning_points.some(p=>!p))throw Error('lightning_points 落雷点字段缺失或无效')
 if(!Array.isArray(raw.line_risks)||raw.line_risks.some(l=>!l))throw Error('line_risks 线路风险字段缺失或无效')
 const points=raw.lightning_points.map(({cell_id,row,col,event_time}):Point=>{
  if(!Number.isInteger(row)||!Number.isInteger(col)||row<0||row>=65||col<0||col>=71||row*71+col!==cell_id||!Number.isFinite(Date.parse(event_time)))throw Error('lightning_points 落雷时间或格点编号无效')
  return [cell_id,null,beijing(event_time).slice(11,19)]
 })
 const lines=raw.line_risks.map(({line_id,risk_level,risk_probability})=>{
  if(typeof line_id!=='string'||!line_id||!valid(risk_probability)||!Object.hasOwn(level,risk_level))throw Error('line_risks 线路风险字段无效')
  return {line_id,risk_level:level[risk_level],risk_score:risk_probability,cells:paths[line_id]||[]}
 }).sort((a,b)=>b.risk_score-a.risk_score)
 const productKey=raw.product as Product
 return {time:raw.frame_time,productKey,product:products[productKey],probability:raw.probability_grid.flat(),lines,points,mock:raw.is_mock}
}
export const shared=()=>adapt(sample)
export const countAt=(i:number)=>Math.round(15+10*Math.sin(i*.24)+4*Math.cos(i*.47))
export function demo(product:Product,i:number,head:number){
 const start='2026-06-01T'+clock(i)
 const phase=i/9+head*.48+Object.keys(products).indexOf(product)
 const peaks=[[23+8*Math.cos(phase),39+7*Math.sin(phase),9,7],[46+9*Math.sin(phase),24,8,6],[35,55,5,4]]
 const probability_grid=Array.from({length:65},(_,y)=>Array.from({length:71},(_,x)=>{
   let p=.025
   for(const [a,b,w,h] of peaks){
    const u=(x-a+1.5*Math.sin(y/3))/w,v=(y-b+2*Math.sin(x/4+phase))/h
    p+=.82*Math.exp(-.5*((u+v*.4)**2+v*v))
   }
   return Math.min(1,p)
 }))
 const paths:Record<string,number[]>={}
 const line_risks=Array.from({length:8},(_,k)=>{
  const line_id='DEMO-'+pad(k+1)
  const cells=Array.from({length:11},(_,j)=>(15+(k*7)%32+j)*71+10+k*6+Math.round(3*Math.sin(j*.32+k)))
  paths[line_id]=cells
  const risk_probability=cells.reduce((s,c)=>s+probability_grid[Math.floor(c/71)][c%71],0)/cells.length
  return {line_id,risk_probability,risk_level:risk_probability>=.5?'high':risk_probability>=.2?'medium':'low'}
 })
 const lightning_points=Array.from({length:countAt(i)},(_,j)=>{
   const row=11+(j*17+i*3)%43,col=12+(j*j*3+7*i)%45
   return {row,col,cell_id:row*71+col,event_time:start+':'+pad(j)+'+08:00'}
 })
 return adapt({schema_version:schemaVersion,grid:gridSpec,model_version:null,
  product,frame_time:start+':00+08:00',probability_grid,line_risks,lightning_points,is_mock:true},paths)
}
export function exportText(name:string,body:string){
  const link=document.createElement('a')
  link.href=URL.createObjectURL(new Blob([body],{type:'text/plain;charset=utf-8'}))
  link.download=name
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),5000)
}
