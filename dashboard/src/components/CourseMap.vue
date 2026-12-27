<script setup lang="ts">
import {camera,terrain,pickTile,type Tile,type XY} from '../projection'
import {countStrikes,drawStrikes,eventOffset,eventStyle,stormAreas,type Marker} from '../strikes'
import {onMounted,watch,ref} from 'vue'
import {colors,pct,type Frame,type Point} from '../course'
const p=defineProps<{frame:Frame;grouped:boolean;line:string;cell:number|null;threshold:number;sigma:number;opacity:number;layers:boolean[]}>()
const emit=defineEmits<{select:[cell:number,line:string,point:Point|null]}>()
const map=ref<HTMLCanvasElement>()
const hover=ref('')
let markers:Marker[]=[]
const activeArea=ref<Marker|null>(null)
let inset:{dx:number;dy:number;sx:number;sy:number}|undefined
const mapMode=ref(true)
const zoom=ref(true)
const view3d=ref(true)
const yaw=ref(0)
const pitch=ref(.72)
const zoom3d=ref(1)
let dragging=false,lastPointer=[0,0]
function resetView(){yaw.value=0;pitch.value=.72;zoom3d.value=1}
function clamp(v:number,a:number,b:number){return Math.max(a,Math.min(b,v))}
let faces:Tile[]=[]
let strikeHits:{x:number;y:number;id:number;size:number;point:Point}[]=[]
let moved=false
function startOrbit(e:PointerEvent){
 moved=false
 if(!view3d.value)return
 dragging=true;lastPointer=[e.clientX,e.clientY]
 map.value?.setPointerCapture(e.pointerId)
}
function orbit(e:PointerEvent){
 if(!view3d.value||!dragging){inspect(e);return}
 const dx=e.clientX-lastPointer[0],dy=e.clientY-lastPointer[1]
 if(!moved&&Math.hypot(dx,dy)<3)return
 moved=true
 yaw.value+=dx*.012
 pitch.value=clamp(pitch.value+dy*.008,.35,1.18)
 lastPointer=[e.clientX,e.clientY]
}
function stopOrbit(){dragging=false}
function zoomOrbit(e:WheelEvent){
 if(!view3d.value)return
 e.preventDefault();zoom3d.value=clamp(zoom3d.value*(e.deltaY<0?1.08:.93),.65,1.8)
}
function trace(c:CanvasRenderingContext2D,points:XY[]){
 c.beginPath()
 points.forEach(({x,y},i)=>i?c.lineTo(x,y):c.moveTo(x,y))
}
function drawEvents(c:CanvasRenderingContext2D,pointAt:(id:number,offset:{col:number;row:number})=>XY){
 const byCell=new Map<number,Point[]>()
 for(const point of p.frame.points){const list=byCell.get(point[0])||[];list.push(point);byCell.set(point[0],list)}
 for(const [id,points] of byCell)points.forEach((point,index)=>{
  const offset=eventOffset(index,points.length),{x,y}=pointAt(id,offset),style=eventStyle(point[3])
  const radius=style.diameter/2
  strikeHits.push({x,y,id,size:style.diameter,point})
  c.beginPath();c.arc(x,y,radius,0,Math.PI*2);c.fillStyle=style.color;c.fill()
  c.lineWidth=1.4;c.strokeStyle='#061726';c.stroke()
  c.beginPath();c.arc(x-radius*.32,y-radius*.32,Math.max(1,radius*.18),0,Math.PI*2);c.fillStyle='#ffffffc9';c.fill()
 })
}
function draw3d(c:CanvasRenderingContext2D){
 const f=p.frame
 const {project,north}=camera(yaw.value,pitch.value,zoom3d.value)
 const tiles=terrain(smooth(f.probability,p.sigma),project)
 faces=[...tiles].sort((a,b)=>a.depth-b.depth)
 const at=(id:number)=>tiles[id].center
 c.save()
 c.lineJoin='round';c.lineCap='round'
 c.beginPath();c.rect(16,76,808,653);c.clip()
 const base=[project(-.5,-.5),project(70.5,-.5),project(70.5,64.5),project(-.5,64.5)]
 trace(c,base);c.closePath()
 c.fillStyle='#0d273e';c.fill()
 c.strokeStyle='#6296b5';c.lineWidth=1.5;c.stroke()
 for(const {corners,value} of faces){
  trace(c,corners);c.closePath()
  c.fillStyle='#11334a';c.fill()
  if(p.layers[0]){
   const v=Math.min(6,value*6),i=Math.min(5,Math.floor(v))
   const color=rgb[i].map((a,j)=>Math.round(a+(rgb[i+1][j]-a)*(v-i)))
   c.fillStyle='rgb('+color.join(',')+')'
   c.globalAlpha=p.opacity*Math.min(1,.15+value/p.threshold)
   c.fill();c.globalAlpha=1
  }
  c.strokeStyle=mapMode.value?'#92cbeb15':'#a7deff60'
  c.lineWidth=mapMode.value ? .45 : .8;c.stroke()
 }
 // Base routes, the selected line and at-risk cells are independent layers.
 for(const line of [...f.lines].sort((a,b)=>Number(a.line_id===p.line)-Number(b.line_id===p.line))){
  const focus=line.line_id===p.line&&p.layers[2]
  if(!line.cells.length||(!p.layers[1]&&!focus))continue
  trace(c,line.cells.map(at))
  c.strokeStyle='#041522cb';c.lineWidth=focus?8:5;c.stroke()
  c.strokeStyle=focus?'#fff':colors[line.risk_level];c.lineWidth=focus?4:2.5;c.stroke()
  if(focus){
   const {x,y}=at(line.cells[0])
   c.fillStyle='#07192c';c.fillRect(x-5,y-5,10,10)
   c.lineWidth=2;c.strokeRect(x-5,y-5,10,10)
  }
 }
 if(p.layers[3]){
  c.strokeStyle='#ff5365';c.lineWidth=2
  for(const line of f.lines)for(const id of line.cells)if(f.probability[id]>=.35){
   const {x,y}=at(id)
   c.beginPath();c.arc(x,y,4,0,2*Math.PI);c.stroke()
  }
 }
 if(p.cell!==null){
  trace(c,tiles[p.cell].corners);c.closePath()
  c.lineWidth=2;c.strokeStyle='#fff';c.stroke()
 }
 if(p.layers[4]){
  const counts=countStrikes(f.points)
  if(p.grouped){
   for(const area of stormAreas(counts)){
    const {x,y}=at(area.peak)
    const width=area.count===1?25:32+String(area.count).length*10
    markers.push({x,y,width,area})
    c.fillStyle='#061726';c.strokeStyle='#ffce63';c.lineWidth=1.4
    c.beginPath();c.roundRect(x-width/2,y-14,width,28,8);c.fill();c.stroke()
    c.save();c.translate(x-width/2+12,y)
    c.fillStyle='#ffd463';c.fill(new Path2D('M2 -10 L-7 1 H-1 L-3 10 L7 -2 H1 L4 -10 Z'))
    if(area.count>1){
     c.fillStyle='#fff';c.font='bold 16px Segoe UI';c.textAlign='left'
     c.fillText(String(area.count),10,5)
    }
    c.restore()
   }
  }else drawEvents(c,(id,offset)=>{const tile=tiles[id],a=tile.corners[0],across=tile.corners[1],north=tile.corners[3];return {x:tile.center.x+(across.x-a.x)*offset.col+(north.x-a.x)*offset.row,y:tile.center.y+(across.y-a.y)*offset.col+(north.y-a.y)*offset.row}})
 }
 c.restore()
 c.save();c.translate(784,54);c.rotate(north)
 trace(c,[{x:0,y:-20},{x:8,y:10},{x:0,y:5},{x:-8,y:10}]);c.closePath()
 c.fillStyle='#9ce5ff';c.fill();c.restore()
 c.fillStyle='#c1dfef';c.font='bold 16px Segoe UI';c.textAlign='center'
 c.fillText('N',784+33*Math.sin(north),59-33*Math.cos(north))
 c.font='16px Microsoft YaHei';c.textAlign='left'
 c.fillText('拖动旋转 · 滚轮缩放 · 点击格点查看原始概率',30,757)
 c.textAlign='right';c.fillText('俯仰 '+Math.round(pitch.value*180/Math.PI)+'°　缩放 '+Math.round(zoom3d.value*100)+'%',810,757)
}

const coverage=ref<number[]>([])

function outline(data:number[],t:number){
 const path=new Path2D()
 for(let y=0;y<64;y++)for(let x=0;x<70;x++){
  const id=y*71+x
  const a=[data[id],data[id+1],data[id+72],data[id+71]]
  if(Math.min(...a)>=t||Math.max(...a)<t)continue
  const xx=[x,x+1,x+1,x],yy=[y,y,y+1,y+1],hits:number[][]=[]
  for(let i=0;i<4;i++){
   const j=(i+1)%4
   if((a[i]>=t)===(a[j]>=t))continue
   const k=(t-a[i])/(a[j]-a[i])
   hits.push([35+11*(xx[i]+k*(xx[j]-xx[i])),751-11*(yy[i]+k*(yy[j]-yy[i]))])
  }
  if(hits.length===4&&(a[0]-t)*(a[2]-t)<(a[1]-t)*(a[3]-t))hits.unshift(hits.pop()!)
  for(let j=0;j<hits.length;j+=2){
   path.moveTo(hits[j][0],hits[j][1]);path.lineTo(hits[j+1][0],hits[j+1][1])
  }
 }
 return path
}
let boundary:Path2D|undefined
function loadMask(){
 // Synthetic domain used only by the moving demonstration.
 const field=Array.from({length:4615},(_,id)=>{
   const x=id%71,y=Math.floor(id/71)
   return +(((x-34+3*Math.sin(y*.23))/29)**2+((y-32+3*Math.sin(x*.34))/28)**2<1)
 })
 coverage.value=field.flatMap((v,i)=>v?[i]:[])
 boundary=outline(smooth(field,.85),.5)
 draw()
}
const pos=(id:number)=>[35+(id%71)*11,751-Math.floor(id/71)*11]
const stops=['#112e62','#155cba','#08b8e3','#32e2be','#f2e769','#ff8438','#ff3555']
const rgb=stops.map(v=>[1,3,5].map(i=>parseInt(v.slice(i,i+2),16)))
function smooth(data:number[],sigma:number){
 if(!sigma)return data
 const r=Math.ceil(3*sigma),w=Array.from({length:2*r+1},(_,i)=>Math.exp(-.5*((i-r)/sigma)**2))
 const sum=w.reduce((a,b)=>a+b)
 function pass(v:number[],dy:boolean){
  return v.map((_,id)=>{
   const x=dy?Math.floor(id/71):id%71
   let a=0
   for(let k=-r;k<=r;k++)a+=v[id+Math.max(-x,Math.min(k,(dy?64:70)-x))*(dy?71:1)]*w[k+r]
   return a/sum
  })
 }
 return pass(pass(data,false),true)
}
function draw(){
 const c=map.value?.getContext('2d')
 if(!c)return
 const f=p.frame
 c.setTransform(2,0,0,2,0,0)
 c.clearRect(0,0,840,790)
 markers=[];strikeHits=[];inset=undefined;activeArea.value=null
 if(view3d.value){draw3d(c);return}
 const pretty=mapMode.value
 c.fillStyle=pretty?'#081d36':'#0b2843';c.fillRect(29.5,41.5,781,715)
 c.save()
 c.beginPath();c.rect(29.5,41.5,781,715);c.clip()
 if(pretty&&boundary&&f.lines.some(l=>l.cells.length)){
  c.fillStyle='#103b58'
  for(const id of coverage.value){
   const [x,y]=pos(id)
   c.fillRect(x-5.5,y-5.5,11,11)
  }
  c.shadowColor='#2fa6cf';c.shadowBlur=18
  c.strokeStyle='#4cb7e1';c.lineWidth=2.5;c.stroke(boundary)
  c.shadowBlur=0
 }
 if(p.layers[0]){
  const field=f.probability
  const temp=document.createElement('canvas')
  temp.width=71;temp.height=65
  const tc=temp.getContext('2d')!
  const arr=smooth(field,p.sigma)
  const max=1
  arr.forEach((v,id)=>{
   const a=Math.min(6,v/max*6),i=Math.min(5,Math.floor(a))
   const col=rgb[i].map((x,j)=>Math.round(x+(rgb[i+1][j]-x)*(a-i)))
   tc.fillStyle='rgb('+col.join(',')+')'
   tc.globalAlpha=p.opacity*(Math.min(1,.15+v/Math.max(.01,p.threshold)))
   tc.fillRect(id%71,64-Math.floor(id/71),1,1)
  })
  c.imageSmoothingQuality='high';c.drawImage(temp,29.5,41.5,781,715)
  if(pretty){
   c.lineCap='round'
   for(const t of [.25,.50,.75]){
    const path=outline(arr,max*t)
    c.lineWidth=2.5;c.strokeStyle='#01162980';c.stroke(path)
    c.lineWidth=1.15;c.strokeStyle=t===.75?'#fff3a8':'#dbf9ffd9';c.stroke(path)
   }
  }
 }
 c.lineWidth=pretty?1:.7;c.strokeStyle=pretty?'#b8deff17':'#b8deff29';c.beginPath()
 for(let i=0;i<=71;i+=pretty?5:1){c.moveTo(29.5+i*11,41.5);c.lineTo(29.5+i*11,756.5)}
 for(let i=0;i<=65;i+=pretty?5:1){c.moveTo(29.5,41.5+i*11);c.lineTo(810.5,41.5+i*11)}
 c.stroke()
 if(pretty&&boundary&&f.lines.some(l=>l.cells.length)){
  c.strokeStyle='#86e7ff';c.lineWidth=1.55;c.stroke(boundary)
 }
 c.restore()
 c.font='14px Segoe UI';c.fillStyle='#82b8d7';c.textAlign='center'
 for(let x=0;x<=70;x+=5)c.fillText(String(x),35+x*11,777)
 for(let y=0;y<=64;y+=4)c.fillText(String(y),14,755-y*11)
 c.textAlign='left';c.font='16px Microsoft YaHei';c.fillText('65 × 71　每格 2 km　列号向东 →',30,26)
 if(pretty){
  c.fillStyle='#96d6f5';c.fillText(f.lines.some(l=>l.cells.length)?'青线 · 虚构演示区域':'抽象网格',465,26)
  c.fillStyle='#accbe0';c.font='15px Microsoft YaHei'
  c.fillText('0                 20 km',58,727)
  c.fillRect(60,735,110,2);c.fillRect(60,729,2,7);c.fillRect(169,729,2,7)
 }
 c.textAlign='right';c.fillText('北 ↑',810,26)
 const counts=countStrikes(f.points)
 const paths=[...f.lines].sort((a,b)=>Number(a.line_id===p.line)-Number(b.line_id===p.line))
 for(const line of paths){
  const focus=line.line_id===p.line
  const visible=p.layers[1]||(p.layers[2]&&focus)
  if(visible){
   const selected=focus&&p.layers[2]
   c.lineJoin='round';c.lineCap='round';c.beginPath()
   for(const id of line.cells){const [x,y]=pos(id);c.lineTo(x,y)}
   c.strokeStyle='#031326aa';c.lineWidth=selected?8:4;c.stroke()
   c.strokeStyle=selected?'#f5fcff':colors[line.risk_level]
   c.lineWidth=selected?4:2;c.stroke()
  }
  if(p.layers[3]){
   c.save()
   c.lineCap='round';c.lineWidth=3;c.strokeStyle='#ff5365'
   c.setLineDash([5,4])
   for(let i=0;i<line.cells.length;i++){
    const id=line.cells[i]
    if(f.probability[id]<.35)continue
    const [x,y]=pos(id)
    c.beginPath()
    for(const j of [i-1,i+1]){
     const other=line.cells[j]
     if(other===undefined)continue
     const [u,v]=pos(other)
     c.moveTo(x,y);c.lineTo((x+u)/2,(y+v)/2)
    }
    if(line.cells.length===1){c.moveTo(x-3,y);c.lineTo(x+3,y)}
    c.stroke()
   }
   c.restore()
  }
 }
 if(p.layers[4]){
  if(p.grouped)markers=drawStrikes(c,counts,true)
  else drawEvents(c,(id,offset)=>{const [x,y]=pos(id);return {x:x+offset.col*11,y:y-offset.row*11}})
 }
 // Keep the map annotations clear of the numbered lightning markers.
 const labelY=(cx:number,cy:number)=>{
  for(const offset of [0,-42,42,-84,84,-126,126]){
   const y=cy+offset
   if(y>64&&y<736&&!markers.some(m=>Math.abs(m.x-cx)<88+m.width/2&&Math.abs(m.y-y)<36))return y
  }
  return cy
 }
 if(pretty&&p.layers[2]){
  const line=f.lines.find(l=>l.line_id===p.line)
  if(line?.cells.length){
   const [x,y]=pos(line.cells[0]),tx=x>530?x-265:x+74,ty=labelY(tx+101,y<175?y+106:y-106)
   c.lineWidth=1.6;c.strokeStyle='#f6fcff';c.beginPath();c.moveTo(x,y);c.lineTo(tx,ty);c.lineTo(tx+20,ty);c.stroke()
   c.fillStyle='#061729ed';c.fillRect(tx+20,ty-18,163,36)
   c.strokeRect(tx+20,ty-18,163,36)
   c.font='600 17px Segoe UI';c.fillStyle='#fff';c.textAlign='center'
   c.fillText(line.line_id+' · '+pct(line.risk_score),tx+101,ty+6)
  }
 }
 if(pretty&&p.layers[0]){
  const peak=Math.max(...f.probability)
  if(peak>0){
   const [x,y]=pos(f.probability.indexOf(peak))
   const tx=x<415?x+95:x-95,ty=labelY(tx,y<600?y+80:y-80)
   c.lineWidth=1.6;c.strokeStyle='#ffd980';c.beginPath();c.arc(x,y,10,0,Math.PI*2);c.stroke()
   c.beginPath();c.moveTo(x,y);c.lineTo(tx,ty);c.stroke()
   c.fillStyle='#142339f5';c.fillRect(tx-66,ty-15,132,30)
   c.strokeRect(tx-66,ty-15,132,30)
   c.fillStyle='#ffdf94';c.textAlign='center';c.font='bold 16px Microsoft YaHei'
   c.fillText('峰值 '+pct(peak),tx,ty+6)
  }
 }
 if(pretty&&zoom.value&&p.cell!==null){
  const [x,y]=pos(p.cell)
  const dx=x>416?55:560,dy=501
  const sx=Math.min(722.5,Math.max(29.5,x-44)),sy=Math.min(668.5,Math.max(41.5,y-44))
  inset={dx,dy,sx,sy}
  c.save()
  c.fillStyle='#041729';c.fillRect(dx-5,dy-38,230,263)
  c.drawImage(c.canvas,sx*2,sy*2,176,176,dx,dy,220,220)
  c.lineWidth=1.3;c.strokeStyle='#99e7ff';c.strokeRect(dx,dy,220,220)
  c.strokeStyle='#fff';c.lineWidth=2;c.strokeRect(dx+(x-sx)*2.5-13,dy+(y-sy)*2.5-13,26,26)
  c.textAlign='left';c.fillStyle='#a3e9ff';c.font='16px Microsoft YaHei'
  c.fillText('格点 '+p.cell+'　局部放大 ×2.5',dx+5,dy-12)
  c.restore()
 }
 if(p.cell!==null){
  const [x,y]=pos(p.cell);c.strokeStyle='#fff';c.lineWidth=2;c.strokeRect(x-8,y-8,16,16)
 }
}
function inspect(e:MouseEvent,click=false){
 if(click&&moved){moved=false;return}
 const r=map.value!.getBoundingClientRect()
 let px=(e.clientX-r.left)/r.width*840,py=(e.clientY-r.top)/r.height*790
 const f=p.frame
 const inZoom=inset&&px>=inset.dx&&px<inset.dx+220&&py>=inset.dy&&py<inset.dy+220
 if(inset&&inZoom){
  px=inset.sx+(px-inset.dx)/2.5
  py=inset.sy+(py-inset.dy)/2.5
 }
 const hit=inZoom?null:markers.findLast(m=>Math.abs(px-m.x)<=m.width/2&&Math.abs(py-m.y)<=14)
 activeArea.value=hit??null
 const x=Math.round((px-35)/11),y=Math.round((751-py)/11)
 const strike=strikeHits.findLast(m=>Math.hypot(px-m.x,py-m.y)<=m.size/2+2)
 const flatId=x<0||x>70||y<0||y>64?null:y*71+x
 const id=hit?.area.peak??strike?.id??(view3d.value?pickTile(faces,px,py):flatId)
 if(id===null){hover.value='';return}
 const line=f.lines.find(l=>l.cells.includes(id))
 const pts=f.points.filter(pt=>pt[0]===id)
 const observed=!f.mock&&!f.verification?'落雷不可用':'落雷 '+pts.length+' 次'
 hover.value='格点 '+id+'　概率 '+pct(f.probability[id])+'　'+observed+'　'+(line?.line_id||'')
 if(hit)hover.value='分区 '+hit.area.count+' 次 · '+hit.area.active+' 格 · 最多 '+hit.area.peakCount+' 次'
 if(click)emit('select',id,line?.line_id||'',strike?.point||pts[0]||null)
}
onMounted(()=>p.frame.mock?loadMask():draw())
watch(()=>[view3d.value,yaw.value,pitch.value,zoom3d.value,p.grouped,zoom.value,mapMode.value,p.frame,p.line,p.cell,p.threshold,p.sigma,p.opacity,...p.layers],()=>{hover.value='';draw()})
</script>
<template>
<canvas ref="map" width="1680" height="1580" :aria-label="view3d?'三维雷电网格':'平面雷电网格'" :data-view3d="view3d" :data-map-mode="mapMode?'weather':'grid'" :data-loupe="zoom" :data-yaw="yaw.toFixed(3)" :data-pitch="pitch.toFixed(3)" :data-camera-zoom="zoom3d.toFixed(3)" style="touch-action:none" @pointerdown="startOrbit" @pointermove="orbit" @pointerup="stopOrbit" @pointercancel="stopOrbit" @wheel.prevent="zoomOrbit" @mouseleave="hover='';activeArea=null" @click="inspect($event,true)"/>
<div class="map-switch" :class="{terrain:view3d}"><button :aria-pressed="mapMode" @click="mapMode=true">气象地图</button><button :aria-pressed="!mapMode" @click="mapMode=false">原始格网</button><button :aria-pressed="view3d" @click="view3d=true">3D地形</button><button :aria-pressed="!view3d" @click="view3d=false">平面核验</button><button v-if="view3d" @click="resetView">复位视角</button><button v-if="!view3d" :aria-pressed="zoom" @click="zoom=!zoom" title="选中格点后显示局部放大图">放大镜</button></div>
<div class="hover">{{hover||(view3d?'高度 · 平滑后概率':mapMode?'浅色等值线 · 色标的 25%、50%、75%':'指向网格查看数值，点击定位')}}</div>
<div v-if="activeArea" class="area-tip" :class="{above:activeArea.y>400}">
  <b>分区落雷 {{activeArea.area.count}} 次</b>　覆盖 {{activeArea.area.active}} 格
  <br>列 {{activeArea.area.left}}–{{activeArea.area.right}} · 行 {{activeArea.area.bottom}}–{{activeArea.area.top}}
  <br>点击定位格点 {{activeArea.area.peak}} · {{activeArea.area.peakCount}} 次
</div>
</template>
<style scoped>
.area-tip{position:absolute;bottom:42px;left:50%;transform:translateX(-50%);pointer-events:none;background:#061829f5;border:1px solid #7093ad;border-radius:10px;font-size:17px;color:#dcecf8;padding:12px 20px;line-height:1.6}
.area-tip.above{bottom:auto;top:48px}
.area-tip b{color:#ffdc80}
</style>
