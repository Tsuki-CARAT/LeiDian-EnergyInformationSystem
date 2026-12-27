<script setup lang="ts">
import {computed,ref,shallowRef,onMounted,onBeforeUnmount,watch,reactive} from 'vue'
import I from './Icon.vue'
import Trend from './Trend.vue'
import Relief from './Relief.vue'
import AskDesk from '../components/AskDesk.vue'
import {format,pct,pad,signed,date,time,summarise,loadRange,rank,interval,streamFrame,replayFrameForChat,levels,colors,type Strike} from './data'
import {beijing,products} from '../course'
import {useFrozen,loadCatalog,type Catalog} from '../useFrozen'
import ForecastTransport from '../components/ForecastTransport.vue'
import type {Hit} from './surface'
import {CITY_SCENE} from './city'
const params=new URLSearchParams(location.search)
const live=params.get('live')==='1'
const mode=ref(live?0:1),tabs=['观测流回放','历史回放','风险预测','智能研判']
const initDay=Number(params.get('day')?.replace('2026-06-',''))
const day=ref(initDay>=1&&initDay<=30&&Number.isInteger(initDay)?initDay:23)
const origin=Number(params.get('start')??(live?0:73))
const index=ref(Number.isInteger(origin)&&origin>=0&&origin<96?origin:0)
const speed=ref(Math.min(100,Math.max(.1,Number(params.get('speed'))||1)))
const loop=ref(params.get('loop')==='1'),playing=ref(false),scale=ref(1),error=ref(''),info=ref(false)
const full=ref(false),byPeak=ref(true),filter=ref(0),selection=ref<Hit>(),active=ref('')
const scene=ref(CITY_SCENE),metric=ref(1),model=ref(false)
const source=useFrozen()
const {frame,heads,head,product,times,index:issueIndex,options}=source
const historyCat=shallowRef<Catalog>(),range=shallowRef<Awaited<ReturnType<typeof loadRange>>>()
const incoming=shallowRef<ReturnType<typeof streamFrame>>(),message=ref('')
const display=reactive({layers:[true,true,true,true,true],opacity:.96,threshold:.12,sigma:1.2})
const predict=computed(()=>mode.value===2)
const instant=computed(()=>mode.value===0)
const cat=computed(()=>predict.value?source.catalog.value:historyCat.value)
const isReady=computed(()=>predict.value?!!frame.value:!!range.value&&(!instant.value||!!incoming.value))
const today=computed(()=>range.value!.today)
const check=computed(()=>predict.value?frame.value?.verification:null)
const events=computed<Strike[]>(()=>{
 if(predict.value)return check.value?.lightning_points.map(e=>[e.cell_id,e.current_ka,beijing(e.event_time).slice(11)])||[]
 return instant.value?incoming.value?.events||[]:range.value?.today.frames[index.value]||[]
})
const stats=computed(()=>summarise(events.value))
const windowLabel=computed(()=>{
 const m=frame.value?.sourceMeta
 return predict.value&&m?beijing(m.valid_start).slice(5,16)+' – '+beijing(m.valid_end).slice(5,16):time(index.value)+' – '+time(index.value+1)
})
const stamp=computed(()=>frame.value&&(predict.value||mode.value===3)?beijing(frame.value.time).slice(0,16):date(day.value)+' '+time(index.value))
const currentFrame=computed(()=>replayFrameForChat(instant.value,playing.value,!!incoming.value,stamp.value))
const pred=computed(()=>{
 const f=frame.value
 return predict.value&&f?{prob:Float64Array.from(f.probability),expected:Float64Array.from(f.conditionalCount.flat()),strength:Float64Array.from(f.conditionalPeak.flat())}:null
})
const ranking=computed(()=>pred.value?frame.value!.lines.map(row=>{
 const line=cat.value!.lines.find(l=>l.id===row.line_id)!
 return {...line,score:row.risk_score,level:levels.indexOf(row.risk_level),exposed:row.exposed_towers}
}):[])
const problem=computed(()=>predict.value?source.error.value:error.value)
function label(h:number){return interval(['1h_24','3h_8','1h_3h'].indexOf(product.value),h-1).label}
const picked=computed(()=>ranking.value.find(l=>l.id===active.value)||ranking.value[0])
const riskCounts=computed(()=>levels.map((_,i)=>ranking.value.filter(l=>l.level===i).length))
const allLines=computed(()=>ranking.value.length?ranking.value:cat.value?.lines||[])
const raw=computed(()=>{
 const f=pred.value
 return f?[f.prob,f.expected,f.strength][(predict.value?metric.value:1)-1]:stats.value.count
})
const view=computed(()=>({raw:raw.value,events:events.value,lines:allLines.value,active:picked.value?.id||active.value,
 layers:display.layers.slice(),sigma:display.sigma,threshold:display.threshold,opacity:display.opacity,
 prob:pred.value?.prob||null,focus:selection.value?.id??null,filter:filter.value,metric:pred.value?(predict.value?metric.value:1):0,selected:selection.value?.event||null}))
function adjustFrame(n:number){
 if(instant.value)return
 index.value=Math.min(95,Math.max(n,0))
}
const curve=computed(()=>range.value?.today.frames.map(f=>f.length)||[])
const maxCurve=computed(()=>Math.max(...curve.value,1))
const trendStart=computed(()=>Math.max(0,index.value-12))
const trend=computed(()=>today.value.frames.slice(trendStart.value,index.value+1).map((f,i)=>{
 const points=instant.value&&i+trendStart.value===index.value?events.value:f
 return [points.filter(e=>e[1]>0).length,points.filter(e=>e[1]<0).length]
}))
const detailRows=computed(()=>{
 const list=events.value.filter(e=>!filter.value||Math.sign(e[1])===filter.value)
 return (byPeak.value?list.sort((a,b)=>Math.abs(b[1])-Math.abs(a[1])):list.reverse()).slice(0,60)
})
const groups=computed(()=>stats.value.bins.map(a=>a.reduce((s,n)=>s+n,0)))
const focusEvents=computed(()=>events.value.filter(e=>e[0]===selection.value?.id))
const dataLabels=computed(()=>{
 const s=stats.value,obs=events.value.length,peak=obs?s.peak.toFixed(1):'—'
 const list=predict.value?[
 ['grid','概率峰值',pred.value?pct(Math.max(...pred.value.prob)):'—',''],
 ['range','预测热点格',pred.value?pred.value.prob.filter(n=>n>=display.threshold).length:'—','格'],
 ['pulse','红橙线路',pred.value?riskCounts.value[2]+riskCounts.value[3]:'—','条'],
 ['tower','暴露杆塔',pred.value?ranking.value.reduce((a,l)=>a+l.exposed,0):'—','基'],
 ['bolt','同窗落雷',check.value?format(obs):'—','次'],['pin','同窗活跃格',check.value?s.active:'—','格']
 ]:[['bolt','落雷总次数',format(obs),'次'],['plus','正闪次数',format(s.positive),'次'],['minus','负闪次数',format(s.negative),'次'],['live','峰值电流',peak,'kA'],['range','平均强度',obs?s.mean.toFixed(1):'—','kA'],['grid','活跃格点',s.active,'格']]
 return list
})
const timer=ref<number>()
let stream:EventSource|undefined,rev=0
function stop(status=''){
 clearTimeout(timer.value);stream?.close();stream=undefined;playing.value=false;incoming.value=undefined;message.value=status
 if(instant.value)selection.value=undefined
}
function schedule(){
 timer.value=window.setTimeout(()=>{
  if(!playing.value||!range.value)return
  if(index.value===95&&!loop.value){stop('播放结束');return}
  index.value=(index.value+1)%96
  schedule()
 },800/speed.value)
}
function run(){
 stop()
 if(!range.value)return
 message.value=''
 if(index.value===95&&!instant.value)index.value=0
 playing.value=true
 if(!instant.value){schedule();return}
 message.value='正在校验观测源…'
 const s=stream=new EventSource('/api/observations/replay?day='+date(day.value)+'&start='+index.value+'&speed='+speed.value+'&loop='+Number(loop.value))
 s.addEventListener('frame',e=>{
  if(s!==stream)return
  try{
   const f=streamFrame(day.value,JSON.parse(e.data))
   if(f.events.length!==curve.value[f.index]||f.outside!==today.value.outside[f.index])throw Error('观测快照不一致，请重新载入。')
   index.value=f.index;incoming.value=f;message.value=''
  }catch(err){stop((err as Error).message)}
 })
 s.addEventListener('end',e=>{if(s===stream){
  stop('历史回放结束，观测已清空')
  if(JSON.parse(e.data).status==='source_changed')message.value='来源已变更，请重新载入'
 }})
 s.onerror=()=>{if(s===stream)stop('回放连接中断，请检查本机网关')}
}
async function refresh(){
 const current=++rev
 stop();range.value=undefined;error.value='';selection.value=undefined
 try{
  const c=await loadCatalog()
  if(current!==rev)return
  const r=await loadRange(day.value,c.version)
  if(current!==rev)return
  historyCat.value=c;range.value=r
  if(instant.value)run()
 }catch(e){if(current===rev)error.value=(e as Error).message}
}
function switchMode(n:number){
 if(n===mode.value)return
 const last=mode.value
 rev++;stop();source.cancel()
 if(n!==3)selection.value=undefined
 full.value=false;filter.value=0;mode.value=n;model.value=false
 display.threshold=n===2 ? .1 : .12
 if(n===2){
  scene.value='3D'
  void source.start(last===3?undefined:date(day.value)+'T'+time(index.value)+':00+08:00')
 }else if(n!==3){
  scene.value=CITY_SCENE
  frame.value=undefined
  void refresh()
 }
}
function openClassic(){history.replaceState(null,'',location.pathname+'#classic');location.reload()}
function chooseLine(id:string){
 if(scene.value===CITY_SCENE)scene.value='3D'
 active.value=id
 display.layers[2]=true
 const line=allLines.value.find(l=>l.id===id)!
 selection.value={x:0,y:0,id:line.towers[0],line:id,r:0}
}
function choose(h:Hit){
 if(h.line)active.value=h.line
 if(h.event)display.layers[4]=true
 selection.value=h
}
function resize(){scale.value=Math.min(innerWidth/1920,innerHeight/1080)}
function escape(e:KeyboardEvent){if(e.key==='Escape'){info.value=false;model.value=false;full.value=false;selection.value=undefined}}
watch(index,()=>{if(!selection.value?.line)selection.value=undefined;message.value=''})
watch([speed,loop],()=>{if(playing.value)run()})
watch(day,refresh)
watch(frame,()=>{selection.value=undefined})
watch(filter,()=>selection.value=undefined)
onMounted(()=>{
 resize();window.addEventListener('resize',resize);window.addEventListener('keydown',escape)
 if(location.hash==='#ask')switchMode(3)
 else if(params.get('view')==='forecast')switchMode(2)
 else void refresh()
})
onBeforeUnmount(()=>{stop();rev++;window.removeEventListener('resize',resize);window.removeEventListener('keydown',escape)})
const comparison=computed(()=>{
 const c=check.value
 if(!c)return []
 return ['probability','conditional_count','conditional_peak_ka'].map((key,i)=>{
  const cuts=c.grade_lower_bounds[key]
  const grades=c.grades[key].flat()
  const truth=(i===2?c.actual_peak_ka:c.actual_count).flat()
  return {label:['概率','次数','强度'][i],cuts,values:[1,2,3,4].map(g=>grades.filter(n=>n===g).length),
    truth:i===0?[truth.filter(n=>n>0).length]:[...cuts,Infinity].map((b,j)=>truth.filter(n=>n>=(cuts[j-1]||0)&&n<b).length)}
 })
})
</script>
<template>
<div id="atlas" :style="{transform:'translate(-50%,-50%) scale('+scale+')'}">
 <div class="mast">
  <button class="identity" title="打开经典网格核验页" @click="openClassic"><svg viewBox="0 0 54 54"><path d="M26 4A23 23 0 0 0 6 36M28 50a23 23 0 0 0 20-32" fill="none" stroke="currentColor" stroke-width="3.7"/><path d="M36 1 10 30h15l-6 23 26-32H30z" fill="currentColor"/></svg><strong>雷迹</strong><i/>配电网雷电态势感知</button>
  <div class="tabs"><button v-for="(tab,i) in tabs" :class="{active:mode===i}" @click="switchMode(i)"><I :name="['live','history','predict','ask'][i]"/>{{tab}}</button></div>
  <div class="system"><span class="status">{{instant?'历史流回放':predict?'冻结模型':mode===3?'本地研判':'历史观测'}}</span><span class="stamp">{{isReady||mode===3?stamp:'—'}}</span><button title="数据口径" @click="info=true"><I name="info"/></button></div>
 </div>
 <div v-show="mode===3" class="workspace assistant"><AskDesk local :visible="mode===3" :stamp="stamp" :line="active||frame?.lines[0]?.line_id||historyCat?.lines[0]?.id||''" :forecast="frame?.sourceMeta" :cell="selection?.id??null" :current-frame="currentFrame"/></div>
 <template v-if="mode!==3">
 <div v-if="problem||(predict?!frame:!range)" class="blank"><b>{{problem||(predict?'正在核验冻结预测…':'正在读取历史记录…')}}</b>
  <button v-if="problem" @click="predict?source.start():refresh()">重新加载</button>
  <button v-if="problem&&predict && times.length>1" @click="source.select((issueIndex+1)%times.length)">下一帧</button>
 </div>
 <template v-else>
 <div class="kpis">
  <div v-for="([icon,label,value,unit],i) in dataLabels" :class="'kpi k'+i">
   <div class="metricIcon"><I :name="String(icon)"/></div><div><span>{{label}}</span><div><strong>{{isReady?value:'—'}}</strong><small>{{unit}}</small></div></div>
  </div>
 </div>
 <div class="panes" v-if="isReady">
  <div v-if="!predict" class="stack">
   <div class="tile polarity">
    <div class="sectionTitle">闪电极性<small>占比</small></div>
    <div class="polarityBody">
     <div class="ring"><svg viewBox="0 0 160 160"><circle cx="80" cy="80" r="65" stroke="#253346"/><circle v-for="(n,i) in [stats.positive,stats.negative]" pathLength="100" cx="80" cy="80" r="65" :stroke="i?'var(--ice)':'var(--gold)'" :stroke-dasharray="Math.max(0,100*n/(events.length||1)-.75)+' 100'" :stroke-dashoffset="i?-100*stats.positive/(events.length||1):0"/></svg><div><strong>{{format(events.length)}}</strong><small>落雷次数</small></div></div>
     <div class="ratios"><button v-for="(n,i) in [stats.positive,stats.negative]" :class="{chosen:filter===(i?-1:1)}" @click="filter=filter===(i?-1:1)?0:i?-1:1"><span :class="i?'minusDot':'plusDot'">{{i?'负闪':'正闪'}}</span><b>{{pct(n/events.length)}}</b></button></div>
    </div>
    <div class="footNote">零电流 {{events.length-stats.positive-stats.negative}} 次<span>入格率 {{pct(events.length/(events.length+today.outside[index]))}}</span></div>
   </div>
   <div class="tile intensity">
    <div class="sectionTitle">电流强度分布<small>kA</small></div>
    <div class="keyPair"><span class="plusDot">正闪</span><span class="minusDot">负闪</span></div>
    <div class="bars"><div class="bin" v-for="(b,i) in stats.bins">
     <span>{{['0 – 5','5 – 10','10 – 20','20 – 40','≥ 40'][i]}}</span>
     <div><i v-for="(n,j) in b" :style="{width:n/Math.max(1,...groups)*100+'%',background:['var(--gold)','var(--ice)','#bbc4d2'][j]}"/></div><b>{{format(groups[i])}}</b>
    </div></div>
    <div class="footNote">强闪 ≥ 20 kA<span>{{format(groups[3]+groups[4])}} 次</span></div>
   </div>
  </div>
  <div v-else class="stack forecast">
   <div class="tile product">
    <div class="sectionTitle">预报产品<small>冻结模型</small></div>
    <div class="seg"><button v-for="p in options" :class="{on:p===product}" @click="source.change(p)">{{products[p]}}</button></div>
    <label class="row">预报时段<select :value="head" aria-label="预报时段" @change="source.change(product,Number(($event.target as HTMLSelectElement).value))"><option v-for="h in heads" :value="h">{{label(h)}}</option></select></label>
    <div class="row">显示阈值<input type="range" min="0" max="1" step=".01" v-model.number="display.threshold" aria-label="显示阈值"/>{{pct(display.threshold)}}</div>
   </div>
   <div class="tile ranking"><div class="sectionTitle">线路风险排行<small>暴露杆塔 / 基</small></div>
    <div class="rankLegend"><span v-for="i in [3,2,1,0]" :style="{color:colors[i]}">{{levels[i]}} {{riskCounts[i]}}</span></div>
    <button v-for="(l,i) in ranking" @click="chooseLine(l.id)" :class="{current:picked?.id===l.id}"><i :style="{background:colors[l.level]}"/>{{l.id}} <b>{{l.score.toFixed(3)}}</b><span>{{l.exposed}} / {{l.towers.length}}</span></button>

   </div>
  </div>
  <div class="center" :class="{expanded:full}">
   <Relief v-model:scene="scene" :settings="display" :view="view" :expanded="full" :title="predict?['','落雷概率','条件次数','条件峰值电流'][metric]+(check?' · 同窗观测':' · 实况不可用'):'落雷空间分布'"  :window="windowLabel" @select="choose" @clear="selection=undefined" @expand="full=!full"/>
   <div class="seg mapMode" v-if="predict"><button v-for="(m,i) in ['概率','次数','强度']" :class="{on:i+1===metric}" @click="metric=i+1">{{m}}</button></div>
   <div class="seg mapMode" v-else-if="!instant"><button v-for="(m,i) in ['全部','正闪','负闪']" :class="{on:[0,1,-1][i]===filter}" @click="filter=[0,1,-1][i]">{{m}}</button></div>
   <div v-if="selection" class="inspect">
    <div class="row"><b>{{selection.group?'聚合落雷 · '+selection.group.count+' 次':selection.line||'格点 '+selection.id}}</b><button title="关闭明细" @click="selection=undefined"><I name="close"/></button></div>
    <div v-if="selection.group" class="groupDetail"><span class="hot">正闪 {{selection.group.positive}}</span>　<span class="cold">负闪 {{selection.group.negative}}</span><br/>最强闪所在格点 {{selection.id}}</div>
    <div v-if="selection.line&&picked">{{levels[picked.level]}}色 · 风险分 {{picked.score.toFixed(4)}}<br>暴露 {{picked.exposed}} / {{picked.towers.length}} 基　{{picked.kv}} kV</div>
    <div v-else>{{Math.floor(selection.id/71)}} 行　{{selection.id%71}} 列　{{predict&&!check?'实况不可用':focusEvents.length+' 次落雷'}}</div>
    <div v-if="pred">原始概率 {{pct(pred.prob[selection.id])}}<br/>条件次数 {{pred.expected[selection.id].toFixed(2)}} 次　{{pred.strength[selection.id].toFixed(1)}} kA</div>
    <div v-if="check">目标窗实测 {{check.actual_count.flat()[selection.id]}} 次　{{check.actual_peak_ka.flat()[selection.id].toFixed(1)}} kA</div>
    <div class="focusList"><div v-for="ev in selection.event?[selection.event,...focusEvents.filter(e=>e!==selection.event)]:focusEvents" class="row">{{ev[2].slice(0,12)}}<span :class="ev[1]>0?'hot':'cold'">{{ev[1]>0?'正闪':ev[1]<0?'负闪':'零值'}} {{signed(ev[1])}} kA</span></div></div>
   </div>
  </div>
  <div class="stack" v-if="!predict">
   <div class="tile trend"><div class="sectionTitle">落雷趋势<small>近 3 小时 · 次</small></div>
    <div class="keyPair"><span class="plusDot">正闪</span><span class="minusDot">负闪</span></div>
    <Trend :values="trend" :start="trendStart"/>
   </div>
   <div class="tile details">
    <div class="sectionTitle">落雷明细<button @click="byPeak=!byPeak"><I name="sort"/>{{byPeak?'强度优先':'最新优先'}}</button></div>
    <div class="eventRow listHeader"><span>时间</span><span>格点</span><span>电流 / kA</span></div>
    <div class="scroll"><button class="eventRow" v-for="e in detailRows" :class="{current:e===selection?.event}" @click="choose({x:0,y:0,id:e[0],event:e,r:0})"><span>{{e[2].slice(0,8)}}</span><span>{{e[0]}}</span><b :class="e[1]>0?'hot':'cold'">{{signed(e[1])}}</b></button><div v-if="!detailRows.length" class="noData">本窗口无匹配落雷</div></div>
   </div>
  </div>
  <div v-else class="stack verification">
   <div class="tile"><div class="sectionTitle">预测校验<small>冻结阈值 {{pct(frame!.sourceMeta.threshold)}}</small></div>
    <template v-if="check"><div class="verifyGrid"><div v-for="(x,i) in [check.metrics.tp,check.metrics.fp,check.metrics.fn,pct(check.metrics.POD),pct(check.metrics.FAR),pct(check.metrics.CSI)]"><small>{{['命中','空报','漏报','POD','FAR','CSI'][i]}}</small><b>{{x}}</b></div></div>
    <div class="footNote">同窗实际落雷<span>{{stats.active}} 格</span></div></template>
    <p v-else>{{frame?.verificationError}}</p>
   </div>
   <div class="tile comparison"><div class="sectionTitle">分级对照<small>格点数</small></div>
    <div v-for="g in comparison"><div class="row"><b>{{g.label}}</b><small>{{g.label==='概率'?g.cuts.map(pct).join(' / '):g.cuts.join(' / ')+(g.label==='强度'?' kA':' 次')}}</small></div>
    <div class="bins"><span>预测</span><b v-for="(n,i) in g.values" :style="{color:colors[i]}">{{n}}</b></div>
    <div class="bins"><span>{{g.label==='概率'?'有雷':'实测'}}</span><b v-for="n in g.truth">{{n}}</b></div></div>
    <button class="more" @click="model=true">模型评估与敏感性分析　↗</button>
   </div>
  </div>
 </div>
 <div v-else class="blank"><b>{{message||'已停止推送，当前观测已清空'}}</b><button v-if="!playing" @click="run">重新连接</button></div>
 <div v-if="predict" class="transport tile">
  <select :value="issueIndex" aria-label="冻结起报时间" @change="source.select(Number(($event.target as HTMLSelectElement).value))"><option v-for="(t,i) in times" :value="i">{{beijing(t)}}</option></select>
  <ForecastTransport :source="source"/>
 </div>
 <div v-else class="transport tile">
  <div class="datePicker"><I name="calendar"/><select v-model.number="day" aria-label="观测日期"><option v-for="d in 30" :value="d">2026 / 06 / {{pad(d)}}</option></select></div>
  <div class="controls"><button title="上一帧" @click="adjustFrame(index-1)" :disabled="instant||index===0"><I name="prev"/></button>
   <button class="play" :title="playing?(instant?'停止回放':'暂停'):'播放'" @click="playing?stop():run()"><I :name="playing?'pause':'play'"/></button>
   <button title="下一帧" @click="adjustFrame(index+1)" :disabled="instant||index===95"><I name="next"/></button></div>
  <div class="sequence">
   <div class="ticks"><i v-for="(n,i) in curve" :style="{height:Math.max(4,Math.sqrt(n/maxCurve)*40)+'px'}" :class="{past:i<=index}"/></div>
   <div class="cursor" :style="{left:index/95*100+'%'}"><b>{{time(index)}}</b></div>
   <input type="range" :disabled="instant" min="0" max="95" v-model.number="index" aria-label="起报帧"/>
   <div class="hours"><span v-for="n in [0,12,24,36,48,60,72,84,95]">{{time(n)}}</span></div>
  </div>
  <div class="speedBox"><b>{{message&&!instant?message:pad(index+1)+' / 96'}}</b><select v-model.number="speed" aria-label="播放速度"><option v-for="s in [...new Set([.5,1,2,4,speed])]" :value="s">{{s}}×</option></select><button :class="{on:loop}" title="循环播放" @click="loop=!loop"><I name="history"/></button></div>
 </div>
 </template></template>
 <div class="baseBar"><span>10 kV 配电网　 /　 65 × 71 网格　 /　 {{predict?'冻结预测 · '+(frame?.sourceMeta.model_version||'—'):'历史观测 · 北京时间'}}</span><span>2026 年 6 月　 ·　 15 分钟 / 帧　　{{isReady&&!predict&&mode!==3?'未入格 '+today.outside[index]+' 次':''}}</span></div>
 <div v-if="info||model" class="scrim" @click.self="info=model=false"><div class="dialog tile">
  <div class="sectionTitle">{{model?'模型评估与敏感性分析':'数据口径与模型边界'}}<button @click="info=model=false" title="关闭"><I name="close"/></button></div>
  <template v-if="model">
   <p>冻结模型 · 测试集终评</p>
   <table v-if="cat?.evaluation?.length" class="evalTable">
    <thead><tr><th v-for="h in ['产品','校准','CSI','POD','FAR','精确率']">{{h}}</th></tr></thead>
    <tbody><tr v-for="row in cat.evaluation"><td v-for="v in row">{{v}}</td></tr></tbody>
   </table>
   <p v-else>未读取到冻结模型评估报告。</p>
   <small>来源　model_training/results/eval_report.md<br>上表为各产品在整个测试段的汇总结果。地图按所选预测头的冻结阈值单独核验。</small>
  </template>
  <template v-else>
  <p>观测来自 2026 年 6 月课程 CSV。仅统计入格记录，正负号代表极性，强度取电流绝对值。闪电标记汇总相邻点，颜色对应最强闪的极性，点击可核对其所在格点。明细展示排序前 60 条。</p>
  <p>上海底图仅提供地形与道路示意，叠加的课程网格没有上海实测定位依据。请切换到 2D 或 3D 核对原始格点。</p>
  <p>使用脱敏 2 km 网格。线路按杆塔序号连接，不能据此定位真实线路或单塔。观测流回放来自历史记录，未接入在线供应商。</p>
  </template>
  <p>预测展示训练后冻结的格点概率、有雷条件下的次数和峰值绝对电流。同窗实况按预报有效窗左闭右开统计，仅用于事后校验。</p>
  <p>分级按蓝、黄、橙、红四档递增，边界取上档。校验仅对完整预报时段计算，分母为零时显示“—”。线路分数按杆塔均值、电压与历史故障系数聚合，暴露不代表单塔定位。</p>
  <template v-if="pred"><b>线路敏感性　 /　 当前起报</b><div class="scenario row" v-for="s in [{l:'标准口径',top:false,h:1},{l:'前 10 基均值',top:true,h:1},{l:'关闭故障系数',top:false,h:0},{l:'故障系数加倍',top:false,h:2}]"><span>{{s.l}}</span><span>红橙 {{rank(cat!.lines,pred.prob,s.top,.35,s.h).filter(l=>l.level>=2).length}} 条</span></div>
  <p>暴露阈值 20% / 35% / 50% 对应 {{[.2,.35,.5].map(t=>rank(cat!.lines,pred!.prob,false,t).reduce((a,b)=>a+b.exposed,0)).join(' / ')}} 基。</p></template>
 </div></div>
</div>
</template>
