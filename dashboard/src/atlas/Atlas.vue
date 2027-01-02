<script setup lang="ts">
import {computed,ref,shallowRef,onMounted,onBeforeUnmount,watch,reactive} from 'vue'
import I from './Icon.vue'
import Trend from './Trend.vue'
import Relief from './Relief.vue'
import AskDesk from '../components/AskDesk.vue'
import {format,pct,pad,signed,date,time,summarise,loadRange,rank,products,interval,streamFrame,replayFrameForChat,levels,colors,type Strike } from './data'
import {beijing,type Product} from '../course'
import {loadCatalog,origins,type Catalog} from '../useFrozen'
import {loadFrozenForecast,type ForecastView} from '../forecast'
import {CITY_SCENE} from './city'
import type {Hit} from './surface'
const params=new URLSearchParams(location.search)
const live=params.get('live')==='1'
const kafkaFlink=params.get('source')==='kafka_flink'
const mode=ref(location.hash==='#ask'?3:live?0:1),tabs=['实时监测','历史回放','风险预测','智能研判']
const initDay=Number(params.get('day')?.replace('2026-06-','')||(kafkaFlink?15:0))
const day=ref(initDay>=1&&initDay<=30&&Number.isInteger(initDay)?initDay:23)
const origin=Number(params.get('start')??(live?0:73))
const index=ref(Number.isInteger(origin)&&origin>=0&&origin<96?origin:0)
const speed=ref(Math.min(100,Math.max(.1,Number(params.get('speed'))||1)))
const loop=ref(params.get('loop')==='1'),playing=ref(false),scale=ref(1),error=ref(''),info=ref(false)
const full=ref(false),byPeak=ref(true),filter=ref(0),selection=ref<Hit>(),active=ref('')
const scene=ref(CITY_SCENE)
const product=ref(0),head=ref(0),metric=ref(1),model=ref(false)
const cat=shallowRef<Catalog>(),range=shallowRef<Awaited<ReturnType<typeof loadRange>>>()
const incoming=shallowRef<ReturnType<typeof streamFrame>>(),message=ref('')
const display=reactive({layers:[true,true,true,true,true],opacity:.96,threshold:.12,sigma:1.2})
const predict=computed(()=>mode.value===2)
const instant=computed(()=>mode.value===0)
const isReady=computed(()=>!!range.value&&(!instant.value||!!incoming.value))
const today=computed(()=>range.value!.today)
// Only a fully loaded frame can be captured. A stopped stream carries a reason, never a cached value.
const chatFrame=ref<string|null>(null)
const chatScreen=ref<string>()
const liveChat=computed(()=>mode.value===3&&['following','connecting'].includes(chatScreen.value||''))
const streaming=computed(()=>instant.value||liveChat.value)
const liveProblem=ref('')
function receiveChatFrame(){
 if(mode.value!==3||!incoming.value)return
 chatFrame.value=stamp.value.replace(' ','T')+':00+08:00'
 chatScreen.value='following'
 liveProblem.value=''
}
function clearLive(status:string){
 chatFrame.value=null
 chatForecast.value=undefined
 chatScreen.value=status
}
function liveControl(action:string,at:string){
 if(mode.value!==3)return
 if(action==='lock'&&chatScreen.value==='following'&&chatFrame.value){
  stop()
  chatScreen.value='snapshot'
  return
 }
 if(action==='stop'){
  rev++;stop();clearLive('stopped');liveProblem.value='';return
 }
 if(action!=='start'&&action!=='resume')return
 const from=action==='resume'?chatFrame.value?.slice(0,16).replace('T',' '):at
 if(!from||!/^2026-06-(?:0[1-9]|[12]\d|30) (?:[01]\d|2[0-3]):(?:00|15|30|45)$/.test(from)){
  liveProblem.value='请选择 2026 年 6 月内的整 15 分钟时刻。'
  return
 }
 const d=Number(from.slice(8,10))
 liveProblem.value=''
 clearLive('connecting')
 index.value=Number(from.slice(11,13))*4+Number(from.slice(14,16))/15
 if(d!==day.value)day.value=d
 else if(range.value)run()
 else void refresh()
}
const chatForecast=shallowRef<ForecastView['sourceMeta']>()
const frame=shallowRef<ForecastView>()
const events=computed<Strike[]>(()=>predict.value?frame.value?.verification?.lightning_points.map(e=>[e.cell_id,e.current_ka,beijing(e.event_time).slice(11)] as Strike)||[]:instant.value?incoming.value?.events||[]:range.value?.today.frames[index.value]||[])
const stats=computed(()=>summarise(events.value))
const windowLabel=computed(()=>predict.value&&frame.value?beijing(frame.value.sourceMeta.valid_start).slice(5,16)+' – '+beijing(frame.value.sourceMeta.valid_end).slice(5,16):time(index.value)+' – '+time(index.value+1))
const stamp=computed(()=>date(day.value)+' '+time(index.value))
const currentFrame=computed(()=>replayFrameForChat(instant.value,playing.value,!!incoming.value,stamp.value))
const opts=computed(()=>Array.from({length:[24,8,2][product.value]},(_,i)=>interval(product.value,i)))
const productKey=computed<Product>(()=>(['1h_24','3h_8','1h_3h'] as const)[product.value])
const issues=computed(()=>origins(cat.value?.forecast_ranges||[],productKey.value,head.value+1))
const days=computed(()=>predict.value?[...new Set(issues.value.map(t=>Number(t.slice(8,10))))]:Array.from({length:30},(_,i)=>i+1))
let ticket=0,request:AbortController|undefined
const pending=ref(false)
async function readPrediction(){
 const id=++ticket
 request?.abort();frame.value=undefined;pending.value=false
 if(!predict.value||!range.value)return
 const at=date(day.value)+'T'+time(index.value)+':00+08:00'
 if(!issues.value.includes(at)){message.value='该时次未发布';return}
 pending.value=true;message.value=''
 request=new AbortController()
 try{
  const f=await loadFrozenForecast(at,productKey.value,head.value+1,request.signal)
  if(id!==ticket)return
  const lines=cat.value!.lines
  if(f.lines.length!==lines.length||f.lines.some(row=>!lines.some(l=>row.line_id===l.id&&l.towers.length===row.tower_count)))throw Error('线路与台账不一致')
  frame.value=f
 }catch(e){if(id===ticket)message.value=(e as Error).message}
 finally{if(id===ticket)pending.value=false}
}
watch([index,product,head,range,mode],()=>{selection.value=undefined;void readPrediction()})
const pred=computed(()=>{
 const f=frame.value
 return predict.value&&f?{prob:Float64Array.from(f.probability),expected:Float64Array.from(f.conditionalCount.flat()),strength:Float64Array.from(f.conditionalPeak.flat())}:null
})
const check=computed(()=>{
 const m=frame.value?.verification?.metrics
 return m&&predict.value?{obs:stats.value,hit:m.tp,empty:m.fp,miss:m.fn,pod:m.POD,far:m.FAR,csi:m.CSI}:null
})
const ranking=computed(()=>pred.value?frame.value!.lines.map(row=>{
 const line=cat.value!.lines.find(l=>l.id===row.line_id)!
 return {...line,score:row.risk_score,level:levels.indexOf(row.risk_level),exposed:row.exposed_towers}
}):[])
const picked=computed(()=>ranking.value.find(l=>l.id===active.value)||ranking.value[0])
const riskCounts=computed(()=>levels.map((_,i)=>ranking.value.filter(l=>l.level===i).length))
const allLines=computed(()=>ranking.value.length?ranking.value:cat.value?.lines||[])
const raw=computed(()=>{
 const f=pred.value
 if(!f&&filter.value)return summarise(events.value.filter(e=>Math.sign(e[1])===filter.value)).count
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
const trendStart=computed(()=>Math.max(0,index.value-11))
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
 ['bolt','本窗落雷',check.value?format(obs):'—','次'],['pin','落雷格点',check.value?s.active:'—','格']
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
  if(predict.value&&pending.value){schedule();return}
  if(index.value===95&&!loop.value){stop('播放结束');return}
  index.value=(index.value+1)%96
  schedule()
 },800/speed.value)
}
function run(){
 stop()
 if(!range.value)return
 message.value=''
 if(index.value===95&&!streaming.value)index.value=0
 playing.value=true
 if(!streaming.value){schedule();return}
 if(mode.value===3)clearLive('connecting')
 message.value='正在校验观测源…'
 const endpoint=kafkaFlink?'/api/dashboard/kafka-replay':'/api/observations/replay'
 const s=stream=new EventSource(endpoint+'?day='+date(day.value)+'&start='+index.value+'&speed='+speed.value+'&loop='+Number(loop.value))
 s.addEventListener('frame',e=>{
  if(s!==stream)return
  try{
   const f=streamFrame(day.value,JSON.parse(e.data))
   if(f.events.length!==curve.value[f.index])throw Error('数据版本不同，请重新生成本地数据')
   index.value=f.index;incoming.value=f;message.value=''
   receiveChatFrame()
  }catch(err){
   stop((err as Error).message)
   if(mode.value===3){clearLive('disconnected');liveProblem.value=message.value}
  }
 })
 s.addEventListener('end',e=>{if(s===stream){
  stop('历史回放结束，观测已清空')
  if(JSON.parse(e.data).status==='source_changed')message.value='来源已变更，请重新载入'
  if(mode.value===3){
   const ended=message.value.includes('结束')
   clearLive(ended?'ended':'disconnected')
   if(!ended)liveProblem.value=message.value
  }
 }})
 s.onerror=()=>{if(s===stream){
  stop('回放连接中断，请检查本机网关')
  if(mode.value===3)clearLive('disconnected')
 }}
}
async function refresh(){
 const current=++rev
 stop();range.value=undefined;error.value='';selection.value=undefined
 try{
  const c=await loadCatalog()
  if(current!==rev)return
  if(predict.value){
   const available=origins(c.forecast_ranges,productKey.value,head.value+1)
   if(available.length&&!available.some(t=>t.startsWith(date(day.value)))){
    day.value=Number(available[0].slice(8,10));return
   }
  }
  const r=await loadRange(day.value,c.version)
  if(current!==rev)return
  cat.value=c;range.value=r
  if(streaming.value)run()
 }catch(e){if(current===rev){
  error.value=(e as Error).message
  if(mode.value===3){clearLive('disconnected');liveProblem.value=error.value}
 }}
}
function switchMode(n:number){
 if(n===mode.value)return
 const carry=n===3&&instant.value&&(playing.value||!range.value&&!error.value)
 const back=n===0&&liveChat.value&&playing.value
 liveProblem.value=''
 if(n===3){
  chatForecast.value=predict.value&&!pending.value&&isReady.value?frame.value?.sourceMeta:undefined
  chatFrame.value=instant.value?currentFrame.value:predict.value?chatForecast.value?.frame_time??null:
   isReady.value?stamp.value.replace(' ','T')+':00+08:00':null
  chatScreen.value=carry?(chatFrame.value?'following':'connecting'):message.value.includes('结束')?'ended':
   /中断|变更/.test(message.value)?'disconnected':
   !chatFrame.value?'stopped':instant.value?'snapshot':predict.value?'forecast':'history'
  if(chatScreen.value==='ended'||chatScreen.value==='disconnected')chatFrame.value=null
 }else{
  chatFrame.value=null;chatForecast.value=undefined;chatScreen.value=undefined
 }
 if(n===2){
  scene.value='3D'
  const available=issues.value
  if(available.length&&!available.some(t=>t.startsWith(date(day.value))))day.value=Number(available[0].slice(8,10))
 }
 else if(n!==3)scene.value=CITY_SCENE
 full.value=false;filter.value=0;mode.value=n;model.value=false
 display.threshold=n===1?.12:.35
 if(carry||back)return
 if(n!==3)refresh()
 else {rev++;stop()}
}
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

watch([speed,loop],()=>{if(playing.value)run()})
watch(day,refresh)
watch(product,()=>{head.value=0},{flush:'sync'})
watch(filter,()=>selection.value=undefined)
onMounted(()=>{
 resize()
 window.addEventListener('resize',resize)
 window.addEventListener('keydown',escape)
 if(mode.value===3)return
 if(params.get('view')==='forecast')switchMode(2)
 else refresh()
})
onBeforeUnmount(()=>{ticket++;request?.abort();stop();rev++;window.removeEventListener('resize',resize);window.removeEventListener('keydown',escape)})
const comparison=computed(()=>{
 const c=check.value
 if(!c||!pred.value)return []
 const f=pred.value
 return [
 ['概率',[.2,.35,.5],f.prob,c.obs.count,true],
 ['次数',[2,5,10],f.expected,c.obs.count,false],
 ['强度',[10,30,60],f.strength,c.obs.power,false]
 ].map(([label,cuts,values,truth,isP]:any)=>{
  const bins=(arr:Float64Array)=>[...cuts,Infinity].map((b,i)=>arr.filter((n,j)=>(isP||c.obs.count[j]>0)&&n>=(cuts[i-1]||0)&&n<b).length)
  return {label,cuts,values:bins(values),truth:isP?bins(f.prob.map((p,j)=>c.obs.count[j]?p:-1)):bins(truth)}
 })
})
</script>
<template>
<div id="atlas" :style="{transform:'translate(-50%,-50%) scale('+scale+')'}">
 <div class="mast">
  <div class="identity"><svg viewBox="0 0 54 54"><path d="M26 4A23 23 0 0 0 6 36M28 50a23 23 0 0 0 20-32" fill="none" stroke="currentColor" stroke-width="3.7"/><path d="M36 1 10 30h15l-6 23 26-32H30z" fill="currentColor"/></svg><strong>雷迹</strong><i/>配电网雷电态势感知</div>
  <div class="tabs"><button v-for="(tab,i) in tabs" :class="{active:mode===i}" @click="switchMode(i)"><I :name="['live','history','predict','ask'][i]"/>{{tab}}</button></div>
 <div class="system"><span class="status">{{streaming?(kafkaFlink?'Kafka/Flink 回放':'历史流回放'):predict?'冻结预测':mode===3&&chatScreen==='snapshot'?'锁定快照':'课程数据'}}</span><span class="stamp">{{mode===3?(chatFrame?.slice(0,16).replace('T',' ')||'—'):isReady?stamp:'—'}}</span><button title="数据口径" @click="info=true"><I name="info"/></button></div>
 </div>
 <div v-show="mode===3" class="workspace assistant"><AskDesk local :visible="mode===3" :stamp="stamp" :line="active||picked?.id||cat?.lines[0]?.id||''" :cell="selection?.id??null" :current-frame="mode===3?chatFrame:currentFrame" :screen="chatScreen" :forecast="chatForecast" :live-problem="liveProblem" :live-speed="speed" @live-control="liveControl"/></div>
 <template v-if="mode!==3">
 <div v-if="error||!range" class="blank"><b>{{error||'正在读取历史记录…'}}</b><button v-if="error" @click="refresh">重新加载</button></div>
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
    <div class="seg"><button v-for="(p,i) in products" :class="{on:i===product}" @click="product=i">{{p}}</button></div>
    <label class="row">预报时段<select v-model.number="head" aria-label="预报时段"><option v-for="(o,i) in opts" :value="i">{{o.label}}</option></select></label>
    <div class="row">平滑 σ<input type="range" min="0" max="3" step=".1" v-model.number="display.sigma" aria-label="平滑强度"/>{{display.sigma.toFixed(1)}}</div>
    <div class="row">显示阈值<input type="range" min="0" max="1" step=".01" v-model.number="display.threshold" aria-label="显示阈值"/>{{pct(display.threshold)}}</div>
   </div>
   <div class="tile ranking"><div class="sectionTitle">线路风险排行<small>暴露杆塔 / 基</small></div>
    <div class="rankLegend"><span v-for="i in [3,2,1,0]" :style="{color:colors[i]}">{{levels[i]}} {{riskCounts[i]}}</span></div>
    <button v-for="(l,i) in ranking" @click="chooseLine(l.id)" :class="{current:picked?.id===l.id}"><i :style="{background:colors[l.level]}"/>{{l.id}} <b>{{l.score.toFixed(3)}}</b><span>{{l.exposed}} / {{l.towers.length}}</span></button>
    <p v-if="!pred">{{pending?'正在读取预测…':message||'暂无冻结预测'}}</p>
   </div>
  </div>
  <div class="center" :class="{expanded:full}">
   <Relief v-model:scene="scene" :settings="display" :view="view" :expanded="full" :title="predict?['','落雷概率','条件次数','峰值电流'][metric]+' · 观测叠加':instant&&pred?'概率基线 · 历史观测':'落雷空间分布'" :window="windowLabel" @select="choose" @clear="selection=undefined" @expand="full=!full"/>
   <div class="seg mapMode" v-if="predict"><button v-for="(m,i) in ['概率','次数','强度']" :class="{on:i+1===metric}" @click="metric=i+1">{{m}}</button></div>
   <div class="seg mapMode" v-else-if="!instant"><button v-for="(m,i) in ['全部','正闪','负闪']" :class="{on:[0,1,-1][i]===filter}" @click="filter=[0,1,-1][i]">{{m}}</button></div>
   <div v-if="selection" class="inspect">
    <div class="row"><b>{{selection.group?'聚合落雷 · '+selection.group.count+' 次':selection.line||'格点 '+selection.id}}</b><button title="关闭明细" @click="selection=undefined"><I name="close"/></button></div>
    <div v-if="selection.group" class="groupDetail"><span class="hot">正闪 {{selection.group.positive}}</span>　<span class="cold">负闪 {{selection.group.negative}}</span><br/>最强闪所在格点 {{selection.id}}</div>
    <div v-if="selection.line&&picked">{{levels[picked.level]}}色 · 风险分 {{picked.score.toFixed(4)}}<br>暴露 {{picked.exposed}} / {{picked.towers.length}} 基　{{picked.kv}} kV</div>
    <div v-else>{{Math.floor(selection.id/71)}} 行　{{selection.id%71}} 列　{{predict&&!check?'—':focusEvents.length}} 次落雷</div>
    <div v-if="pred">原始概率 {{pct(pred.prob[selection.id])}}<br/>有雷时 {{pred.expected[selection.id].toFixed(2)}} 次　{{pred.strength[selection.id].toFixed(1)}} kA</div>
    <div v-if="check">目标窗实测 {{check.obs.count[selection.id]}} 次　{{check.obs.count[selection.id]?check.obs.power[selection.id].toFixed(1)+' kA':'—'}}</div>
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
   <div class="tile"><div class="sectionTitle">预测校验<small>原始概率 ≥ {{frame?pct(frame.sourceMeta.threshold):'—'}}</small></div>
    <template v-if="check"><div class="verifyGrid"><div v-for="(x,i) in [check.hit,check.empty,check.miss,pct(check.pod),pct(check.far),pct(check.csi)]"><small>{{['命中','空报','漏报','POD','FAR','CSI'][i]}}</small><b>{{x}}</b></div></div>
    <div class="footNote">同窗实际落雷<span>{{check.obs.active}} 格</span></div></template>
    <p v-else>该时段没有完整输入或目标标签。</p>
   </div>
   <div class="tile comparison"><div class="sectionTitle">分级对照<small>格点数</small></div>
    <div v-for="g in comparison"><div class="row"><b>{{g.label}}</b><small>{{g.label==='概率'?'20 / 35 / 50 %':g.cuts.join(' / ')+(g.label==='强度'?' kA':' 次')}}</small></div>
    <div class="bins"><span>估算</span><b v-for="(n,i) in g.values" :style="{color:colors[i]}">{{n}}</b></div>
    <div class="bins"><span>{{g.label==='概率'?'有雷':'实测'}}</span><b v-for="n in g.truth">{{n}}</b></div></div>
    <button class="more" @click="model=true">模型评估与敏感性分析　↗</button>
   </div>
  </div>
 </div>
 <div v-else class="blank"><b>{{message||'已停止推送，当前观测已清空'}}</b><button v-if="!playing" @click="run">重新连接</button></div>
 <div class="transport tile">
  <div class="datePicker"><I name="calendar"/><select v-model.number="day" aria-label="观测日期"><option v-for="d in days" :value="d">2026 / 06 / {{pad(d)}}</option></select></div>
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
 <div v-if="mode!==3" class="baseBar"><span>10 kV 配电网　 /　 65 × 71 网格　 /　 {{mode===2?'冻结预测 · 同窗核验':'历史观测 · 北京时间'}}</span><span>2026 年 6 月　 ·　 15 分钟 / 帧　　{{predict?frame?.sourceMeta.model_version:isReady?'未入格 '+today.outside[index]+' 次':''}}</span></div>
 <div v-if="info||model" class="scrim" @click.self="info=model=false"><div class="dialog tile">
  <div class="sectionTitle">{{model?'模型评估与敏感性分析':'数据口径与模型边界'}}<button @click="info=model=false" title="关闭"><I name="close"/></button></div>
  <template v-if="model">
   <p>冻结模型 · 测试集终评</p>
   <table v-if="cat?.evaluation?.length" class="evalTable">
    <thead><tr><th v-for="h in ['产品','校准','CSI','POD','FAR','精确率']">{{h}}</th></tr></thead>
    <tbody><tr v-for="row in cat.evaluation"><td v-for="v in row">{{v}}</td></tr></tbody>
   </table>
   <p v-else>未读取到冻结模型评估报告。</p>
   <small>来源　model_training/results/eval_report.md<br>上表为各产品在整个测试段的汇总结果。当前地图使用所选时段的模型导出。</small>
  </template>
  <template v-else>
  <p>观测来自 2026 年 6 月课程 CSV。仅统计入格记录，正负号代表极性，强度取电流绝对值。闪电标记汇总相邻点，颜色对应最强闪的极性，点击可核对其所在格点。明细展示排序前 60 条。</p>
  <p>上海底图展示 16 个区、道路与水系。叠加模式将课程格网按示意中心投影到图上，位置没有上海实测依据。请在 2D 或 3D 核对原始格点和线路。</p>
  <p>实时监测使用历史 SSE 按北京时间回放。历史页地形显示当前 15 分钟的相对密度，颜色与高度仅用于读图。平滑不改动原始数据。</p>
  </template>
  <p>预测来自已训练模型的冻结文件。次数与强度为有雷条件下的预测值。命中、空报和漏报按模型阈值与同窗入格观测核算。显示阈值仅影响热点格和绘图。</p>
  <p>分级按蓝、黄、橙、红四档递增，边界取上档。校验仅对完整预报时段计算，分母为零时显示“—”。线路分数按杆塔均值、电压与历史故障系数聚合，暴露不代表单塔定位。</p>
  <template v-if="pred"><b>线路敏感性　 /　 当前起报</b><div class="scenario row" v-for="s in [{l:'标准口径',top:false,h:1},{l:'前 10 基均值',top:true,h:1},{l:'关闭故障系数',top:false,h:0},{l:'故障系数加倍',top:false,h:2}]"><span>{{s.l}}</span><span>红橙 {{rank(cat!.lines,pred.prob,s.top,.35,s.h).filter(l=>l.level>=2).length}} 条</span></div>
  <p>暴露阈值 20% / 35% / 50% 对应 {{[.2,.35,.5].map(t=>rank(cat!.lines,pred!.prob,false,t).reduce((a,b)=>a+b.exposed,0)).join(' / ')}} 基。</p></template>
 </div></div>
</div>
</template>
