<script setup lang="ts">
import {computed,ref,onBeforeUnmount,watch} from 'vue'
import AskDesk from './components/AskDesk.vue'
import {beijing,type Frame,colors,pct,products,type Product} from './course'
import CourseMap from './components/CourseMap.vue'
import {useFrozen} from './useFrozen'
import {loadRange} from './atlas/data'
const stream=useFrozen()
const {frame,product,head,heads,index,times:frozenTimes,busy:forecastBusy,error:forecastError,playing,speed}=stream
const params=new URLSearchParams(location.search)
const example=ref(false),frozen=ref(params.get('view')==='forecast')
const key=params.get('product')
if(key&&Object.hasOwn(products,key))product.value=key as Product
head.value=Number(params.get('head'))||1
function loadSelectedFrozen(){return stream.select(index.value)}
function chooseFrozen(){source(false,true)}
function updateFrozenRange(){
 const previous=frame.value?.time
 if(!heads.value.includes(head.value))head.value=heads.value[0]
 stream.select(Math.max(0,frozenTimes.value.indexOf(previous||'')))
}
const counts=ref<number[]>([])
const day=computed(()=>frame.value?.time.slice(0,10))
const monthCounts=computed(()=>stream.catalog.value?.frame_counts)
watch(day,async d=>{
 counts.value=[]
 if(!d||!stream.catalog.value||monthCounts.value)return
 try{
  const r=await loadRange(Number(d.slice(-2)),stream.catalog.value.version)
  if(day.value===d)counts.value=r.today.frames.map(f=>f.length)
 }catch{/* No bars without verified observation counts. */}
})
const timelineCounts=computed(()=>frozenTimes.value.map(t=>{
 const slot=Number(t.slice(11,13))*4+Number(t.slice(14,16))/15
 if(monthCounts.value)return monthCounts.value[(Number(t.slice(8,10))-1)*96+slot]
 return t.startsWith(day.value||'')?counts.value[slot]:undefined
}))
const timelinePeak=computed(()=>Math.max(1,...timelineCounts.value.map(v=>v??0)))
const ticks=computed(()=>frozenTimes.value.length>96
 ?Array.from({length:7},(_,i)=>Math.round(i*(frozenTimes.value.length-1)/6))
 :[0,16,32,48,64,80,95].filter(i=>i<frozenTimes.value.length))
const scale=ref(1)
function fit(){scale.value=Math.min(innerWidth/1920,innerHeight/1080)}
fit()
window.addEventListener('resize',fit)
const line=ref(''),cell=ref<number|null>(null),selectedPoint=ref<Frame['points'][number]|null>(null)
watch(frame,f=>{
 if(!f?.lines.some(l=>l.line_id===line.value))line.value=''
 if(!f)cell.value=null
 selectedPoint.value=null
})
const grouped=ref(true)
const layers=ref([true,true,true,true,true])
const threshold=ref(.35),sigma=ref(1.2),opacity=ref(.9)
const ask=ref(location.hash==='#ask')
function showAsk(){ask.value=true;stream.pause();history.replaceState(null,'','#ask')}
const stamp=computed(()=>frame.value?beijing(frame.value.time).slice(0,16):'')
const currentFrame=computed(()=>frame.value?.time??null)
const connected=playing
const replayLabel=computed(()=>forecastBusy.value?'正在读取冻结帧…':(playing.value?'回放中 ':'已暂停 ')+(index.value+1)+' / '+frozenTimes.value.length)
function startReplay(){stream.toggle()}
function closeReplay(){stream.pause()}
void stream.start(params.get('time')||'2026-06-23T18:15:00+08:00')
const mapFrame=computed(()=>frame.value&&frozen.value?{...frame.value,lines:frame.value.lines.map(l=>({...l,cells:[]}))}:frame.value)
const selected=computed(()=>frame.value?.lines.find(l=>l.line_id===line.value)??frame.value?.lines[0])
function gradeName(field:string,value:number,id:number){
 const f=frame.value
 const row=Math.floor(id/71),col=id%71
 const bounds=f?.gradeLowerBounds?.[field]||[]
 const supplied=f?.verification?.grades[field]?.[row]?.[col]
 const grade=Number.isInteger(supplied)?supplied:bounds.filter(v=>value>=v).length+1
 const unit=field==='probability'?'%':field==='conditional_count'?' 次':' kA'
 const fmt=(v:number)=>field==='probability'?pct(v):String(v)+unit
 const range=grade<=1?'< '+fmt(bounds[0]??0):grade>=(bounds.length+1)?'≥ '+fmt(bounds.at(-1)??0):'['+fmt(bounds[grade-2])+', '+fmt(bounds[grade-1])+')'
 return `等级 ${grade}（${range}）`
}
const stats=computed(()=>{
 const f=frame.value!
 const observationUnavailable=!f.verification
 return [['概率峰值',pct(Math.max(...f.probability))],['热点格',f.probability.filter(v=>v>=threshold.value).length],['高风险线路',f.lines.filter(l=>l.risk_level==='红').length],['同窗实况落雷',observationUnavailable?'不可用':f.points.length+' 次'],['同窗活跃格',observationUnavailable?'不可用':new Set(f.points.map(p=>p[0])).size]]
})
const levels=computed(()=>['红','橙','黄','蓝','未知'].map((k,i)=>({label:['红','橙','黄','蓝','未知'][i],color:colors[k],n:frame.value?.lines.filter(l=>l.risk_level===k).length||0})))
function select(id:number|null,l:string,point:Frame['points'][number]|null=null){cell.value=id;if(l)line.value=l;selectedPoint.value=point}
function source(sample:boolean,freeze=false){
 ask.value=false;history.replaceState(null,'',location.pathname+location.search)
 stream.pause()
 frozen.value=freeze;example.value=sample
 if(!frame.value&&!forecastBusy.value)void stream.start()
}
function step(n:number){stream.select((index.value+n+frozenTimes.value.length)%frozenTimes.value.length)}
onBeforeUnmount(()=>window.removeEventListener('resize',fit))
</script>
<template>
<main :style="{transform:'translate(-50%,-50%) scale('+scale+')'}">
<header>
 <div class="brand"><svg viewBox="0 0 52 52"><circle cx="26" cy="26" r="23" fill="none" stroke="currentColor" stroke-width="2" stroke-dasharray="63 9"/><path fill="currentColor" d="M31 5 11 30H24L20 47 42 21H29Z"/></svg>雷电风险态势大屏</div>
 <nav><button :aria-pressed="!ask&&!example&&!frozen" @click="source(false)">动态演示</button><button :aria-pressed="!ask&&example" @click="source(true)">团队样例</button><button :aria-pressed="!ask&&frozen" @click="chooseFrozen">冻结预测</button><button :aria-pressed="ask" @click="showAsk()">智能问答</button></nav>
 <span class="badge">{{frozen?'FROZEN · 冻结真实预测':'CSV · 冻结模型回放'}}</span>
</header>
<section class="workspace assistant" v-show="ask">
 <AskDesk local :visible="ask" :stamp="stamp" :line="selected?.line_id||''" :cell="cell" :current-frame="currentFrame" :forecast="frame?.sourceMeta" />
</section>
<section v-if="frame" v-show="!ask" class="monitor" :aria-busy="forecastBusy">
 <div class="tools top">
  起报 · 北京时间 <strong>{{beijing(frame.time)}}</strong>
  <select v-if="example" aria-label="产品线" disabled><option :value="frame.productKey">{{frame.product}}</option></select>
  <select v-else v-model="product" aria-label="产品线" @change="updateFrozenRange()"><option v-for="(v,k) in products" :key="k" :value="k">{{v}}</option></select>
  <select v-if="frozen" aria-label="预测头" v-model.number="head" @change="updateFrozenRange"><option v-for="h in heads" :key="h" :value="h">预测头 {{h}}</option></select>
  <select v-else-if="!example" v-model.number="head" @change="updateFrozenRange" aria-label="时段"><option v-for="h in heads" :value="h" :key="h">预测头 {{h}}</option></select>
  <select v-if="frozen" aria-label="冻结起报时间" v-model.number="index" @change="stream.select(index)"><option v-for="(t,i) in frozenTimes" :key="t" :value="i">{{beijing(t)}}</option></select>
  <p v-if="frozen">冻结 {{frame.sourceMeta?.model_version}} · 有效窗 {{frame.sourceMeta?.valid_start?beijing(frame.sourceMeta.valid_start):'—'}} 至 {{frame.sourceMeta?.valid_end?beijing(frame.sourceMeta.valid_end):'—'}}</p><p v-else-if="example">预测头 {{head}}</p><p v-else>预测头 {{head}}</p>
  <p class="push">65 × 71　·　2 km 网格　·　每帧 15 分钟</p>
 </div>
 <div class="stats box"><div v-for="[key,val] in stats" :key="key">{{key}} <strong>{{val}}</strong></div></div>
 <div class="workspace">
  <aside class="box list">
   <h2>线路风险等级分布</h2>
   <div v-for="g in levels" :key="g.label" class="bars"><span :style="{color:g.color}">{{g.label}}</span><i><u :style="{width:pct(g.n/Math.max(1,frame.lines.length)),background:g.color}"/></i>{{g.n}} 条</div>
   <h2>重点线路排序</h2>
   <button v-for="l in frame.lines" :key="l.line_id" class="risk" :class="{chosen:l===selected}" @click="select(l.cells[0]??null,l.line_id);layers[2]=true">
    <b>{{l.line_id}}</b><span :style="{color:colors[l.risk_level]}">●</span><i><u :style="{width:pct(l.risk_score),background:colors[l.risk_level]}"/></i>{{pct(l.risk_score)}} <small v-if="frozen">{{l.exposed_towers}}/{{l.tower_count}}</small>
   </button>
   <div v-if="selected" class="hint"><h3>{{selected.line_id}}　{{pct(selected.risk_score)}} {{selected.risk_level}}</h3><p v-if="frozen">风险均值 {{pct(selected.tower_prob_mean??selected.risk_score)}} · 暴露杆塔 {{selected.exposed_towers}} / {{selected.tower_count}}。该帧没有线路几何，地图不绘制线路。</p><p v-else>线路按台账序号示意，红色标记表示概率 ≥ 35% 的杆塔格。</p></div>
  </aside>
  <article class="box map">
   <CourseMap :grouped="grouped" :frame="mapFrame!" :line="selected?.line_id||''" :cell="cell" :threshold="threshold" :sigma="sigma" :opacity="opacity" :layers="layers" @select="select"/>
   <div class="key">0%<i/>100%</div><small v-if="layers[4]">{{grouped?'点击闪电查看区内落雷最多的格点':'金色方格越大，落雷越多'}}</small>
  </article>
  <aside class="box settings">
   <h2>显示参数</h2>
   <div class="toggles"><template v-for="(v,i) in ['预测热力','线路走向','重点线路','风险塔格','同窗实况落雷']" :key="i"><label v-if="!frozen||![1,2,3].includes(i)"><input type="checkbox" v-model="layers[i]" :disabled="example&&i>0&&i<4"/> {{v}}</label></template></div>
 <div class="switch" v-if="layers[4]" aria-label="落雷显示方式">
    <button :aria-pressed="grouped" @click="grouped=true">分区次数</button>
    <button :aria-pressed="!grouped" @click="grouped=false">逐事件查看</button>
   </div>
   <div class="symbol-key" aria-label="地图图例">
    <span v-if="layers[4]"><i :class="grouped?'strike':'tile'"/>同窗实况落雷</span>
    <span v-if="!frozen&&!example&&layers[2]"><i class="line-cell"/>重点线路</span>
    <span v-if="!frozen&&!example&&layers[3]"><i class="exposed"/>风险塔格</span>
   </div>
   <div v-if="layers[4]&&!grouped" class="event-legend" aria-label="正负闪图例"><span><i class="positive"/>正闪</span><span><i class="negative"/>负闪</span><span><i class="zero"/>零电流</span><small>点径随 |电流| 增大</small></div>
   <label class="slider">显示阈值<input type="range" min=".05" max=".95" step=".05" v-model.number="threshold"/>{{pct(threshold)}}</label>
   <label class="slider">热力浓度<input type="range" min="0" max="1" step=".05" v-model.number="opacity"/>{{pct(opacity)}}</label>
   <label class="slider">图像平滑<input type="range" min="0" max="3" step=".1" v-model.number="sigma"/>{{sigma.toFixed(1)}}</label>
   <h2>网格详情</h2>
   <div v-if="cell!==null" class="cell-detail"><b>格点 {{cell}} · 行 {{Math.floor(cell/71)}} · 列 {{cell%71}}</b><template v-if="frozen"><div>预测概率 {{pct(frame.probability[cell])}} · {{gradeName('probability',frame.probability[cell],cell)}}</div><div>条件次数 {{frame.conditionalCount?.[Math.floor(cell/71)]?.[cell%71]?.toFixed(2)??'—'}} 次 · {{gradeName('conditional_count',frame.conditionalCount?.[Math.floor(cell/71)]?.[cell%71]??0,cell)}}</div><div>条件最大绝对电流 {{frame.conditionalPeak?.[Math.floor(cell/71)]?.[cell%71]?.toFixed(2)??'—'}} kA · {{gradeName('conditional_peak_ka',frame.conditionalPeak?.[Math.floor(cell/71)]?.[cell%71]??0,cell)}}</div><div v-if="frame.verification">同窗实况 {{frame.verification.actual_count[Math.floor(cell/71)][cell%71]}} 次 · 峰值 {{frame.verification.actual_count[Math.floor(cell/71)][cell%71]?frame.verification.actual_peak_ka[Math.floor(cell/71)][cell%71].toFixed(1)+' kA':'—'}}</div><div v-else>同窗实况不可用</div><div v-if="frame.verification">事件 <span v-for="(event,i) in (selectedPoint?[selectedPoint]:frame.points.filter(p=>p[0]===cell).slice(0,3))" :key="i">{{event[2]}} {{event[3]===undefined||event[3]===null?'电流缺失':event[3]>0?'正闪 +'+event[3].toFixed(1)+' kA':event[3]<0?'负闪 '+event[3].toFixed(1)+' kA':'零电流'}}</span><span v-if="!frame.points.some(p=>p[0]===cell)">无事件</span></div><div v-else>事件不可用</div><small>等级下界 概率 {{frame.gradeLowerBounds?.probability?.map(pct).join(' / ')}}；次数 {{frame.gradeLowerBounds?.conditional_count?.join(' / ')}} 次；电流 {{frame.gradeLowerBounds?.conditional_peak_ka?.join(' / ')}} kA</small></template><template v-else><div>概率 {{pct(frame.probability[cell])}}</div><div>落雷时间 {{frame.verification?(frame.points.filter(p=>p[0]===cell).map(p=>p[2]).join('、')||'无记录'):'不可用'}}</div></template></div>
   <p v-else>点击地图、闪电或线路查看对应格点。</p>
   <div v-if="frozen" class="hint"><h3>冻结预测 · 同窗实况</h3><p>预测等级边界来自 sidecar：概率 0.20/0.35/0.50；次数 2/5/10 次；电流 10/30/60 kA。绘图阈值不改变等级。</p><p v-if="frame.verification">实况来源 {{frame.verification.source_kind}} · {{frame.verification.actual_count.flat().reduce((a,b)=>a+b,0)}} 次 · 峰值 {{frame.points.length?Math.max(...frame.verification.actual_peak_ka.flat()).toFixed(1)+' kA':'—'}}</p><p v-else>实况与校验指标不可用。{{frame.verificationError}}</p><div v-if="frame.verification" class="metrics"><span>TP <b>{{frame.verification.metrics.tp}}</b></span><span>FP <b>{{frame.verification.metrics.fp}}</b></span><span>FN <b>{{frame.verification.metrics.fn}}</b></span><span>POD <b>{{frame.verification.metrics.POD===null?'—':pct(frame.verification.metrics.POD)}}</b></span><span>FAR <b>{{frame.verification.metrics.FAR===null?'—':pct(frame.verification.metrics.FAR)}}</b></span><span>CSI <b>{{frame.verification.metrics.CSI===null?'—':pct(frame.verification.metrics.CSI)}}</b></span></div><p>颜色、阈值、平滑和透明度仅作用于绘图。</p></div>
   <div v-else class="hint"><h3>预测校验 · 回放模式</h3><p>{{frame.verification?'同窗实况来自原始记录，显示参数只影响绘图。':'实况与校验指标不可用。'}}</p></div>
  </aside>
 </div>
 <footer class="box top">
  <template v-if="!example&&!frozen">
   <button @click="playing=false;step(-1)">◀ 上一帧</button><button class="primary" @click="stream.toggle()">{{playing?'暂停':'▶ 播放'}}</button><button @click="playing=false;step(1)">下一帧 ▶</button>
   <div class="timeline"><div><i v-for="(n,i) in timelineCounts" :class="{past:i<=index}" :style="{height:n===undefined?'0':n/timelinePeak*100+'%'}" :key="i"/></div>
    <input aria-label="起报帧" type="range" min="0"  :max="frozenTimes.length-1" v-model.number="index" @input="stream.pause()" @change="stream.select(index)"/>
    <div><small v-for="i in ticks" :key="i">{{frozenTimes.length>96?frozenTimes[i].slice(5,10):frozenTimes[i].slice(11,16)}}</small></div>
   </div>
   <b>{{index+1}} / {{frozenTimes.length}}</b><select aria-label="播放速度" v-model="speed"><option v-for="v in [.5,1,2,4]" :key="v" :value="v">{{v}} 倍速</option></select>
  </template>
  <template v-else-if="example">
    <button v-if="!connected" class="primary" @click="startReplay">▶ 开始回放</button>
    <button v-else class="primary" @click="closeReplay()">停止回放</button>
    <b role="status">{{replayLabel}}</b>
    <span>冻结模型　·　{{frame.sourceMeta.model_version}}　·　产品线随当前帧显示</span>
    <button class="minor push" @click="showAsk()">前往问答 →</button>
  </template>
  <template v-else><b role="status">{{forecastBusy?'正在读取冻结帧，暂时显示上一帧…':forecastError||'冻结预测已加载'}}</b><span>冻结模型 · {{frame?.sourceMeta?.model_version}} · 同窗校验按 sidecar digest 对账</span><button class="minor push" :disabled="forecastBusy" @click="loadSelectedFrozen">重新读取</button></template>
 </footer>
</section>
<div v-else v-show="!ask" role="alert" class="sample-error">
 <h2>{{frozen?'冻结预测':example?'团队样例':'动态演示'}}暂时无法显示</h2><p>{{forecastError||'正在读取冻结帧…'}}</p>
 <button class="primary" @click="source(!example)">{{example?'返回动态演示':'查看团队样例'}}</button>
</div>
<div v-if="!ask" class="foot">某地区电网 10 kV 线路脱敏样本（2026）　·　仅供教学联调，不能定位单塔</div>
</main>
</template>
