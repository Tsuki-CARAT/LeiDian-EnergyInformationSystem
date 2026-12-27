// Synthetic fixtures for renderer and schema tests only.
import sample from '../../model_training/mock/probability_frame.mock.json'
import {adapt,clock,pad,products,type Product} from './course'
const schemaVersion='1.0.0'
const gridSpec={
 rows:65,cols:71,resolution_km:2,
 cell_id_formula:'row * 71 + col',coordinate_origin:'bottom_left_zero_based'
} as const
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
