<script setup lang="ts">
import {ref,reactive,onMounted,onBeforeUnmount,watch,computed} from 'vue'
import {draw,initial,pick,clamp,colors,type View,type Hit} from './surface'
import {signed,pct} from './data'
import I from './Icon.vue'
const scene=defineModel<string>('scene',{required:true})
const grouped=ref(true)
const props=defineProps<{settings:{layers:boolean[],sigma:number,opacity:number,threshold:number};view:View;expanded:boolean;title:string;window:string}>()
const emit=defineEmits<{select:[h:Hit];expand:[];clear:[]}>()
const canvas=ref<HTMLCanvasElement>(),cam=reactive({...initial(),flat:scene.value==='2D'})
const hover=ref<Hit>(),panel=ref(false)
let hits:Hit[]=[],raf=0
function render(){
 cancelAnimationFrame(raf)
 raf=requestAnimationFrame(()=>{
  const c=canvas.value?.getContext('2d')
  if(!c)return
  hits=draw(c,props.view,cam,grouped.value)
 })
}
watch(()=>props.view,()=>{hover.value=undefined;render()})
watch([cam,grouped,scene],()=>{hover.value=undefined;render()})
onMounted(render)
onBeforeUnmount(()=>cancelAnimationFrame(raf))
function coords(e:MouseEvent){
 const rect=canvas.value!.getBoundingClientRect()
 return [(e.clientX-rect.left)*1080/rect.width,(e.clientY-rect.top)*712/rect.height]
}
let start:number[]|undefined,moved=false,backup=initial()
function down(e:PointerEvent){
 canvas.value!.setPointerCapture(e.pointerId)
 start=coords(e);backup={...cam};moved=false;panel.value=false
}
function move(e:PointerEvent){
 const [x,y]=coords(e)
 if(!start){hover.value=pick(hits,x,y);return}
 const dx=x-start[0],dy=y-start[1]
 if(Math.abs(dx)+Math.abs(dy)>4)moved=true
 if(!moved)return
 if(cam.flat||e.shiftKey){cam.dx=clamp(backup.dx+dx,-530*cam.zoom,530*cam.zoom);cam.dy=clamp(backup.dy+dy,-300*cam.zoom,300*cam.zoom)}
 else{cam.yaw=backup.yaw+dx*.006;cam.pitch=clamp(backup.pitch+dy*.004,.27,1.4)}
}
function up(e:PointerEvent){
 if(start&&!moved){
  const [x,y]=coords(e),hit=pick(hits,x,y)
  if(hit)emit('select',hit)
 }
 start=undefined
}
function zoom(scale:number){
 cam.zoom=clamp(cam.zoom*scale,.65,3.5)
}
function reset(){
 Object.assign(cam,initial(),{flat:scene.value==='2D'})
}
function change(t:string){
 if(t===scene.value)return
 emit('clear');scene.value=t;panel.value=false;hits=[]
 cam.flat=t==='2D'
}
const unit=computed(()=>['次','概率','次','kA'][props.view.metric])
const layerNames=computed(()=>[props.view.prob?'预测热力':'落雷密度','线路走向','重点线路','暴露杆塔','观测落雷'])
const ranges=computed(()=>[Math.max(...props.view.raw).toFixed(0)+' '+unit.value,'100%',Math.max(...props.view.raw).toFixed(1)+' 次',Math.max(...props.view.raw).toFixed(1)+' kA'])
</script>
<template>
<div class="relief tile" :class="{enlarged:expanded}">
 <canvas width="1620" height="1068" ref="canvas" aria-label="落雷空间分布图" @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="start=undefined" @pointerleave="hover=undefined" @wheel.prevent="zoom($event.deltaY>0?.84:1.19)" @dblclick="reset()"/>
 <div class="mapTitle"><b>{{title}}</b><small>{{window}}　/　2 km 网格</small></div>
 <div class="mapTools">
  <div class="seg"><button v-for="t in ['2D','3D']" :class="{on:scene===t}" @click="change(t)">{{t}}</button></div>
  <button class="control" @click="panel=!panel" :class="{on:panel}"><I name="layers"/>图层<I name="down"/></button>
  <button class="control" @click="emit('expand')" :title="expanded?'退出放大':'放大地图'"><I :name="expanded?'shrink':'expand'"/></button>
 </div>
 <div class="north" :style="{transform:'rotate('+(cam.flat?0:Math.atan2(-Math.sin(cam.yaw),Math.cos(cam.yaw)*Math.sin(cam.pitch)))+'rad)'}"><b>N</b><svg viewBox="0 0 32 32"><path fill="#e0eeff" d="M16 1 4 30l12-7z"/><path fill="#5f82a0" d="M16 1 28 30l-12-7z"/></svg></div>
 <div class="zoomTools"><button @click="zoom(1.18)" title="放大"><I name="plus"/></button><button @click="zoom(.85)" title="缩小"><I name="minus"/></button><button @click="reset()" title="复位视角"><I name="reset"/></button></div>
 <div class="mapLegend">
  <div class="keyPair" v-if="view.layers[4]"><span class="plusDot">正闪</span><span class="minusDot">负闪</span><span v-if="grouped">⚡ 次数 · 颜色取最强闪</span></div>
  <div v-if="view.layers[0]" class="heatKey"><span>低</span><i :style="{background:'linear-gradient(90deg,'+colors.map((c,i)=>view.metric===1?c+' '+(i/8)**2*100+'%':c).join(',')+')'}"/><span>{{view.metric===1?'100%':'高'}}</span></div>
 </div>
 <div class="guide">{{cam.flat?'拖动平移':'拖动旋转 · Shift 平移'}}　滚轮缩放　{{Math.round(cam.zoom*100)}}%</div>
 <div v-if="hover&&!panel" class="mapTip" :style="{left:clamp(hover.x/10.8+1,1,75)+'%',top:clamp(hover.y/7.12-11,9,82)+'%'}">
  <template v-if="hover.group"><b>合计 {{hover.group.count}} 次</b>　正 {{hover.group.positive}} · 负 {{hover.group.negative}}<br/>最强闪　</template>
  <template v-else><b>{{hover.line||'格点 '+hover.id}}</b>　{{Math.floor(hover.id/71)}} 行 {{hover.id%71}} 列<br/></template>
  <span v-if="hover.event">{{hover.event[2].slice(0,8)}}　{{signed(hover.event[1])}} kA</span>
  <span v-else>{{view.metric===1?pct(view.raw[hover.id]):view.raw[hover.id].toFixed(view.metric===0?0:1)+' '+unit}}</span>
 </div>
 <div v-if="panel" class="layerMenu">
  <div class="row"><b>地图图层</b><button @click="panel=false" title="关闭"><I name="close"/></button></div>
  <label><input type="checkbox" v-model="grouped"/>聚合落雷点</label>
  <label v-for="(name,i) in layerNames" v-show="(i!==3||view.prob)" :key="name"><input type="checkbox" v-model="settings.layers[i]"/>{{name}}</label>
  <div v-for="r in [{key:'threshold',title:'显示阈值'},{key:'opacity',title:'热力透明度'},{key:'sigma',title:'平滑 σ'}]" class="adjust">
   <div class="row">{{r.title}}<b>{{r.key==='sigma'?view.sigma.toFixed(1):pct(view[r.key])}}</b></div>
   <input type="range" :aria-label="r.title" v-model.number="settings[r.key]" min="0" :max="r.key==='sigma'?3:1" :step="r.key==='sigma'?.1:.01"/>
  </div>
  <small>热力按{{view.metric===1?'原始概率':'帧内相对强度'}}着色，原值峰值 {{ranges[view.metric]}}。调节仅改变显示。</small>
 </div>
</div>
</template>
