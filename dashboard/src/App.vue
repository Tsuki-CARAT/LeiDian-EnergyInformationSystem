<script setup lang="ts">
import {computed,ref,onBeforeUnmount,watch} from 'vue'
import AskDesk from './components/AskDesk.vue'
import {beijing,adapt,type Frame,clock,colors,countAt,demo,pct,products,shared,type Product} from './course'
import CourseMap from './components/CourseMap.vue'
import {loadForecastRanges,loadFrozenForecast,type ForecastRange} from './forecast'
const scale=ref(1)
function fit(){scale.value=Math.min(innerWidth/1920,innerHeight/1080)}
fit()
window.addEventListener('resize',fit)
const example=ref(false),product=ref<Product>('1h_24'),head=ref(0),index=ref(0)
const frozen=ref(false),ranges=ref<ForecastRange[]>([]),forecastBusy=ref(false),forecastError=ref(''),frozenFrame=ref<Frame|null>(null),timeIndex=ref(0),frozenTime=ref('')
let requestId=0
function addFrameTime(start:string,steps:number){const zone=start.match(/(?:Z|[+-]\d\d:\d\d)$/)?.[0]||'Z';const offset=zone==='Z'?0:(zone[0]==='-'?-1:1)*(Number(zone.slice(1,3))*60+Number(zone.slice(4,6)));return new Date(Date.parse(start)+steps*15*60000+offset*60000).toISOString().slice(0,19)+zone}
const availableRanges=computed(()=>ranges.value.filter(r=>r.product===product.value&&r.head===head.value))
const frozenTimes=computed(()=>{const r=availableRanges.value[0];return r?Array.from({length:r.frames},(_,i)=>addFrameTime(r.start,i)):[]})
async function loadSelectedFrozen(){
 const id=++requestId;forecastError.value='';forecastBusy.value=true
 try{
  if(!availableRanges.value.length||!frozenTime.value)throw Error('当前产品、预测头或起报时间没有冻结数据。')
  const f=await loadFrozenForecast(frozenTime.value,product.value,head.value)
  if(id===requestId){frozenFrame.value=f;if(line.value&&!f.lines.some(l=>l.line_id===line.value))line.value='';if(cell.value!==null&&(cell.value<0||cell.value>=f.probability.length))cell.value=null;if(selectedPoint.value&&!f.points.some(p=>p[0]===selectedPoint.value?.[0]&&p[2]===selectedPoint.value?.[2]&&p[3]===selectedPoint.value?.[3]))selectedPoint.value=null}
 }
 catch(e){if(id===requestId){frozenFrame.value=null;line.value='';cell.value=null;selectedPoint.value=null;forecastError.value=e instanceof Error?e.message:'冻结预测读取失败。'}}
 finally{if(id===requestId)forecastBusy.value=false}
}
function updateFrozenRange(){const productRanges=ranges.value.filter(r=>r.product===product.value);if(!productRanges.some(r=>r.head===head.value))head.value=productRanges[0]?.head??0;timeIndex.value=0;frozenTime.value=frozenTimes.value[0]||'';void loadSelectedFrozen()}
async function chooseFrozen(){
 const id=++requestId
 frozen.value=true;example.value=false;ask.value=false;playing.value=false;line.value='';cell.value=null;index.value=0
 closeReplay('冻结预测');selectedPoint.value=null;frozenFrame.value=null;forecastError.value='正在读取冻结预测能力…'
 try{const available=await loadForecastRanges();if(id!==requestId||!frozen.value)return;ranges.value=available;if(!ranges.value.length)throw Error('服务未发布冻结预测范围。');product.value=ranges.value[0].product;head.value=ranges.value[0].head;timeIndex.value=0;frozenTime.value=addFrameTime(ranges.value[0].start,0);await loadSelectedFrozen()}
 catch(e){if(id!==requestId)return;frozenFrame.value=null;forecastError.value=e instanceof Error?e.message:'冻结预测能力读取失败。'}
}
const line=ref(''),cell=ref<number|null>(null),selectedPoint=ref<Frame['points'][number]|null>(null),playing=ref(false),speed=ref(1)
const grouped=ref(true)
const layers=ref([true,true,true,true,true])
const threshold=ref(.35),sigma=ref(1.2),opacity=ref(.9)
const windows=computed(()=>{
 if(product.value==='1h_3h')return ['0–1 小时','0–3 小时']
 const h=product.value==='1h_24'?1:3
 return Array.from({length:24/h},(_,i)=>i*h+'–'+(i+1)*h+' 小时')
})
const ask=ref(location.hash==='#ask')
function showAsk(){ask.value=true;playing.value=false;history.replaceState(null,'','#ask')}
const incoming=ref<Frame|null>(null)
const connected=ref(false)
const replayLabel=ref('未开始回放')
const currentFrame=computed(()=>connected.value?incoming.value?.time??null:null)
function readFrame(load:()=>Frame):{frame?:Frame;error?:string}{
 try{return {frame:load()}}
 catch(e){return {error:e instanceof Error?e.message:'无法解析当前帧'}}
}
const sampleResult=computed(()=>readFrame(shared))
const stamp=computed(()=>{
 const time=currentFrame.value??sampleResult.value.frame?.time
 return time?beijing(time).slice(0,16):''
})
let stream:EventSource|undefined

function closeReplay(label:string){
 stream?.close()
 stream=undefined
 connected.value=false
 incoming.value=null
 replayLabel.value=label
 cell.value=null
 selectedPoint.value=null
}
function startReplay(){
 closeReplay('正在连接…')
 const connection=new EventSource('/api/replay?start=32&speed=1&loop=0')
 stream=connection
 connected.value=true
 connection.addEventListener('frame',event=>{
  if(stream!==connection)return
  try{
   const data=JSON.parse(event.data)
   const f=adapt(data.frame)
   if(!f.mock||data.frame_time!==f.time||data.status!=='playing')throw Error()
   incoming.value=f
   replayLabel.value='回放中　'+(data.frame_index+1)+' / '+data.frame_count
  }catch{closeReplay('帧格式异常，已返回样例')}
 })
 connection.addEventListener('end',()=>{if(stream===connection)closeReplay('回放结束，已返回样例')})
 connection.onerror=()=>{if(stream===connection)closeReplay('连接中断，请检查 #14 服务')}
}
const result=computed<{frame?:Frame;error?:string}>(()=> frozen.value ? (frozenFrame.value?{frame:frozenFrame.value}:{error:forecastError.value||'冻结预测不可用。'}) :
 example.value ? (incoming.value?{frame:incoming.value}:sampleResult.value)
 : readFrame(()=>demo(product.value,index.value,head.value)))
const frame=computed(()=>result.value.frame)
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
 const observationUnavailable=frozen.value&&!f.verification
 return [['概率峰值',pct(Math.max(...f.probability))],['热点格',f.probability.filter(v=>v>=threshold.value).length],['高风险线路',f.lines.filter(l=>l.risk_level==='红').length],[frozen.value?'同窗实况落雷':'本帧落雷',observationUnavailable?'不可用':f.points.length+' 次'],[frozen.value?'同窗活跃格':'活跃格',observationUnavailable?'不可用':new Set(f.points.map(p=>p[0])).size]]
})
const levels=computed(()=>['红','橙','黄','蓝','未知'].map((k,i)=>({label:['红','橙','黄','蓝','未知'][i],color:colors[k],n:frame.value?.lines.filter(l=>l.risk_level===k).length||0})))
function select(id:number|null,l:string,point:Frame['points'][number]|null=null){cell.value=id;if(l)line.value=l;selectedPoint.value=point}
function source(s:boolean){
 ask.value=false;history.replaceState(null,'',location.pathname+location.search)
 if(example.value===s&&!frozen.value)return
 closeReplay('未开始回放')
 frozen.value=false;requestId++;frozenFrame.value=null;example.value=s;index.value=0;line.value='';cell.value=null;selectedPoint.value=null;playing.value=false;product.value='1h_24';head.value=0
}
function step(n:number){index.value=(index.value+n+96)%96}
let timer:number|undefined
watch([playing,speed],()=>{
 clearInterval(timer)
 if(playing.value)timer=window.setInterval(()=>step(1),900/speed.value)
})
onBeforeUnmount(()=>{stream?.close();clearInterval(timer);window.removeEventListener('resize',fit)})
</script>
<template>
<main :style="{transform:'translate(-50%,-50%) scale('+scale+')'}">
<header>
 <div class="brand"><svg viewBox="0 0 52 52"><circle cx="26" cy="26" r="23" fill="none" stroke="currentColor" stroke-width="2" stroke-dasharray="63 9"/><path fill="currentColor" d="M31 5 11 30H24L20 47 42 21H29Z"/></svg>雷电风险态势大屏</div>
 <nav><button :aria-pressed="!ask&&!example&&!frozen" @click="source(false)">动态演示</button><button :aria-pressed="!ask&&example" @click="source(true)">团队样例</button><button :aria-pressed="!ask&&frozen" @click="chooseFrozen">冻结预测</button><button :aria-pressed="ask" @click="showAsk()">智能问答</button></nav>
 <span class="badge">{{frozen?'FROZEN · 冻结真实预测':'MOCK · 模拟/样例数据'}}</span>
</header>
<section class="workspace assistant" v-show="ask">
 <AskDesk :visible="ask" :stamp="stamp" :line="example&&selected?selected.line_id:'MOCK-LINE-001'" :cell="example?cell:null" :current-frame="currentFrame"/>
</section>
<section v-if="frame" v-show="!ask" class="monitor" :aria-busy="forecastBusy">
 <div class="tools top">
  起报 · 北京时间 <strong>{{beijing(frame.time)}}</strong>
  <select v-if="example" aria-label="产品线" disabled><option :value="frame.productKey">{{frame.product}}</option></select>
  <select v-else v-model="product" aria-label="产品线" @change="frozen?updateFrozenRange():(head=0)"><option v-for="(v,k) in products" :key="k" :value="k">{{v}}</option></select>
  <select v-if="frozen" aria-label="预测头" v-model.number="head" @change="updateFrozenRange"><option v-for="h in [...new Set(ranges.filter(r=>r.product===product).map(r=>r.head))]" :key="h" :value="h">预测头 {{h}}</option></select>
  <select v-else-if="!example" v-model="head" aria-label="时段"><option v-for="(v,i) in windows" :value="i" :key="v">{{v}}</option></select>
  <select v-if="frozen" aria-label="冻结起报时间" v-model.number="timeIndex" @change="frozenTime=frozenTimes[timeIndex]||'';loadSelectedFrozen()"><option v-for="(t,i) in frozenTimes" :key="t" :value="i">{{beijing(t)}}</option></select>
  <p v-if="frozen">冻结 {{frame.sourceMeta?.model_version}} · 有效窗 {{frame.sourceMeta?.valid_start?beijing(frame.sourceMeta.valid_start):'—'}} 至 {{frame.sourceMeta?.valid_end?beijing(frame.sourceMeta.valid_end):'—'}}</p><p v-else-if="example">共享帧未提供预测头</p><p v-else>演示预测头</p>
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
   <div v-if="selected" class="hint"><h3>{{selected.line_id}}　{{pct(selected.risk_score)}} {{selected.risk_level}}</h3><p v-if="frozen">风险均值 {{pct(selected.tower_prob_mean??selected.risk_score)}} · 暴露杆塔 {{selected.exposed_towers}} / {{selected.tower_count}}。该帧没有线路几何，地图不绘制线路。</p><p v-else>{{example?'样例缺少杆塔位置，无法定位走廊。':'沿线模拟格点平均概率 · 红色标记表示概率 ≥ 35% 的模拟杆塔格。'}}</p></div>
  </aside>
  <article class="box map">
   <CourseMap :grouped="grouped" :frame="frame" :line="selected?.line_id||''" :cell="cell" :threshold="threshold" :sigma="sigma" :opacity="opacity" :layers="layers" @select="select"/>
   <div class="key">0%<i/>100%</div><small v-if="layers[4]">{{grouped?'点击闪电查看区内落雷最多的格点':'金色方格越大，落雷越多'}}</small>
  </article>
  <aside class="box settings">
   <h2>显示参数</h2>
   <div class="toggles"><template v-for="(v,i) in ['预测热力','线路走向','重点线路','风险塔格',frozen?'同窗实况落雷':'模拟落雷']" :key="i"><label v-if="!frozen||![1,2,3].includes(i)"><input type="checkbox" v-model="layers[i]" :disabled="example&&i>0&&i<4"/> {{v}}</label></template></div>
 <div class="switch" v-if="layers[4]" aria-label="落雷显示方式">
    <button :aria-pressed="grouped" @click="grouped=true">分区次数</button>
    <button :aria-pressed="!grouped" @click="grouped=false">逐事件查看</button>
   </div>
   <div class="symbol-key" aria-label="地图图例">
    <span v-if="layers[4]"><i :class="grouped?'strike':'tile'"/>{{frozen?'同窗实况落雷':'模拟落雷'}}</span>
    <span v-if="!frozen&&!example&&layers[2]"><i class="line-cell"/>重点线路</span>
    <span v-if="!frozen&&!example&&layers[3]"><i class="exposed"/>模拟风险塔格</span>
   </div>
   <div v-if="layers[4]&&!grouped" class="event-legend" aria-label="正负闪图例"><span><i class="positive"/>正闪</span><span><i class="negative"/>负闪</span><span><i class="zero"/>零电流</span><small>点径随 |电流| 增大</small></div>
   <label class="slider">显示阈值<input type="range" min=".05" max=".95" step=".05" v-model.number="threshold"/>{{pct(threshold)}}</label>
   <label class="slider">热力浓度<input type="range" min="0" max="1" step=".05" v-model.number="opacity"/>{{pct(opacity)}}</label>
   <label class="slider">图像平滑<input type="range" min="0" max="3" step=".1" v-model.number="sigma"/>{{sigma.toFixed(1)}}</label>
   <h2>网格详情</h2>
   <div v-if="cell!==null" class="cell-detail"><b>格点 {{cell}} · 行 {{Math.floor(cell/71)}} · 列 {{cell%71}}</b><template v-if="frozen"><div>预测概率 {{pct(frame.probability[cell])}} · {{gradeName('probability',frame.probability[cell],cell)}}</div><div>条件次数 {{frame.conditionalCount?.[Math.floor(cell/71)]?.[cell%71]?.toFixed(2)??'—'}} 次 · {{gradeName('conditional_count',frame.conditionalCount?.[Math.floor(cell/71)]?.[cell%71]??0,cell)}}</div><div>条件最大绝对电流 {{frame.conditionalPeak?.[Math.floor(cell/71)]?.[cell%71]?.toFixed(2)??'—'}} kA · {{gradeName('conditional_peak_ka',frame.conditionalPeak?.[Math.floor(cell/71)]?.[cell%71]??0,cell)}}</div><div v-if="frame.verification">同窗实况 {{frame.verification.actual_count[Math.floor(cell/71)][cell%71]}} 次 · 峰值 {{frame.verification.actual_peak_ka[Math.floor(cell/71)][cell%71].toFixed(1)}} kA</div><div v-else>同窗实况不可用</div><div v-if="frame.verification">事件 <span v-for="(event,i) in (selectedPoint?[selectedPoint]:frame.points.filter(p=>p[0]===cell).slice(0,3))" :key="i">{{event[2]}} {{event[3]===undefined||event[3]===null?'电流缺失':event[3]>0?'正闪 +'+event[3].toFixed(1)+' kA':event[3]<0?'负闪 '+event[3].toFixed(1)+' kA':'零电流'}}</span><span v-if="!frame.points.some(p=>p[0]===cell)">无事件</span></div><div v-else>事件不可用</div><small>等级下界 概率 {{frame.gradeLowerBounds?.probability?.map(pct).join(' / ')}}；次数 {{frame.gradeLowerBounds?.conditional_count?.join(' / ')}} 次；电流 {{frame.gradeLowerBounds?.conditional_peak_ka?.join(' / ')}} kA</small></template><template v-else><div>概率 {{pct(frame.probability[cell])}}</div><div>落雷时间 {{frame.points.filter(p=>p[0]===cell).map(p=>p[2]).join('、')||'无记录'}}</div></template></div>
   <p v-else>点击地图、闪电或线路查看对应格点。</p>
   <div v-if="frozen" class="hint"><h3>冻结预测 · 同窗实况</h3><p>预测等级边界来自 sidecar：概率 0.20/0.35/0.50；次数 2/5/10 次；电流 10/30/60 kA。绘图阈值不改变等级。</p><p v-if="frame.verification">实况来源 {{frame.verification.source_kind}} · {{frame.verification.actual_count.flat().reduce((a,b)=>a+b,0)}} 次 · 峰值 {{Math.max(...frame.verification.actual_peak_ka.flat()).toFixed(1)}} kA</p><p v-else>实况与校验指标不可用。{{frame.verificationError}}</p><div v-if="frame.verification" class="metrics"><span>TP <b>{{frame.verification.metrics.tp}}</b></span><span>FP <b>{{frame.verification.metrics.fp}}</b></span><span>FN <b>{{frame.verification.metrics.fn}}</b></span><span>POD <b>{{frame.verification.metrics.POD===null?'—':pct(frame.verification.metrics.POD)}}</b></span><span>FAR <b>{{frame.verification.metrics.FAR===null?'—':pct(frame.verification.metrics.FAR)}}</b></span><span>CSI <b>{{frame.verification.metrics.CSI===null?'—':pct(frame.verification.metrics.CSI)}}</b></span></div><p>颜色、阈值、平滑和透明度仅作用于绘图。</p></div>
   <div v-else class="hint"><h3>预测校验 · 演示模式</h3><p>动态演示不提供冻结预测校验数据，显示参数只影响绘图。</p></div>
  </aside>
 </div>
 <footer class="box top">
  <template v-if="!example&&!frozen">
   <button @click="playing=false;step(-1)">◀ 上一帧</button><button class="primary" @click="playing=!playing">{{playing?'暂停':'▶ 播放'}}</button><button @click="playing=false;step(1)">下一帧 ▶</button>
   <div class="timeline"><div><i v-for="i in 96" :class="{past:i-1<=index}" :style="{height:countAt(i-1)/30*100+'%'}" :key="i"/></div>
    <input aria-label="起报帧" type="range" min="0" max="95" v-model.number="index" @input="playing=false"/>
    <div><small v-for="i in [0,16,32,48,64,80,95]" :key="i">{{clock(i)}}</small></div>
   </div>
   <b>{{index+1}} / 96</b><select aria-label="播放速度" v-model="speed"><option v-for="v in [.5,1,2,4]" :key="v" :value="v">{{v}} 倍速</option></select>
  </template>
  <template v-else-if="example">
    <button v-if="!connected" class="primary" @click="startReplay">▶ 开始回放</button>
    <button v-else class="primary" @click="closeReplay('回放已停止')">停止回放</button>
    <b role="status">{{replayLabel}}</b>
    <span>Schema 1.0.0　·　{{incoming?'SSE 模拟帧':'共享样例'}}　·　产品线随当前帧显示</span>
    <button class="minor push" @click="showAsk()">前往问答 →</button>
  </template>
  <template v-else><b role="status">{{forecastBusy?'正在读取冻结帧，暂时显示上一帧…':forecastError||'冻结预测已加载'}}</b><span>冻结模型 · {{frame?.sourceMeta?.model_version}} · 同窗校验按 sidecar digest 对账</span><button class="minor push" :disabled="forecastBusy" @click="loadSelectedFrozen">重新读取</button></template>
 </footer>
</section>
<div v-else v-show="!ask" role="alert" class="sample-error">
 <h2>{{frozen?'冻结预测':example?'团队样例':'动态演示'}}暂时无法显示</h2><p>{{result.error}}</p>
 <button class="primary" @click="source(!example)">{{example?'返回动态演示':'查看团队样例'}}</button>
</div>
<div class="foot">某地区电网 10 kV 线路脱敏样本（2026）　·　仅供教学联调，不能定位单塔</div>
</main>
</template>
