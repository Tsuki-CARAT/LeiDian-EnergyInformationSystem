<script setup lang="ts">
import {onMounted,watch,ref} from 'vue'
import {colors,pct,type Frame,type Point} from '../course'
const p=defineProps<{frame:Frame;line:string;cell:number|null;threshold:number;sigma:number;opacity:number;layers:boolean[]}>()
const emit=defineEmits<{select:[cell:number,line:string,point:Point|null]}>()
const map=ref<HTMLCanvasElement>()
const hover=ref('')
const mapMode=ref(true)
const zoom=ref(true)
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
 const paths=[...f.lines].sort((a,b)=>Number(a.line_id===p.line)-Number(b.line_id===p.line))
 for(const line of paths){
  const focus=line.line_id===p.line
  const visible=p.layers[1]||(p.layers[2]&&focus)
  if(visible){
   c.strokeStyle=focus&&p.layers[2]?'white':colors[line.risk_level]
   c.lineWidth=focus&&p.layers[2]?5:2.5
   c.lineJoin='round';c.beginPath()
   for(const id of line.cells){const [x,y]=pos(id);c.lineTo(x,y)}
   c.stroke()
   for(const id of line.cells){
    const [x,y]=pos(id)
    c.strokeRect(x-3,y-3,6,6)
   }
  }
  if(p.layers[3])for(const id of line.cells){
   if(f.probability[id]<.35)continue
   const [x,y]=pos(id)
   c.strokeStyle='#ff6479';c.lineWidth=1.7;c.beginPath();c.arc(x,y,6.4,0,Math.PI*2);c.stroke()
  }
 }
 if(p.layers[4])for(const [id] of f.points){
  const [x,y]=pos(id)
  c.strokeStyle='#fff';c.fillStyle='#f1903b';c.lineWidth=1.4
  c.beginPath();c.arc(x,y,4.5,0,Math.PI*2);c.fill();c.stroke()
 }
 if(pretty&&p.layers[2]){
  const line=f.lines.find(l=>l.line_id===p.line)
  if(line?.cells.length){
   const [x,y]=pos(line.cells[0]),tx=x>530?x-265:x+74,ty=y<175?y+106:y-106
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
   const tx=x<415?x+95:x-95,ty=y<600?y+80:y-80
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
 const x=Math.round(((e.clientX-r.left)/r.width*840-35)/11)
 const y=Math.round((751-(e.clientY-r.top)/r.height*790)/11)
 if(x<0||x>70||y<0||y>64){hover.value='';return}
 const id=y*71+x,f=p.frame
 const line=f.lines.find(l=>l.cells.includes(id))
 const pts=f.points.filter(pt=>pt[0]===id)
 hover.value='格点 '+id+'　'+('概率 '+pct(f.probability[id])+'　落雷 '+pts.length+' 次')+'　'+(line?.line_id||'')
 if(click)emit('select',id,line?.line_id||'',pts[0]||null)
}
onMounted(()=>{draw();loadMask()})
watch(()=>[zoom.value,mapMode.value,p.frame,p.line,p.cell,p.threshold,p.sigma,p.opacity,...p.layers],()=>{hover.value='';draw()})
</script>
<template>
<canvas ref="map" width="1680" height="1580" aria-label="脱敏雷电网格" @mousemove="inspect($event)" @mouseleave="hover=''" @click="inspect($event,true)"/>
<div class="map-switch"><button :aria-pressed="mapMode" @click="mapMode=true">气象地图</button><button :aria-pressed="!mapMode" @click="mapMode=false">原始格网</button><button v-if="mapMode" :aria-pressed="zoom" @click="zoom=!zoom" title="选中格点后显示局部放大图">放大镜</button></div>
<div class="hover">{{hover||(mapMode?'浅色等值线 · 色标的 25%、50%、75%':'指向网格查看数值，点击定位')}}</div>
</template>
