<script setup lang="ts">
import {computed,ref,onBeforeUnmount,onMounted,watch} from 'vue'
import AskDesk from './components/AskDesk.vue'
import ForecastTransport from './components/ForecastTransport.vue'
import {beijing,type Point,type Frame,colors,pct,products,type Product} from './course'
import CourseMap from './components/CourseMap.vue'
import {useFrozen} from './useFrozen'

const source=useFrozen()
const {frame,product,head,heads,index,times,busy:forecastBusy,options,error}=source
const line=ref(''),cell=ref<number|null>(null),selectedPoint=ref<Point|null>(null)
const grouped=ref(true),layers=ref([true,true,true,true,true])
const threshold=ref(.1),sigma=ref(.8),opacity=ref(.9)
const ask=ref(location.hash==='#classic-ask'),scale=ref(1)
const selected=computed(()=>frame.value?.lines.find(l=>l.line_id===line.value)??frame.value?.lines[0])
const stamp=computed(()=>frame.value?beijing(frame.value.time).slice(0,16):'')
function fit(){scale.value=Math.min(innerWidth/1920,innerHeight/1080)}
function showAsk(show:boolean){
 ask.value=show;source.pause()
 history.replaceState(null,'',location.pathname+location.search+(show?'#classic-ask':'#classic'))
}
function openAtlas(live:boolean){
 const target=new URL(location.href)
 target.hash='atlas'
 target.search=live?'?live=1':''
 history.replaceState(null,'',target)
 location.reload()
}
watch(frame,f=>{
 if(!f){line.value='';cell.value=null}
 if(!f?.lines.some(l=>l.line_id===line.value))line.value=''
 selectedPoint.value=null
})
onMounted(()=>{fit();window.addEventListener('resize',fit);void source.start('2026-06-23T18:15:00+08:00')})
onBeforeUnmount(()=>window.removeEventListener('resize',fit))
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
 return [['概率峰值',pct(Math.max(...f.probability))],['热点格',f.probability.filter(v=>v>=threshold.value).length],['红色风险线路',f.lines.filter(l=>l.risk_level==='红').length],['同窗实况落雷',observationUnavailable?'不可用':f.points.length+' 次'],['同窗活跃格',observationUnavailable?'不可用':new Set(f.points.map(p=>p[0])).size]]
})
const levels=computed(()=>['红','橙','黄','蓝','未知'].map((k,i)=>({label:['红','橙','黄','蓝','未知'][i],color:colors[k],n:frame.value?.lines.filter(l=>l.risk_level===k).length||0})))
function select(id:number|null,l:string,point:Frame['points'][number]|null=null){cell.value=id;if(l)line.value=l;selectedPoint.value=point}
</script>
<template>
<main :style="{transform:'translate(-50%,-50%) scale('+scale+')'}">
<header>
 <div class="brand"><svg viewBox="0 0 52 52"><circle cx="26" cy="26" r="23" fill="none" stroke="currentColor" stroke-width="2" stroke-dasharray="63 9"/><path fill="currentColor" d="M31 5 11 30H24L20 47 42 21H29Z"/></svg>雷电风险态势大屏</div>
 <nav>
  <button :aria-pressed="!ask" @click="showAsk(false)">冻结预测</button>
  <button @click="openAtlas(false)">历史回放</button>
  <button @click="openAtlas(true)">观测流回放</button>
  <button :aria-pressed="ask" @click="showAsk(true)">智能问答</button>
 </nav>
 <span class="badge">{{ask?'本地研判':frame?'冻结模型 · 历史验证':forecastBusy?'正在核验':'预测不可用'}}</span>
</header>
<section class="workspace assistant" v-show="ask">
 <AskDesk local :visible="ask" :stamp="stamp" :line="selected?.line_id||''" :cell="cell" :current-frame="null" :forecast="frame?.sourceMeta"/>
</section>
<section v-if="frame" v-show="!ask" class="monitor" :aria-busy="forecastBusy">
 <div class="tools top">
  起报 · 北京时间 <strong>{{beijing(frame.time)}}</strong>
  <select :value="product" aria-label="产品线" @change="source.change(($event.target as HTMLSelectElement).value as Product)"><option v-for="k in options" :value="k">{{products[k]}}</option></select>
  <select aria-label="预测头" :value="head" @change="source.change(product,Number(($event.target as HTMLSelectElement).value))"><option v-for="h in heads" :value="h">预测头 {{h}}</option></select>
  <select aria-label="冻结起报时间" :value="index" @change="source.select(Number(($event.target as HTMLSelectElement).value))"><option v-for="(t,i) in times" :value="i">{{beijing(t)}}</option></select>
  <p>有效窗 {{beijing(frame.sourceMeta.valid_start).slice(5,16)}} 至 {{beijing(frame.sourceMeta.valid_end).slice(5,16)}} · 判定阈值 {{pct(frame.sourceMeta.threshold)}}</p>
  <p class="push">65 × 71　·　2 km 网格　·　每帧 15 分钟</p>
 </div>
 <div class="stats box"><div v-for="[key,val] in stats" :key="key">{{key}} <strong>{{val}}</strong></div></div>
 <div class="workspace">
  <aside class="box list">
   <h2>线路风险等级分布</h2>
   <div v-for="g in levels" :key="g.label" class="bars"><span :style="{color:g.color}">{{g.label}}</span><i><u :style="{width:pct(g.n/Math.max(1,frame.lines.length)),background:g.color}"/></i>{{g.n}} 条</div>
   <h2>重点线路排序</h2>
   <button v-for="l in frame.lines" :key="l.line_id" class="risk" :class="{chosen:l===selected}" @click="select(l.cells[0]??null,l.line_id);layers[2]=true">
    <b>{{l.line_id}}</b><span :style="{color:colors[l.risk_level]}">●</span><i><u :style="{width:pct(l.risk_score),background:colors[l.risk_level]}"/></i>{{pct(l.risk_score)}} <small>{{l.exposed_towers}}/{{l.tower_count}}</small>
   </button>
   <div v-if="selected" class="hint"><h3>{{selected.line_id}}　{{pct(selected.risk_score)}} {{selected.risk_level}}</h3><p>杆塔平均概率 {{pct(selected.tower_prob_mean??selected.risk_score)}} · 暴露杆塔 {{selected.exposed_towers}} / {{selected.tower_count}}。红色标记表示概率 ≥ 35% 的杆塔格点。</p></div>
  </aside>
  <article class="box map">
   <CourseMap :grouped="grouped" :frame="frame" :line="selected?.line_id||''" :cell="cell" :threshold="threshold" :sigma="sigma" :opacity="opacity" :layers="layers" @select="select"/>
   <div class="key">0%<i/>100%</div><small v-if="layers[4]">{{grouped?'点击闪电查看区内落雷最多的格点':'点径随电流绝对值增大'}}</small>
  </article>
  <aside class="box settings">
   <h2>显示参数</h2>
   <div class="toggles"><label v-for="(v,i) in ['预测热力','线路走向','重点线路','暴露塔格','同窗实况落雷']" :key="i"><input type="checkbox" v-model="layers[i]"/> {{v}}</label></div>
 <div class="switch" v-if="layers[4]" aria-label="落雷显示方式">
    <button :aria-pressed="grouped" @click="grouped=true">分区次数</button>
    <button :aria-pressed="!grouped" @click="grouped=false">逐事件查看</button>
   </div>
   <div class="symbol-key" aria-label="地图图例">
    <span v-if="layers[4]"><i :class="grouped?'strike':'tile'"/>同窗实况落雷</span>
    <span v-if="layers[2]"><i class="line-cell"/>重点线路</span>
    <span v-if="layers[3]"><i class="exposed"/>暴露塔格</span>
   </div>
   <div v-if="layers[4]&&!grouped" class="event-legend" aria-label="正负闪图例"><span><i class="positive"/>正闪</span><span><i class="negative"/>负闪</span><span><i class="zero"/>零电流</span><small>点径随 |电流| 增大</small></div>
   <label class="slider">显示阈值<input type="range" min=".05" max=".95" step=".05" v-model.number="threshold"/>{{pct(threshold)}}</label>
   <label class="slider">热力浓度<input type="range" min="0" max="1" step=".05" v-model.number="opacity"/>{{pct(opacity)}}</label>
   <label class="slider">图像平滑<input type="range" min="0" max="3" step=".1" v-model.number="sigma"/>{{sigma.toFixed(1)}}</label>
   <h2>网格详情</h2>
   <div v-if="cell!==null" class="cell-detail"><b>格点 {{cell}} · 行 {{Math.floor(cell/71)}} · 列 {{cell%71}}</b><div>预测概率 {{pct(frame.probability[cell])}} · {{gradeName('probability',frame.probability[cell],cell)}}</div><div>条件次数 {{frame.conditionalCount?.[Math.floor(cell/71)]?.[cell%71]?.toFixed(2)??'—'}} 次 · {{gradeName('conditional_count',frame.conditionalCount?.[Math.floor(cell/71)]?.[cell%71]??0,cell)}}</div><div>条件最大绝对电流 {{frame.conditionalPeak?.[Math.floor(cell/71)]?.[cell%71]?.toFixed(2)??'—'}} kA · {{gradeName('conditional_peak_ka',frame.conditionalPeak?.[Math.floor(cell/71)]?.[cell%71]??0,cell)}}</div><div v-if="frame.verification">同窗实况 {{frame.verification.actual_count[Math.floor(cell/71)][cell%71]}} 次 · 峰值 {{frame.verification.actual_peak_ka[Math.floor(cell/71)][cell%71].toFixed(1)}} kA</div><div v-else>同窗实况不可用</div><div v-if="frame.verification">事件 <span v-for="(event,i) in (selectedPoint?[selectedPoint]:frame.points.filter(p=>p[0]===cell).slice(0,3))" :key="i">{{event[2]}} {{event[3]===undefined||event[3]===null?'电流缺失':event[3]>0?'正闪 +'+event[3].toFixed(1)+' kA':event[3]<0?'负闪 '+event[3].toFixed(1)+' kA':'零电流'}}</span><span v-if="!frame.points.some(p=>p[0]===cell)">无事件</span></div><div v-else>事件不可用</div><small>等级下界 概率 {{frame.gradeLowerBounds?.probability?.map(pct).join(' / ')}}；次数 {{frame.gradeLowerBounds?.conditional_count?.join(' / ')}} 次；电流 {{frame.gradeLowerBounds?.conditional_peak_ka?.join(' / ')}} kA</small></div>
   <p v-else>点击地图、闪电或线路查看对应格点。</p>
   <div class="hint"><h3>冻结预测 · 同窗实况</h3><p>概率分级 {{frame.gradeLowerBounds.probability.map(pct).join(' / ')}}，次数分级 {{frame.gradeLowerBounds.conditional_count.join(' / ')}} 次，电流分级 {{frame.gradeLowerBounds.conditional_peak_ka.join(' / ')}} kA。</p><p v-if="frame.verification">有效窗入格落雷 · {{frame.verification.actual_count.flat().reduce((a,b)=>a+b,0)}} 次 · 峰值 {{Math.max(...frame.verification.actual_peak_ka.flat()).toFixed(1)}} kA</p><p v-else>实况与校验指标不可用。{{frame.verificationError}}</p><div v-if="frame.verification" class="metrics"><span>TP <b>{{frame.verification.metrics.tp}}</b></span><span>FP <b>{{frame.verification.metrics.fp}}</b></span><span>FN <b>{{frame.verification.metrics.fn}}</b></span><span>POD <b>{{frame.verification.metrics.POD===null?'—':pct(frame.verification.metrics.POD)}}</b></span><span>FAR <b>{{frame.verification.metrics.FAR===null?'—':pct(frame.verification.metrics.FAR)}}</b></span><span>CSI <b>{{frame.verification.metrics.CSI===null?'—':pct(frame.verification.metrics.CSI)}}</b></span></div><p>校验按冻结阈值 {{pct(frame.sourceMeta.threshold)}} 计算，显示参数不改变结果。</p></div>
  </aside>
 </div>
 <footer class="box top"><ForecastTransport :source="source"/></footer>
</section>
<div v-else v-show="!ask" :role="forecastBusy?'status':'alert'" class="sample-error">
 <h2>{{forecastBusy?'正在核验冻结预测…':'冻结预测暂时无法显示'}}</h2><p>{{error}}</p>
 <template v-if="!forecastBusy"><button class="primary" @click="source.start()">重新加载</button>
 <button v-if="times.length>1" @click="source.select((index+1)%times.length)">跳至下一帧</button></template>
</div>
<div class="foot">{{frame?.sourceMeta.model_version}}　·　某地区电网 10 kV 线路脱敏样本（2026）　·　仅供教学联调，不能定位单塔</div>
</main>
</template>
