import {blur,signed} from './data'
import {clamp,colors,type View,type Hit} from './surface'
import {cluster,markers} from './markers'

export type District={name:string;center:[number,number];path:string}
export type CityCamera={x:number;y:number;zoom:number;roads:boolean;water:boolean;names:boolean;overlay:boolean;district:string}
export const startCity=():CityCamera=>({x:0,y:0,zoom:1,roads:true,water:true,names:true,overlay:true,district:''})
export function cityScale(zoom:number){const x=.065*zoom;return {x,y:x*Math.min(1,.64+(zoom-1)*.18)}}
export function screen(cam:CityCamera,px:number,py:number){const k=cityScale(cam.zoom);return {x:522+(px-cam.x)*k.x,y:369+(py-cam.y)*k.y}}
export function zoomCity(cam:CityCamera,factor:number,x=522,y=369){
 const prev=cityScale(cam.zoom);cam.zoom=clamp(cam.zoom*factor,1,32);const next=cityScale(cam.zoom)
 cam.x=clamp(cam.x+(x-522)*(1/prev.x-1/next.x),-6300,7000);cam.y=clamp(cam.y+(y-369)*(1/prev.y-1/next.y),-6800,6400)
 if(cam.zoom===1)Object.assign(cam,{x:0,y:0,district:''})
}
export function cityGrid(cam:CityCamera,id:number){return screen(cam,((id%71)-35)*200,(32-Math.floor(id/71))*200)}

const centers:[number,number][]=[[-4200,-2700],[-1000,-2700],[2200,-2700],[-4200,1500],[-1000,1500],[2200,1500]]
const names=['示意区 A','示意区 B','示意区 C','示意区 D','示意区 E','示意区 F']
function regionPath(cx:number,cy:number,i:number){
 const w=1900+(i%3)*130,h=1650+(i%2)*210,path=new Path2D()
 const points=Array.from({length:9},(_,j)=>{
  const a=-Math.PI/2+j*Math.PI*2/9,r=1+Math.sin((j+1)*(i+2))*0.075
  return [cx+Math.cos(a)*w*r,cy+Math.sin(a)*h*r] as const
 })
 path.moveTo(points[0][0],points[0][1]);for(const [x,y] of points.slice(1))path.lineTo(x,y);path.closePath()
 return path
}
function routePath(seed:number,water=false){
 const path=new Path2D(),base=-6000+(seed%5)*2500
 for(let i=0;i<=48;i++){
  const x=-6200+i*260,y=water?Math.sin(i*.19+seed)*900+base:Math.sin(i*.12+seed)*300+base+(seed%3)*1300
  if(i===0)path.moveTo(x,y);else path.lineTo(x,y)
 }
 return path
}
export async function getCity(){
 const districts=centers.map(([x,y],i)=>({name:names[i],center:[x,y] as [number,number],path:'' ,shape:regionPath(x,y,i)}))
 const outline=new Path2D();districts.forEach(d=>outline.addPath(d.shape))
 const roads=Array.from({length:12},(_,i)=>routePath(i)),waterways=Array.from({length:3},(_,i)=>routePath(i+1,true))
 const base=document.createElement('canvas');base.width=1620;base.height=1068;const ctx=base.getContext('2d')!
 const heat=document.createElement('canvas');heat.width=71;heat.height=65;const hc=heat.getContext('2d')!
 const palette=colors.map(s=>[1,3,5].map(i=>parseInt(s.slice(i,i+2),16)))
 let previous=''
 function paintBase(cam:CityCamera){
  const key=JSON.stringify(cam);if(key===previous)return
  const k=cityScale(cam.zoom),origin=screen(cam,0,0)
  ctx.resetTransform();ctx.clearRect(0,0,base.width,base.height);ctx.save();ctx.scale(1.5,1.5);ctx.translate(origin.x,origin.y);ctx.scale(k.x,k.y)
  ctx.lineJoin='round';ctx.lineCap='round'
  for(let i=10;i>0;i--){ctx.save();ctx.translate(0,i/k.y);ctx.fillStyle=i>7?'#10324a':'#16465d';ctx.fill(outline);ctx.restore()}
  ctx.fillStyle='#0c2b40';ctx.fill(outline)
  const tones=['#193449','#1c3c50','#19374a','#1a3d53','#1c354a','#1a344b']
  districts.forEach((d,i)=>{ctx.fillStyle=d.name===cam.district?'#235364':tones[i%tones.length];ctx.fill(d.shape);ctx.strokeStyle='#69a5bdac';ctx.lineWidth=18/k.x;ctx.stroke(d.shape)})
  if(cam.roads){ctx.strokeStyle='#a7c9d866';ctx.lineWidth=26/k.x;roads.forEach(p=>ctx.stroke(p));ctx.strokeStyle='#e0c487aa';ctx.lineWidth=10/k.x;roads.slice(0,4).forEach(p=>ctx.stroke(p))}
  if(cam.water){ctx.strokeStyle='#40b8d888';ctx.lineWidth=60/k.x;waterways.forEach(p=>ctx.stroke(p));ctx.strokeStyle='#62d6e6aa';ctx.lineWidth=17/k.x;waterways.forEach(p=>ctx.stroke(p))}
  ctx.restore();previous=key
 }
 function drawHeat(c:CanvasRenderingContext2D,v:View,cam:CityCamera){
  const a=blur(v.raw,v.sigma),max=Math.max(...a,.00001),image=hc.createImageData(71,65)
  for(let id=0;id<a.length;id++){
   const value=v.metric===1?a[id]:Math.log1p(a[id]*90/max)/Math.log(91),t=clamp(value*(v.threshold?clamp(value/v.threshold):1)),z=t*7.999,i=Math.floor(z)
   const dest=((64-Math.floor(id/71))*71+id%71)*4
   for(let j=0;j<3;j++)image.data[dest+j]=palette[i][j]+(palette[i+1][j]-palette[i][j])*(z-i)
   image.data[dest+3]=clamp(t*1.45)*192*v.opacity
  }
  hc.putImageData(image,0,0);const a0=screen(cam,-7100,-6500),b0=screen(cam,7100,6500)
  c.save();c.imageSmoothingEnabled=true;c.imageSmoothingQuality='high';c.drawImage(heat,a0.x,a0.y,b0.x-a0.x,b0.y-a0.y);c.restore()
 }
 function district(cam:CityCamera,x:number,y:number){const origin=screen(cam,0,0),k=cityScale(cam.zoom);return districts.find(d=>ctx.isPointInPath(d.shape,(x-origin.x)/k.x,(y-origin.y)/k.y))}
 function draw(c:CanvasRenderingContext2D,cam:CityCamera,v:View):Hit[]{
  paintBase(cam);c.save();c.setTransform(1.5,0,0,1.5,0,0);c.clearRect(0,0,1080,712);c.drawImage(base,0,0,1080,712)
  const hits:Hit[]=[]
  if(cam.overlay&&v.layers[0])drawHeat(c,v,cam)
  const groups=cam.overlay&&v.layers[4]?cluster(v.events,id=>cityGrid(cam,id),v.filter,cam.zoom<1.4?146:99):[]
  const boxes=groups.map(({x,y})=>({x,y,w:38,h:20}))
  c.textAlign='center';c.textBaseline='middle';c.lineJoin='round'
  function label(name:string,x:number,y:number){
   if(!cam.names||x<24||x>1050||y<89||y>625||boxes.some(r=>Math.abs(r.x-x)<65&&Math.abs(r.y-y)<28))return
   c.font='600 19px "Microsoft YaHei",sans-serif';c.lineWidth=5;c.strokeStyle='#09182be6';c.strokeText(name,x,y);c.fillStyle='#f3faff';c.fillText(name,x,y);boxes.push({x,y,w:60,h:20})
  }
  districts.forEach(d=>{const p=screen(cam,d.center[0],d.center[1]);label(d.name,p.x,p.y)})
  markers(c,groups,hits)
  if(cam.overlay&&v.focus!==null){const p=cityGrid(cam,v.focus);c.strokeStyle='#fff7be';c.lineWidth=2.5;c.beginPath();c.arc(p.x,p.y,14,0,Math.PI*2);c.stroke();if(v.selected&&v.layers[4]){c.fillStyle='#ffeaad';c.font='bold 18px "Microsoft YaHei",sans-serif';c.fillText(signed(v.selected[1])+' kA',p.x,p.y-29)}}
  c.restore();return hits
 }
 return {draw,district,districts:districts.map(({name,center,path})=>({name,center,path}))}
}
