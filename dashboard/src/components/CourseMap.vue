<script setup lang="ts">
import {countStrikes,drawStrikes,stormAreas,type Marker} from '../strikes'
import {onMounted,watch,ref} from 'vue'
import {colors,pct,type Frame,type Point} from '../course'
const p=defineProps<{frame:Frame;grouped:boolean;line:string;cell:number|null;threshold:number;sigma:number;opacity:number;layers:boolean[];forecast?:boolean}>()
const emit=defineEmits<{select:[cell:number,line:string,point:Point|null]}>()
const map=ref<HTMLCanvasElement>()
const hover=ref('')
let markers:Marker[]=[]
const activeArea=ref<Marker|null>(null)
let inset:{dx:number;dy:number;sx:number;sy:number}|undefined
const mapMode=ref(true)
const zoom=ref(true)
const view3d=ref(true)
const yaw=ref(-0.42)
const pitch=ref(.72)
const zoom3d=ref(1)
let dragging=false,lastPointer=[0,0]
function resetView(){yaw.value=-.42;pitch.value=.72;zoom3d.value=1;draw()}
function clamp(v:number,a:number,b:number){return Math.max(a,Math.min(b,v))}
function startOrbit(e:PointerEvent){
 if(!view3d.value)return
 dragging=true;lastPointer=[e.clientX,e.clientY]
 map.value?.setPointerCapture(e.pointerId)
}
function orbit(e:PointerEvent){
 if(!view3d.value)return
 if(dragging){
  yaw.value+= (e.clientX-lastPointer[0])*.012
  pitch.value=clamp(pitch.value+(e.clientY-lastPointer[1])*.008,.35,1.18)
  lastPointer=[e.clientX,e.clientY];draw()
 }else inspect(e)
}
function stopOrbit(){dragging=false}
function zoomOrbit(e:WheelEvent){
 if(!view3d.value)return
 e.preventDefault();zoom3d.value=clamp(zoom3d.value*(e.deltaY<0?1.08:.93),.65,1.8);draw()
}
function valueHeight(id:number, f:Frame){
 const source=p.forecast?[f.probability,f.expected,f.current][p.metric]:f.probability
 const value=Number(source[id])||0
 const max=p.forecast?[1,3,30][p.metric]:Math.max(1,...source)
 return 1+Math.min(15,value/max*15)
}
function project3d(x:number,z:number,h:number){
 const cy=Math.cos(yaw.value),sy=Math.sin(yaw.value)
 const rx=x*cy-z*sy,rz=x*sy+z*cy
 const cp=Math.cos(pitch.value),sp=Math.sin(pitch.value)
 const depth=rz*cp+h*sp
 const scale=7.1*zoom3d.value
 return {x:420+rx*scale,y:548-(h*cp-rz*sp)*scale*.82,depth}
}
function heatColor(v:number,max:number){
 const t=clamp(v/Math.max(max,.001),0,1)
 const hue=205-190*t
 return 'hsl('+hue+' 85% '+(36+24*t)+'%)'
}
function drawBolt(c:CanvasRenderingContext2D,x:number,y:number,size:number){
 c.save();c.translate(x,y);c.fillStyle='#ffd463';c.shadowColor='#ffbc38';c.shadowBlur=12
 c.beginPath();c.moveTo(size*.25,-size);c.lineTo(-size*.58,size*.05);c.lineTo(-size*.05,size*.05);c.lineTo(-size*.28,size);c.lineTo(size*.68,-size*.2);c.lineTo(size*.12,-size*.2);c.closePath();c.fill();c.restore()
}
function draw3d(c:CanvasRenderingContext2D){
 const f=p.frame
 c.fillStyle='#061526';c.fillRect(0,0,840,790)
 c.save();c.beginPath();c.rect(25,22,790,735);c.clip()
 const source=p.forecast?[f.probability,f.expected,f.current][p.metric]:f.probability
 const max=p.forecast?[1,3,30][p.metric]:Math.max(1,...source)
 const cells:{id:number;depth:number;poly:{x:number;y:number}[];v:number}[]=[]
 for(let row=0;row<65;row+=1)for(let col=0;col<71;col+=1){
  const id=row*71+col,v=Number(source[id])||0,h=valueHeight(id,f)
  const poly=[project3d(col-35,row-32,0),project3d(col-34,row-32,0),project3d(col-34,row-31,0),project3d(col-35,row-31,0)]
  cells.push({id,depth:poly.reduce((s,q)=>s+q.x+q.y,0),poly,v})
 }
 cells.sort((a,b)=>a.depth-b.depth)
 for(const cell of cells){
  c.beginPath();cell.poly.forEach((q,i)=>i?c.lineTo(q.x,q.y):c.moveTo(q.x,q.y));c.closePath()
  const h=valueHeight(cell.id,f)
  c.fillStyle=heatColor(cell.v,max);c.globalAlpha=p.opacity*(.32+Math.min(1,cell.v/Math.max(.01,p.threshold))*.58)
  c.fill();c.globalAlpha=1;c.strokeStyle='#8dd9ff18';c.lineWidth=.45;c.stroke()
  if(h>4){const top=cell.poly.map(q=>({x:q.x,y:q.y-h*3.2}));c.beginPath();top.forEach((q,i)=>i?c.lineTo(q.x,q.y):c.moveTo(q.x,q.y));c.closePath();c.fillStyle=heatColor(cell.v,max);c.globalAlpha=.25;c.fill();c.globalAlpha=1}
 }
 const drawPath=(ids:number[],color:string,width:number,raise=2)=>{
  if(!ids.length)return
  c.beginPath()
  ids.forEach((id,i)=>{const q=project3d(id%71-35,Math.floor(id/71)-32,valueHeight(id,f)+raise);i?c.lineTo(q.x,q.y):c.moveTo(q.x,q.y)})
  c.strokeStyle='#020c18aa';c.lineWidth=width+3;c.stroke();c.strokeStyle=color;c.lineWidth=width;c.stroke()
 }
 for(const line of [...f.lines].sort((a,b)=>Number(a.line_id===p.line)-Number(b.line_id===p.line))){
  const focus=line.line_id===p.line
  if(p.layers[1]||(p.layers[2]&&focus))drawPath(line.cells,focus?'#f7ffff':colors[line.risk_level],focus?4:2.1,3)
 }
 if(p.layers[3]&&p.forecast)for(const line of f.lines)for(const id of line.cells)if(f.probability[id]>=.35){
  const q=project3d(id%71-35,Math.floor(id/71)-32,valueHeight(id,f)+4)
  c.strokeStyle='#ff5365';c.lineWidth=2;c.setLineDash([4,4]);c.beginPath();c.arc(q.x,q.y,5,0,Math.PI*2);c.stroke();c.setLineDash([])
 }
 if(p.layers[4]){
  const counts=p.forecast?f.observed:countStrikes(f.points)
  markers=[]
  if(p.grouped){
   for(const area of stormAreas(counts)){
    const q=project3d((area.left+area.right)/2-35,(area.bottom+area.top)/2-32,18)
    const width=area.count===1?24:36+String(area.count).length*11
    markers.push({x:q.x,y:q.y,width,area})
    drawBolt(c,q.x,q.y,10+Math.min(9,Math.log2(area.count+1)*2))
    if(area.count>1){c.fillStyle='#fff6d7';c.font='bold 15px Segoe UI';c.textAlign='center';c.fillText(String(area.count),q.x+15,q.y+3)}
   }
  }else{
   counts.forEach((n,id)=>{if(!n)return;const q=project3d(id%71-35,Math.floor(id/71)-32,18);c.fillStyle='#ffdc77';c.fillRect(q.x-2,q.y-2,4,4)})
  }
 }
 const bounds=[project3d(-35,-32,0),project3d(35,-32,0),project3d(35,32,0),project3d(-35,32,0)]
 c.strokeStyle='#7bdfff88';c.lineWidth=1.5;c.beginPath();bounds.forEach((q,i)=>i?c.lineTo(q.x,q.y):c.moveTo(q.x,q.y));c.closePath();c.stroke()
 c.restore()
 c.fillStyle='#b9e6fa';c.font='16px Microsoft YaHei';c.textAlign='left';c.fillText('自建 3D 脱敏网格 · 拖动旋转 · 滚轮缩放',28,25)
 c.fillText('高度表示 '+(p.forecast?['概率','预计次数','预计强度'][p.metric]:'雷电概率')+'，颜色表示热力值',28,757)
 c.textAlign='right';c.fillText('北 ↑',810,25);c.fillText('视角 '+Math.round(yaw.value*57.3)+'°　俯仰 '+Math.round(pitch.value*57.3)+'°',810,757)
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
 markers=[];inset=undefined;activeArea.value=null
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
  markers=drawStrikes(c,counts,p.grouped)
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
 const r=map.value!.getBoundingClientRect()
 let px=(e.clientX-r.left)/r.width*840,py=(e.clientY-r.top)/r.height*790
 const f=p.frame
 const inZoom=inset&&px>=inset.dx&&px<inset.dx+220&&py>=inset.dy&&py<inset.dy+220
 if(inset&&inZoom){
  px=inset.sx+(px-inset.dx)/2.5
  py=inset.sy+(py-inset.dy)/2.5
 }
 const hit=inZoom?null:markers.find(m=>Math.abs(px-m.x)<=m.width/2&&Math.abs(py-m.y)<=14)
 activeArea.value=hit??null
 const x=Math.round((px-35)/11),y=Math.round((751-py)/11)
 if(!hit&&(x<0||x>70||y<0||y>64)){hover.value='';return}
 const id=hit?.area.peak??(y*71+x)
 const line=f.lines.find(l=>l.cells.includes(id))
 const pts=f.points.filter(pt=>pt[0]===id)
 hover.value='格点 '+id+'　'+('概率 '+pct(f.probability[id])+'　落雷 '+pts.length+' 次')+'　'+(line?.line_id||'')
 if(hit)hover.value='分区 '+hit.area.count+' 次 · '+hit.area.active+' 格 · 最多 '+hit.area.peakCount+' 次'
 if(click)emit('select',id,line?.line_id||'',pts[0]||null)
}
onMounted(()=>{draw();loadMask()})
watch(()=>[view3d.value,yaw.value,pitch.value,zoom3d.value,p.grouped,zoom.value,mapMode.value,p.frame,p.line,p.cell,p.threshold,p.sigma,p.opacity,...p.layers],()=>{hover.value='';draw()})
</script>
<template>
<canvas ref="map" width="1680" height="1580" aria-label="自建三维雷电网格" @pointerdown="startOrbit" @pointermove="orbit" @pointerup="stopOrbit" @pointercancel="stopOrbit" @wheel.prevent="zoomOrbit" @mouseleave="hover='';activeArea=null" @click="inspect($event,true)"/>
<div class="map-switch"><button :aria-pressed="mapMode" @click="mapMode=true">气象地图</button><button :aria-pressed="!mapMode" @click="mapMode=false">原始格网</button><button :aria-pressed="view3d" @click="view3d=true">3D地形</button><button :aria-pressed="!view3d" @click="view3d=false">平面核验</button><button v-if="view3d" @click="resetView">复位视角</button><button v-if="!view3d" :aria-pressed="zoom" @click="zoom=!zoom" title="选中格点后显示局部放大图">放大镜</button></div>
<div class="hover">{{hover||(mapMode?'浅色等值线 · 色标的 25%、50%、75%':'指向网格查看数值，点击定位')}}</div>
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
