import {blur,load,signed} from './data'
import {clamp,colors,type View,type Hit} from './surface'
import {cluster,markers} from './markers'
export const CITY_SCENE='上海'
export type District={name:string;center:[number,number];path:string}
type Layer='lake'|'park'|'rivers'|'suzhou'|'huangpu'|'freeway'|'major'|'second'|'local'|'streets'|'rail'|'coast'|'land'
type Shanghai=Record<Layer,string>&{districts:District[];labels:[string,string,number,number][]}
export type CityCamera={x:number;y:number;zoom:number;roads:boolean;water:boolean;names:boolean;overlay:boolean;district:string}
export const startCity=():CityCamera=>({x:0,y:0,zoom:1,roads:true,water:true,names:true,overlay:true,district:''})
export function cityScale(zoom:number){
 // Tilt the citywide overview. Approach an orthographic plan at street level.
 const x=.065*zoom
 return {x,y:x*Math.min(1,.64+(zoom-1)*.18)}
}
export function screen(cam:CityCamera,px:number,py:number){
 const k=cityScale(cam.zoom)
 return {x:522+(px-cam.x)*k.x,y:369+(py-cam.y)*k.y}
}
export function zoomCity(cam:CityCamera,factor:number,x=522,y=369){
 const prev=cityScale(cam.zoom)
 cam.zoom=clamp(cam.zoom*factor,1,32)
 const next=cityScale(cam.zoom)
 cam.x=clamp(cam.x+(x-522)*(1/prev.x-1/next.x),-6300,7000)
 cam.y=clamp(cam.y+(y-369)*(1/prev.y-1/next.y),-6800,6400)
 if(cam.zoom===1)Object.assign(cam,{x:0,y:0,district:''})
}
export function cityGrid(cam:CityCamera,id:number){
 // Explicit scenario transform only. There is no geolocation in the teaching grid.
 return screen(cam,((id%71)-35)*200,(32-Math.floor(id/71))*200)
}
const landmarks:[string,number,number][]=[
 ['人民广场',121.473,31.232],['东方明珠',121.495,31.242],['外滩',121.49,31.24],
 ['豫园',121.492,31.227],['陆家嘴',121.505,31.239],['静安寺',121.443,31.224],
 ['上海南站',121.43,31.155],['虹桥枢纽',121.318,31.196],['浦东国际机场',121.805,31.145],
 ['上海站',121.451,31.25],['世纪公园',121.548,31.215],['迪士尼度假区',121.662,31.144],
 ['朱家角',121.055,31.111],['佘山',121.183,31.096],['滴水湖',121.927,30.899],['淀山湖',120.98,31.111]
]
export async function getCity(){
 const data=await load<Shanghai>('shanghai')
 const layers:Partial<Record<Layer,Path2D>>={}
 const outline=new Path2D()
 const districts=data.districts.map(d=>{
  const shape=new Path2D(d.path)
  outline.addPath(shape);return {...d,shape}
 })
 const base=document.createElement('canvas');base.width=1620;base.height=1068
 const ctx=base.getContext('2d')!
 let previous=''
 function paintBase(cam:CityCamera){
  const key=JSON.stringify(cam)
  if(key===previous)return
  const k=cityScale(cam.zoom),origin=screen(cam,0,0)
  ctx.resetTransform();ctx.clearRect(0,0,base.width,base.height)
  ctx.save();ctx.scale(1.5,1.5);ctx.translate(origin.x,origin.y);ctx.scale(k.x,k.y)
  ctx.lineCap='round';ctx.lineJoin='round'
  const px=Math.sqrt(k.x*k.y)
  function trace(path:Path2D,color:string,width:number){
   ctx.strokeStyle=color;ctx.lineWidth=width/px;ctx.stroke(path)
  }
  function layer(key:Layer,color:string,width=0){
   if(!data[key])return
   const path=layers[key]??=new Path2D(data[key])
   if(width)trace(path,color,width)
   else {ctx.fillStyle=color;ctx.fill(path)}
  }
  if(cam.zoom<2.5){
   for(let i=11;i>=1;i--){
    ctx.save();ctx.translate(0,i/k.y)
    ctx.fillStyle=i>8?'#0e344e':'#15506a';ctx.fill(outline)
    if(i===11)trace(outline,'#3994ac88',1.8)
    ctx.restore()
   }
  }
  ctx.fillStyle='#0c2b40';ctx.fill(outline)
  ctx.save()
  if(data.land)ctx.clip(layers.land??=new Path2D(data.land))
  const tones=['#193449','#1c3c50','#19374a','#1a3d53','#1c354a','#1a344b']
  for(const [i,d] of districts.entries()){
   ctx.fillStyle=d.name===cam.district?'#235364':tones[i%tones.length]
   ctx.fill(d.shape)
  }
  ctx.save()
  ctx.clip(outline)
  layer('park','#174a48')
  if(cam.water){
   layer('lake','#0c2947')
   layer('rivers','#25759599',cam.zoom<2?.63:1.1)
  }
  if(cam.roads){
   if(cam.zoom>=5)layer('streets','#54768993',.8)
   if(cam.zoom>=1.7)layer('local','#60859970',.9)
   layer('second',cam.zoom<2?'#6499ad41':'#6597a898',cam.zoom<2?.65:1.2)
   layer('rail','#8885af80',.85)
   layer('major',cam.zoom<2?'#6cacc17a':'#8fbdccbb',cam.zoom<2?.86:1.55)
   layer('freeway','#0e263a',cam.zoom<2?2.1:3.6)
   layer('freeway','#c8ad76',cam.zoom<2?.93:1.9)
  }
  ctx.restore()
  ctx.restore()
  for(const d of districts)trace(d.shape,d.name===cam.district?'#fff2a7':'#69a5bdac',d.name===cam.district?2.5:1.25)
  ctx.save();ctx.clip(outline)
  layer('coast','#63bed6ad',1.6)
  ctx.restore()
  if(cam.water){
   layer('suzhou','#44c2da',clamp(6*px,1.25,12))
   layer('huangpu','#5be2f7',clamp(44*px+1.4,3.7,70))
   layer('huangpu','#1071a1',clamp(44*px,1.9,68))
  }
  ctx.restore();previous=key
 }
 const heat=document.createElement('canvas');heat.width=71;heat.height=65
 const hc=heat.getContext('2d')!
 const palette=colors.map(s=>[1,3,5].map(i=>parseInt(s.slice(i,i+2),16)))
 function drawHeat(c:CanvasRenderingContext2D,v:View,cam:CityCamera){
  const a=blur(v.raw,v.sigma),max=Math.max(...a,.00001),image=hc.createImageData(71,65)
  for(let id=0;id<a.length;id++){
   const value=v.metric===1?a[id]:Math.log1p(a[id]*90/max)/Math.log(91)
   const t=clamp(value*(v.threshold?clamp(value/v.threshold):1)),z=t*7.999,i=Math.floor(z)
   const dest=((64-Math.floor(id/71))*71+id%71)*4
   for(let j=0;j<3;j++)image.data[dest+j]=palette[i][j]+(palette[i+1][j]-palette[i][j])*(z-i)
   image.data[dest+3]=clamp(t*1.45)*192*v.opacity
  }
  hc.putImageData(image,0,0)
  const a0=screen(cam,-7100,-6500),b0=screen(cam,7100,6500)
  c.save();c.imageSmoothingEnabled=true;c.imageSmoothingQuality='high'
  c.drawImage(heat,a0.x,a0.y,b0.x-a0.x,b0.y-a0.y);c.restore()
 }
 function district(cam:CityCamera,x:number,y:number){
  const origin=screen(cam,0,0),k=cityScale(cam.zoom)
  return districts.find(d=>ctx.isPointInPath(d.shape,(x-origin.x)/k.x,(y-origin.y)/k.y))
 }
 function draw(c:CanvasRenderingContext2D,cam:CityCamera,v:View):Hit[]{
  paintBase(cam)
  c.save();c.setTransform(1.5,0,0,1.5,0,0);c.clearRect(0,0,1080,712)
  c.drawImage(base,0,0,1080,712)
  const hits:Hit[]=[]
  if(cam.overlay&&v.layers[0])drawHeat(c,v,cam)
  const groups=cam.overlay&&v.layers[4]?cluster(v.events,id=>cityGrid(cam,id),v.filter,cam.zoom<1.4?146:99):[]
  const boxes=groups.map(({x,y})=>({x,y,w:38,h:20}))
  c.textAlign='center';c.textBaseline='middle';c.lineJoin='round'
  function label(name:string,x:number,y:number,size:number,color:string,bold=false,shift=false){
   if(x<24||x>1050||y<89||y>625)return
   c.font=(bold?'600 ':'')+size+'px "Microsoft YaHei",sans-serif'
   const w=c.measureText(name).width/2+(size<16?27:7),h=size<16?22:size*.65+2
   for(const [dx,dy] of shift?[[0,0],[0,-29],[0,29],[37,-25],[-37,25]]:[[0,0]]){
    const a=x+dx,b=y+dy
    if(a-w<4||a+w>1075||b<94||b>625||a+w>990&&(b<150||b>450)||boxes.some(r=>Math.abs(r.x-a)<r.w+w&&Math.abs(r.y-b)<r.h+h))continue
    c.lineWidth=bold?5:3.6;c.strokeStyle='#09182be6';c.strokeText(name,a,b)
    c.fillStyle=color;c.fillText(name,a,b);boxes.push({x:a,y:b,w,h})
    return
   }
  }
  if(cam.names){
   const at=(name:string,x:number,y:number,size:number,color:string,bold=false,shift=false)=>{
    const p=screen(cam,x,y);label(name,p.x,p.y,size,color,bold,shift)
   }
   if(cam.zoom<2)at('中心城区',-200,50,21,'#fff',true,true)
   for(const [i,d] of districts.entries()){
    if(i<7&&cam.zoom<2)continue
    const [x,y]=d.name==='崇明区'?[1450,-4920]:d.center
    at(d.name,x,y,cam.zoom<2?19:21,'#f3faff',true,true)
   }
   if(cam.water){
    at('长  江  口',2850,-3050,19,'#72cadd',false,true)
    at('杭  州  湾',-520,6070,19,'#72cadd')
    at('东　海',5560,1750,20,'#72cadd')
    at('黄浦江',-368,1800,16,'#84e1ee',false,true)
    at('苏州河',-830,193,16,'#84e1ee')
   }
   if(cam.zoom>=1.45)for(const [n,lon,lat] of landmarks)at(n,(lon-121.5)*9520,(31.26-lat)*11090,16,'#ffe0a2')
   if(cam.zoom>=2)for(const [name,kind,x,y] of data.labels){
    if(kind==='rivers'?!cam.water:!cam.roads)continue
    if((kind==='local'||kind==='second')&&cam.zoom<5||kind==='rivers'&&cam.zoom<9)continue
    at(name,x,y,14,kind==='rivers'?'#72d5f8':kind==='freeway'?'#ffe3ae':'#b7d0df')
   }
  }
  markers(c,groups,hits)
  if(cam.overlay&&v.focus!==null){
   const p=cityGrid(cam,v.focus)
   c.strokeStyle='#fff7be';c.lineWidth=2.5;c.beginPath();c.arc(p.x,p.y,14,0,Math.PI*2);c.stroke()
   if(v.selected&&v.layers[4])label(signed(v.selected[1])+' kA',p.x,p.y-29,18,'#ffeaad',true,true)
  }
  c.restore()
  return hits
 }
 return {draw,district,districts}
}
