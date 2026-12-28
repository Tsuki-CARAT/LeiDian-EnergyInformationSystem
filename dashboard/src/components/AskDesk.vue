<script setup lang="ts">
import {computed,nextTick,ref,onBeforeUnmount,watch,reactive} from 'vue'
import CitedReply from './CitedReply.vue'
import {present} from '../answer'
import {fetchDetailPage,type PageState} from '../detailPage'
import TraceCharts from './TraceCharts.vue'
import ChatProgress from './ChatProgress.vue'
import FollowUp from './FollowUp.vue'
import {historyNotice,partialLabel,questions,remaining,replyContext,skippedLabels} from '../followUp'
import Icon from '../atlas/Icon.vue'
import {report,saveWord} from '../report'
import {makeSamples,products,readChat,updateTurn,type Capabilities,type Turn,type FollowUpOption} from '../chat'
const props=defineProps<{visible?:boolean;screen?:string;liveSpeed?:number;liveProblem?:string;forecast?:{product:string;head:number;sidecar_sha256:string;frame_time:string};local?:boolean;stamp:string;line:string;cell:number|null;currentFrame:string|null}>()
const emit=defineEmits<{liveControl:[action:string,at:string]}>()
const liveTab=ref(false)
const liveStart=ref(props.stamp.slice(0,16).replace(' ','T'))
const liveStates:Record<string,string>={following:'跟随回放',snapshot:'已锁定本帧',connecting:'等待有效帧',disconnected:'回放连接中断',ended:'回放已结束',stopped:'未连接回放'}
const liveStatus=computed(()=>liveStates[props.screen||'']||'未连接回放')
const onFrame=computed(()=>props.screen==='following'||props.screen==='snapshot')
const liveStamp=computed(()=>onFrame.value&&props.currentFrame?props.currentFrame.slice(0,16).replace('T',' '):'')
const progress=computed(()=>Number(liveStamp.value.slice(11,13))*4+Number(liveStamp.value.slice(14,16))/15+1)
function command(action:string){
 emit('liveControl',action,liveStart.value.replace('T',' '))
}
function viewTab(realtime:boolean){
 if(liveTab.value!==realtime){
  deselect()
  hover.value=-1
  liveTab.value=realtime
 }
}
watch(()=>props.visible,visible=>{
 if(visible&&props.local){
  liveStart.value=props.stamp.slice(0,16).replace(' ','T')
  viewTab(!!props.screen&&props.screen in liveStates)
 }
})

const caps=ref<Capabilities>(),unavailable=ref(false)
const line=ref(props.line),product=ref(products[1].key),stamp=ref(props.stamp.slice(0,16))
const lines=computed(()=>caps.value?.line_ids?.length?caps.value.line_ids:[props.line])
const selection=computed(()=>products.find(p=>p.key===product.value)!)
const ranges=computed(()=>caps.value?.forecast_ranges?.filter(r=>r.product===selection.value.product&&r.head===selection.value.head)||[])
const localTime=(iso:string)=>iso.slice(0,16).replace('T',' ')
const minTime=computed(()=>caps.value?.time?.start.slice(0,16))
const noForecast=computed(()=>caps.value&&!caps.value.is_mock&&!ranges.value.some(r=>stamp.value>=localTime(r.start)&&stamp.value<localTime(r.end_exclusive)))
const mock=computed(()=>caps.value?.is_mock??!props.local)
const observationHours=ref(3)
const extraHours=computed(()=>{
 const range=caps.value?.time
 if(!range||mock.value)return []
 const hours=(Date.parse(range.end_exclusive)-Date.parse(range.start))/3600000
 return [30,36,48,72,96,120,168,336,720].filter(h=>h<=hours)
})
const samples=computed(()=>liveTab.value?[
 ['全域落雷','live','总次数、正负闪及活跃格点','当前帧全域实况落雷怎么样？'],
 ['线路走廊','tower','查询所选线路的落雷情况','当前帧 '+line.value+' 走廊有多少次落雷？'],
 ['热点格点','grid','按入格落雷次数排序','当前帧落雷最多的5个格点是哪些？'],
 ['落雷强度','bolt','对比正闪、负闪的绝对峰值','当前帧正闪和负闪的最大电流分别是多少？'],
 ['逐点明细','sort','事件时间、格点、极性及电流','当前帧全域落雷明细，按时间顺序列出前10条。'],
 ['走廊明细','layers','按绝对电流从大到小排列','当前帧 '+line.value+' 走廊落雷明细，按强度列出前10条。']
]:makeSamples(line.value,stamp.value,selection.value.text,observationHours.value))
const input=ref(''),selected=ref(-1),dirty=ref(false),regen=ref(false),choice=ref(-1),hover=ref(-1)
const area=ref<HTMLTextAreaElement>(),scroll=ref<HTMLElement>()
type ChatSession={id:string;title:string;updatedAt:number;turns:Turn[]}
const sessionKey='lightning-ask-sessions-v1'
const storageWarning=ref('')
let savedHistory:string|null=null
function loadSessions():ChatSession[]{
 try{
  const raw=localStorage.getItem(sessionKey)
  const parsed=JSON.parse(raw??'[]')
  if(!Array.isArray(parsed))throw Error()
  const records:ChatSession[]=parsed.filter(s=>s&&typeof s.id==='string'&&typeof s.title==='string'&&Array.isArray(s.turns)&&s.turns.length)
  for(const session of records){
   for(const turn of session.turns){
    if(!turn.reply&&!turn.error){
     turn.error='上次研判中断，请重新发送问题。'
     turn.active=undefined
    }
   }
  }
  savedHistory=raw
  return records.sort((a,b)=>b.updatedAt-a.updatedAt)
 }catch{
  storageWarning.value='无法读取本机历史，请检查浏览器的网站存储权限。'
  return []
 }
}
const sessions=ref<ChatSession[]>(loadSessions())
const activeId=ref(sessions.value[0]?.id||'')
const activeSession=computed(()=>sessions.value.find(s=>s.id===activeId.value))
const turns=computed(()=>activeSession.value?.turns??[])
const sidebarOpen=ref(false),pendingDelete=ref(''),busy=ref(false),copied=ref(-1),copyError=ref(false)
const sortedSessions=computed(()=>[...sessions.value].sort((a,b)=>b.updatedAt-a.updatedAt))
function persistSessions(records:ChatSession[]){
 try{
  // A stale tab must not bring back a conversation deleted in another tab.
  if(localStorage.getItem(sessionKey)!==savedHistory){
   storageWarning.value='其他页面已更改历史，本次更改未保存。请复制需要保留的内容后刷新。'
   return false
  }
  const raw=JSON.stringify(records)
  localStorage.setItem(sessionKey,raw)
  savedHistory=raw
  storageWarning.value=''
  return true
 }catch{
  storageWarning.value='历史更改未保存，请检查浏览器的网站存储权限或可用空间。'
  return false
 }
}
function toggleSidebar(){
 pendingDelete.value=''
 sidebarOpen.value=!sidebarOpen.value
}
function openSession(id:string){
 pendingDelete.value=''
 if(busy.value||id===activeId.value)return
 activeId.value=id
 copied.value=-1
 clear()
 bottom()
}
function deleteSession(id:string){
 if(pendingDelete.value!==id||busy.value&&id===activeId.value)return
 const remaining=sessions.value.filter(s=>s.id!==id)
 if(!persistSessions(remaining))return
 sessions.value=remaining
 pendingDelete.value=''
 if(activeId.value===id){
  activeId.value=''
  copied.value=-1
  deselect()
  focus()
 }
}
const latest=computed(()=>turns.value.findLast(t=>t.reply))
const context=computed(()=>{
 const last=latest.value
 if(!last?.skipped&&!last?.cancelled)return last?.reply?.context??{}
 // Only a completed answer is safe to resume after ending a clarification chain.
 const lastAnswer=turns.value.findLast(t=>t.reply?.outcome==='answered'||t.reply?.outcome==='partial')
 return lastAnswer?.reply?.context??{}
})
const pendingTurn=computed(()=>{
 const last=turns.value.at(-1)
 if(busy.value||last?.skipped||last?.cancelled||last?.reply?.outcome!=='clarify'||!last.reply.clarification)return
 return last
})
const card=ref<InstanceType<typeof FollowUp>>()
const totalQuestions=computed(()=>pendingTurn.value?.questionCount||(pendingTurn.value?questions(pendingTurn.value.reply!).length:0))
const current=computed(()=>pendingTurn.value&&remaining(pendingTurn.value)[0])
const pending=computed(()=>{
 const reply=pendingTurn.value?.reply,item=current.value
 if(!reply||!item)return
 return {...reply,clarification:{...reply.clarification,...item,missing:[item.key]}}
})
// Drafts stay in this tab and belong to one question, never to the main composer.
const drafts=reactive(new WeakMap<Turn,Record<string,string>>())
const cardDraft=computed({
 get:()=>pendingTurn.value&&current.value?drafts.get(pendingTurn.value)?.[current.value.key]??'':'',
 set:(value:string)=>{
  const turn=pendingTurn.value,item=current.value
  if(turn&&item)drafts.set(turn,{...drafts.get(turn),[item.key]:value})
 }
})
function changeQuestion(action:'skip'|'cancel'|'resume'){
 const turn=turns.value.at(-1)
 if(!turn?.reply?.clarification||busy.value||turn.cancelled)return
 if(action==='resume'){
  turn.skipped=false
  turn.omitted=[]
  turn.questionCount=undefined
 }else if(action==='cancel'){
  turn.cancelled=true
  drafts.delete(turn)
 }else{
  if(!current.value)return
  turn.omitted=[...(turn.omitted??[]),current.value.key]
  turn.skipped=!remaining(turn).length
 }
 activeSession.value!.updatedAt=Date.now()
 persistSessions(sessions.value)
 if(!pending.value)focus()
 else nextTick(()=>card.value?.focusQuestion())
 bottom()
}
function chooseAnswer(option:FollowUpOption){
 if(!pending.value)return
 send(option.value,option.label+(option.detail?' · '+option.detail:''))
}
function queryConfirmed(){
 const turn=turns.value.at(-1)
 if(turn&&!busy.value&&partialLabel(turn))send('重新查询实况落雷',partialLabel(turn),true)
}
const pages=reactive(new WeakMap<Turn,PageState>())
async function flipPage(t:Turn,step:number){
 const current=pages.get(t)
 if(current?.loading)return
 const detail=current?.detail
 const page=(detail??t.trace[0].result.data.detail).page+step
 pages.set(t,{detail,loading:true})
 try{
  const next=await fetchDetailPage(t,page)
  pages.set(t,{detail:next,loading:false})
  if(turns.value[copied.value]===t)copied.value=-1
 }catch{
  pages.set(t,{detail,loading:false,error:'未能加载该页，已保留当前明细。请重试。'})
 }
}
const answers=computed(()=>turns.value.map(t=>{
 const state=pages.get(t)
 const view=present(t,state?.detail)
 const citations=Object.assign({},...t.trace.map(step=>{
  const data=step.result.data||{}
  return data.citations??data.cards??{}
 }))
 const used=[...new Set(Array.from(view.body.matchAll(/\[([EKM]\d+)\]/g),m=>m[1]))].filter(k=>citations[k])
 const refs=used.map(k=>'['+k+'] '+citations[k].title+'　'+citations[k].detail+'　'+citations[k].sources.join('、')).join('\n')
 return {...view,state,citations,copy:view.copy+(refs?'\n\n引用说明\n'+refs:'')}
}))
const template=computed(()=>samples.value[selected.value]?.[3])
watch(()=>props.forecast,f=>{
 if(f)product.value=products.find(p=>p.product===f.product&&p.head===f.head)?.key||product.value
},{immediate:true})
let controller:AbortController|undefined
const settings=new AbortController()
watch(()=>props.visible,async visible=>{
 if(!visible||caps.value)return
 unavailable.value=false
 try{
  const response=await fetch(props.local?'/api/dashboard/catalog':'/api/capabilities',{signal:settings.signal})
  const body=await response.json()
  if(!body.ok||(props.local&&body.data?.is_mock!==false)||!body.data.line_ids?.length)throw Error()
  caps.value=body.data
  if(!lines.value.includes(line.value))line.value=lines.value.includes('FDR-05')?'FDR-05':lines.value[0]
  const available=caps.value!.forecast_ranges||[]
  if(available.length&&!ranges.value.length){
   const first=available[0]
   product.value=products.find(p=>p.product===first.product&&p.head===first.head)?.key||product.value
  }
  const start=localTime(body.data.time.start)
  // Joint analysis uses the selected observation window preceding the issue time.
  const earliest=new Date(Date.parse(start.replace(' ','T')+'Z')+observationHours.value*3600000).toISOString().slice(0,16).replace('T',' ')
  if(props.local&&stamp.value>=start&&stamp.value<localTime(body.data.time.end_exclusive))return
  if(ranges.value.length&&(noForecast.value||stamp.value<earliest)){
   const range=ranges.value.find(r=>localTime(r.end_exclusive)>earliest)||ranges.value[0]
   stamp.value=localTime(range.start)<earliest&&localTime(range.end_exclusive)>earliest?earliest:localTime(range.start)
  }else if(stamp.value<earliest||stamp.value>=localTime(body.data.time.end_exclusive)){
   const sameClock=start.slice(0,11)+stamp.value.slice(11)
   stamp.value=sameClock>=earliest&&sameClock<localTime(body.data.time.end_exclusive)?sameClock:earliest
  }
  unavailable.value=false
 }catch{unavailable.value=true}
},{immediate:true})
watch(()=>props.line,value=>{if(!caps.value||lines.value.includes(value))line.value=value})
watch(()=>props.stamp,value=>{
 if(props.visible&&onFrame.value)return
 const time=value.slice(0,16),window=caps.value?.time
 if(!window||time>=localTime(window.start)&&time<localTime(window.end_exclusive))stamp.value=time
})
watch([line,product,stamp,observationHours,()=>props.cell],()=>{
 if(!template.value||samples.value[selected.value]?.[0]==='复合提问')return
 if(dirty.value)regen.value=true
 else input.value=template.value
})
watch(input,async()=>{
 await nextTick()
 const el=area.value
 if(el){el.style.height='auto';el.style.height=Math.min(170,Math.max(52,el.scrollHeight+2))+'px'}
})
async function focus(){
 await nextTick()
 area.value?.focus()
 area.value?.setSelectionRange(input.value.length,input.value.length)
}
function deselect(){
 selected.value=choice.value=-1
 dirty.value=!!input.value
 regen.value=false
}
function clear(){
 input.value=''
 deselect()
 focus()
}
function fill(i:number,append=false){
 input.value=(append?input.value+'\n':'')+samples.value[i][3]
 selected.value=i
 choice.value=hover.value=-1
 dirty.value=append
 regen.value=false
 focus()
}
function choose(i:number){
 if(input.value.trim()&&dirty.value)choice.value=i
 else fill(i)
}
function edit(){
 dirty.value=true
 if(!input.value)deselect()
}
function escape(){
 if(choice.value>=0){choice.value=-1;focus()}
 else if(card.value?.writing)card.value.collapse()
 else if(pending.value)changeQuestion('cancel')
 else deselect()
}
watch(()=>props.visible,visible=>{
 if(visible)bottom()
 else pendingDelete.value=''
},{immediate:true})
function bottom(){
 nextTick(()=>{
  const pane=scroll.value
  if(!pane)return
  const last=pane.querySelector<HTMLElement>('.turn:last-child')
  pane.scrollTop=busy.value?pane.scrollHeight:Math.max(0,(last?.offsetTop||0)-12)
 })
}
async function send(value?:string,label?:string,confirmedOnly=false){
 const query=value??input.value.trim()
 if((props.local&&!caps.value)||busy.value||!query||query.length>500||choice.value>=0)return
 if(value===undefined&&card.value?.writing)return
 const prior=confirmedOnly?turns.value.at(-1):pendingTurn.value
 // Capture a single event-time cursor before awaiting any network I/O.
 const useReplay=liveTab.value||/实时|现在回放/.test(query)
 const f=useReplay?undefined:props.forecast
 const missing=props.local&&useReplay&&!onFrame.value&&!liveStates[props.screen||'']
 const payload={message:query,screen:missing?'stopped':props.screen,context:prior?replyContext(prior,confirmedOnly):context.value,current_frame:missing?null:f?.frame_time??props.currentFrame,
  replay:f?{product:f.product,head:f.head,sidecar_sha256:f.sidecar_sha256,line_id:props.screen?undefined:line.value||undefined}:undefined}
 const turn=reactive<Turn>({query:label??query,phase:'connecting',context:{},plan:[],trace:[],elapsed:0})
 pendingDelete.value=''
 if(!activeSession.value){
  const id=globalThis.crypto?.randomUUID?.()||`${Date.now()}-${Math.random().toString(36).slice(2)}`
  const text=query.replace(/\s+/g,' ')
  sessions.value.unshift({id,title:text.slice(0,32)+(text.length>32?'…':''),updatedAt:Date.now(),turns:[]})
  activeId.value=id
 }
 const session=activeSession.value!
 session.updatedAt=Date.now()
 session.turns.push(turn)
 persistSessions(sessions.value)
 busy.value=true
 if(value===undefined)clear()
 bottom()
 controller=new AbortController()
 const start=performance.now()
 const tick=window.setInterval(()=>{turn.elapsed=performance.now()-start},100)
 const timeout=window.setTimeout(()=>controller?.abort(),180000)
 try{
  const response=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json',Accept:'application/x-ndjson'},signal:controller.signal,body:JSON.stringify(payload)})
  await readChat(response,event=>{
   const pane=scroll.value
   const follow=pane&&pane.scrollHeight-pane.scrollTop-pane.clientHeight<60
   if(event.type==='final')turn.elapsed=performance.now()-start
   updateTurn(turn,event,mock.value)
   if(event.type==='final'&&prior){
    drafts.delete(prior)
    if(!confirmedOnly&&turn.reply?.outcome==='clarify'&&turn.reply.clarification){
     // Re-evaluation may still report required fields skipped on earlier cards.
     // Do not ask them again or silently substitute defaults.
     const fields=turn.reply.clarification.missing??[]
     turn.omitted=prior.omitted?.filter(key=>fields.includes(key))
     const before=questions(prior.reply!),after=questions(turn.reply)
     if(after.length<before.length&&after.every(q=>before.some(old=>old.key===q.key))){
      turn.questionCount=prior.questionCount||before.length
     }
     if(turn.omitted?.length&&!remaining(turn).length)turn.skipped=true
    }
   }
   if(follow)bottom()
  })
 }catch(e){
  turn.error=controller.signal.aborted?'等待超时，请检查问答服务。':e instanceof Error&&!(e instanceof TypeError||e instanceof SyntaxError)?e.message:'问答服务不可用，请检查本机网关。'
  turn.elapsed=performance.now()-start
 }finally{
  clearInterval(tick)
  clearTimeout(timeout)
  busy.value=false
  session.updatedAt=Date.now()
  persistSessions(sessions.value)
  bottom()
 }
}
async function copy(i:number){
 try{await navigator.clipboard.writeText(answers.value[i].copy);copyError.value=false}
 catch{copyError.value=true}
 copied.value=i
}
function reuse(text:string){
 if(input.value)return
 input.value=text
 deselect()
 focus()
}
function sources(t:Turn){
 return [...new Set([...(t.reply?.sources||[]),...t.trace.flatMap(s=>s.result.sources||[])])]
}
const downloads=reactive(new Map<Turn,string>())
async function download(t:Turn){
 const data=report(t)
 if(!data||downloads.get(t)==='pending')return
 downloads.set(t,'pending')
 try{
  const step=t.trace.find(s=>s.tool==='build_report')
  await saveWord(data,step?.args?.top_n)
  downloads.delete(t)
 }catch(e){
  downloads.set(t,e instanceof Error&&!(e instanceof TypeError)?e.message:'无法连接本机导出服务，请稍后重试。')
 }
}
onBeforeUnmount(()=>{controller?.abort();settings.abort()})
</script>
<template>
<aside class="box prompts" @keydown.esc="escape">
 <div v-if="local" class="query-tabs" aria-label="问题分类">
  <button :aria-pressed="!liveTab" @click="viewTab(false)">常用问题</button>
  <button :aria-pressed="liveTab" @click="viewTab(true)"><Icon name="live"/>实时查询</button>
 </div>
 <div v-else class="top"><h2>常用问题</h2><small>点击填入输入框</small></div>
 <section v-if="liveTab" class="live-panel" :class="{received:liveStamp}">
  <div class="live-state"><b role="status"><i/>{{liveStatus}}</b><small>历史 SSE · 北京时间</small></div>
  <template v-if="liveStamp">
   <div class="live-clock"><strong>{{liveStamp}}</strong><span>{{progress}} / 96 帧</span></div>
   <progress aria-label="当前回放进度" :value="progress" max="96"/>
   <div class="live-controls">
    <button class="live-main" @click="command(screen==='snapshot'?'resume':'lock')">{{screen==='snapshot'?'继续回放':'锁定本帧'}}</button>
    <button @click="command('stop')">停止</button>
   </div>
   <small>{{screen==='snapshot'?'保持本帧，可连续追问同一时段。':(liveSpeed||1)+'× 播放 · 发送时取当前 15 分钟帧。'}}</small>
  </template>
  <template v-else-if="screen==='connecting'">
   <small>正在等待本地观测数据…</small>
   <button @click="command('stop')">取消连接</button>
  </template>
  <template v-else>
   <small>选择回放起点，每帧为 15 分钟。</small>
   <input v-model="liveStart" aria-label="实时回放起点" type="datetime-local" min="2026-06-01T00:00" max="2026-06-30T23:45" step="900"/>
   <button class="live-main" @click="command('start')">{{screen==='disconnected'?'重新连接':'开始回放'}}</button>
  </template>
  <small v-if="liveProblem" class="warning" role="alert">{{liveProblem}}</small>
 </section>
 <label>线路<select v-model="line"><option v-for="l in lines" :key="l">{{l}}</option></select></label>
 <template v-if="!liveTab">
 <label>产品<select v-model="product" :title="product">
  <option v-for="p in products" :key="p.key" :value="p.key" :title="p.key">{{p.label}}</option>
 </select></label>
 <label>实况<select v-model.number="observationHours" aria-label="实况统计时长" title="历史落雷从所选时刻向后统计，联合研判和预警报告向前回看">
  <option v-for="h in 24" :key="h" :value="h">{{h}} 小时</option>
  <option v-for="h in extraHours" :key="h" :value="h">{{h%24?h+' 小时':h/24+' 天'}}</option>
 </select></label>
 <label>起报<input type="datetime-local" step="900" :min="minTime" :value="stamp.replace(' ','T')" @change="e=>{const v=(e.target as HTMLInputElement).value;if(v)stamp=localTime(v)}"/></label>
 <small v-if="noForecast" class="warning">该时段未查到预测数据。{{ranges.length?'可选起报时间从 '+localTime(ranges[0].start)+' 开始。':''}}</small>
 </template>
 <div class="cards">
  <template v-for="([label,icon,description,q],i) in samples" :key="label">
   <h4 v-if="liveTab&&i===0">实时问答 · 点击填入</h4>
   <h4 v-else-if="!liveTab&&(i===0||i===4)">{{i===0?'智能研判':'辅助决策'}}</h4>
  <button :aria-pressed="selected===i" :aria-label="label+'，点击填入输入框。'+q" @click="choose(i)" @mouseenter="hover=i" @mouseleave="hover=-1" @focus="hover=i" @blur="hover=-1">
   <Icon :name="icon"/><div><strong>{{label}}</strong><small>{{description}}</small></div><span aria-hidden="true">↗</span>
   </button>
  </template>
 </div>
 <div v-if="hover>=0" class="preview" role="tooltip"><b>点击填入输入框</b>{{samples[hover][3]}}</div>
</aside>
<div class="chat-layout" :class="{'sidebar-closed':!sidebarOpen}">
<article class="box chat" @keydown.esc="escape">
 <div class="top">
  <h2>雷电智能问答</h2><span class="chip">{{unavailable?'网关未连接':caps?(mock?'模拟数据':'本地教学数据'):'智能研判'}}</span>
  <button class="minor" :disabled="busy" @click="activeId?openSession(''):clear()">＋ 新对话</button>
  <button class="sidebar-toggle" :aria-label="sidebarOpen?'收起历史对话':'展开历史对话'" :aria-expanded="sidebarOpen" :title="sidebarOpen?'收起历史对话':'展开历史对话'" @click="toggleSidebar">
   <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2.5" y="3.5" width="19" height="17" rx="4"/><path d="M15.5 4v16"/></svg>
  </button>
 </div>
 <div class="history" ref="scroll" :key="activeId">
  <div v-if="!turns.length" class="empty">
   <svg viewBox="0 0 120 120" fill="none" stroke="currentColor"><circle cx="60" cy="60" r="51" stroke-dasharray="2 5"/><circle cx="60" cy="60" r="40" stroke-width="2"/><path fill="currentColor" d="M70 26 38 65H56L50 94 83 53H64Z"/></svg>
   <h3>{{liveTab?'想查看当前帧的哪些观测？':'想了解哪条线路的雷电风险？'}}</h3>
   <p>{{liveTab&&!liveStamp?'先在左侧开始回放，收到观测帧后再发送问题。':'选择左侧模板或下方示例，编辑问题后发送。'}}</p>
   <button v-for="([label,,,q],i) in samples.slice(0,3)" :key="label" @click="choose(i)" title="点击填入输入框">{{q}}<span>↗</span></button>
  </div>
  <section class="turn" v-for="(t,i) in turns" :key="i">
   <div class="user">{{t.query}}</div>
   <div v-if="t.reply?.outcome==='clarify'&&t.reply.clarification" class="clarify-history">
    <template v-if="i===turns.length-1&&pending"><i/>等待你确认查询条件</template>
    <template v-else>
     <span role="status">{{historyNotice(t)}}</span>
     <template v-if="t.skipped&&!t.cancelled&&i===turns.length-1&&!busy">
      <button @click="changeQuestion('resume')">重新补充</button>
      <button v-if="partialLabel(t)" class="partial" @click="queryConfirmed">{{partialLabel(t)}}</button>
     </template>
    </template>
   </div>
   <div v-else class="answer" :class="{active:i===turns.length-1}">
    <ChatProgress :turn="t"/>
    <template v-if="t.reply">
     <TraceCharts v-if="!t.trace.some(s=>s.result.data?.detail||s.result.data?.only_sign)&&!(t.reply.replay_note&&t.trace.length===1&&t.trace[0].tool==='query_lightning'&&t.trace[0].result.data?.frames?.length===1)" :steps="t.trace"/>
     <div :class="{'paged-detail':answers[i].pager,'strike-detail':t.trace[0]?.result.data?.detail}">
      <CitedReply :body="answers[i].body" :citations="answers[i].citations"/>
      <div v-if="answers[i].pager" role="group" class="detail-nav" aria-label="落雷明细分页" :aria-busy="answers[i].state?.loading">
       <button type="button" :disabled="answers[i].state?.loading||answers[i].pager!.page<=1" @click="flipPage(t,-1)">上一页</button>
       <span aria-live="polite">{{answers[i].state?.loading?'加载中…':'第 '+answers[i].pager!.page+' / '+answers[i].pager!.pages+' 页'}}</span>
       <button type="button" :disabled="answers[i].state?.loading||answers[i].pager!.page>=answers[i].pager!.pages" @click="flipPage(t,1)">下一页</button>
      </div>
      <div v-if="answers[i].state?.error" class="storage-warning" role="alert">{{answers[i].state?.error}}</div>
     </div>
     <aside v-if="answers[i].notes.length" class="answer-notes" aria-label="备注">
      <strong>备注</strong>
      <ul><li v-for="note in answers[i].notes" :key="note">{{note}}</li></ul>
     </aside>
     <template v-if="report(t)">
      <button class="primary word-download" :disabled="downloads.get(t)==='pending'" @click="download(t)">
       <Icon name="download"/>{{downloads.get(t)==='pending'?'正在生成 Word…':'下载 Word 报告'}}
      </button>
      <small v-if="downloads.get(t)&&downloads.get(t)!=='pending'" role="alert" class="storage-warning">{{downloads.get(t)}}</small>
     </template>
    </template>
    <button v-if="t.error" :disabled="!!input" @click="reuse(t.query)">重新填入问题</button>
    <div v-if="t.reply||t.error" class="actions">
     <details><summary>数据来源</summary>
      <div v-if="report(t)?.references?.length" class="report-references">
       <section v-for="[label,hint,paths] of report(t)?.references" :key="label">
        <strong>{{label}}</strong>　{{hint}}
        <code v-for="path in paths" :key="path">{{path}}</code>
       </section>
      </div>
      <div v-else>{{sources(t).join(' · ')||'本轮未返回数据来源'}}</div>
      <div v-for="version in answers[i].versions" :key="version">{{version}}</div>
     </details>
     <button v-if="t.reply" @click="copy(i)">{{copied===i?(copyError?'复制失败，请手动选择':'已复制'):'复制'}}</button>
    </div>
   </div>
  </section>
 </div>
 <div class="compose">
  <div v-if="storageWarning" class="storage-warning" role="alert">{{storageWarning}}</div>
  <div v-if="choice>=0" class="decision" role="dialog" aria-label="输入框中已有正在编辑的问题">
   输入框中已有正在编辑的问题
   <button @click="fill(choice)">替换当前内容</button>
   <button :disabled="input.length+1+samples[choice][3].length>500" @click="fill(choice,true)">追加问题</button>
   <button @click="escape">取消</button>
  </div>
  <div v-else-if="regen" class="decision">参数已更新，是否重新生成问题？
   <button @click="fill(selected)">使用新参数重新生成</button><button @click="regen=false">保留编辑内容</button>
  </div>
  <FollowUp ref="card" v-if="pending&&pendingTurn&&current&&choice<0&&!regen" :key="[activeId,turns.length,current.key].join(':')"
   :reply="pending" :stamp="stamp" :line="line" :disabled="!!(local&&!caps)" v-model:draft="cardDraft"
   :index="totalQuestions-remaining(pendingTurn).length+1" :total="totalQuestions" :skipped="skippedLabels(pendingTurn)"
   @choose="chooseAnswer" @skip="changeQuestion('skip')" @cancel="changeQuestion('cancel')"/>
  <div v-else class="top">
   <small role="status">{{selected>=0?'已填入'+samples[selected][0]+'模板'+(dirty?' · 已编辑':''):turns.length?'':'可直接提问，或点击左侧模板'}}</small>
   <small>Enter 发送　Shift + Enter 换行　Esc 取消模板</small>
  </div>
  <form @submit.prevent="send()">
   <textarea v-model="input" ref="area" maxlength="500" rows="1" aria-label="问题" :readonly="card?.writing" :placeholder="card?.writing?'正在上方卡片中回复，按 Esc 收起输入框':pending?.clarification?.hint||(pending?'直接输入补充内容…':'请输入您的问题…')" @input="edit" @keydown.enter="e=>{if(!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();send()}}"/>
   <small v-if="input">{{input.length}} / 500</small>
   <button type="button" :disabled="!input||card?.writing" @click="clear">清空</button>
   <button class="primary" :disabled="(local&&!caps)||busy||!input.trim()||choice>=0||card?.writing">{{busy?'研判中…':pending?'回复 ↑':'发送 ↑'}}</button>
  </form>
 </div>
</article>
<aside v-if="sidebarOpen" class="box session-sidebar" aria-label="历史对话" @keydown.esc="pendingDelete?pendingDelete='':toggleSidebar()">
 <div class="session-heading"><h2>历史对话</h2><span>{{sessions.length}}</span></div>
 <div v-if="!sessions.length" class="session-empty">发送第一个问题后，对话会保存在当前浏览器中。</div>
 <div v-else class="session-list">
  <div v-for="session in sortedSessions" :key="session.id" class="session-row" :class="{active:session.id===activeId}">
   <button class="session-item" :title="session.turns[0].query" :disabled="busy" :aria-current="session.id===activeId?'page':undefined" @click="openSession(session.id)">
    <span class="session-title">{{session.title}}</span>
    <small>{{new Date(session.updatedAt).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})}} · {{session.turns.length}} 轮</small>
   </button>
   <button class="session-delete" :aria-label="'删除对话 '+session.title" :disabled="busy&&activeId===session.id" :aria-expanded="pendingDelete===session.id" title="删除对话" @click="pendingDelete=pendingDelete===session.id?'':session.id">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M5 6l1 14q0 1 1 1h10q1 0 1-1l1-14M10 10v7m4-7v7"/></svg>
   </button>
   <div v-if="pendingDelete===session.id" class="delete-confirm" role="group" aria-label="确认删除对话">
    <span>删除整段对话？删除后无法恢复。</span>
    <button @click="pendingDelete=''">取消</button>
    <button class="confirm-delete" @click="deleteSession(session.id)">确认删除</button>
   </div>
  </div>
 </div>
</aside>
</div>
</template>
<style scoped>
.prompts{position:relative;padding:22px;gap:11px}
.prompts .top{justify-content:space-between;margin-bottom:6px}
.prompts label{display:grid;grid-template-columns:48px minmax(0,1fr);align-items:center;font-size:17px;color:#afc7dc}
.prompts input,.prompts select{height:43px;padding:7px 11px;font:inherit;color:#e1effe;background:#10263d;border:1px solid #2b4863;border-radius:8px;color-scheme:dark}
.prompts .warning{color:#ffd17a}
.query-tabs,.live-controls,.detail-nav,.live-state,.live-clock{display:flex;align-items:center;gap:10px}
.query-tabs{background:#081c30;padding:5px;border:1px solid #24445c;border-radius:12px;gap:5px}
#atlas .query-tabs button,#atlas .live-panel button,#atlas .detail-nav button{color:#b8d3eb;display:flex;align-items:center;justify-content:center;gap:7px;flex:1;font-size:17px;border-radius:8px;padding:10px;border:1px solid transparent}
#atlas .query-tabs button[aria-pressed=true],#atlas .live-panel button.live-main{background:#16454d;color:#67f3e4;border-color:#25726f}
#atlas .live-panel button:not(.live-main),#atlas .detail-nav button{border-color:#31546d}
#atlas .query-tabs button:hover,#atlas .live-panel button:hover,#atlas .detail-nav button:enabled:hover{border-color:var(--cyan)}
#atlas .detail-nav button{flex:none;padding:6px 15px}
.strike-detail .reply :deep(td),.strike-detail .reply :deep(th){padding-block:7px}
.strike-detail .reply :deep(td:nth-child(2)){white-space:nowrap}
.paged-detail .reply{margin-bottom:0}
.paged-detail .reply :deep(table){margin-bottom:0;border-radius:9px 9px 0 0}
.detail-nav{font-size:15px;color:#a9cbe0;justify-content:flex-end;padding:8px 12px;background:#0c2138;border:1px solid #315271;border-top:0;border-radius:0 0 9px 9px}
.detail-nav span{min-width:6em;text-align:center;font-variant-numeric:tabular-nums}
.detail-nav button:disabled{opacity:.45}
.live-panel{border-radius:12px;border:1px solid #2e5069;padding:14px 15px;display:grid;grid-template-columns:minmax(0,1fr);gap:11px;background:#0b2136}
.live-panel.received{background:linear-gradient(130deg,#0d323d,#0e2538);border-color:#24555e}
.live-panel small{font-size:15px;color:#aac5da}
.live-state,.live-clock{justify-content:space-between;gap:5px;font-size:16px}
.live-state b{color:#ffd088;display:flex;align-items:center;gap:8px}
.live-state i{height:8px;width:8px;border-radius:50%;background:currentColor}
.received .live-state b{color:#55e9d9}
.live-clock strong{font-size:21px;font-variant-numeric:tabular-nums}
.live-clock span{font-size:15px;color:#acd2de}
.live-panel progress{display:block;width:100%;height:5px;accent-color:#4be1d2}
.live-panel progress::-webkit-progress-bar{background:#26475d;border-radius:6px}
.live-panel progress::-webkit-progress-value{background:#4be1d2;border-radius:6px}
.live-panel input{width:100%;min-width:0}
.query-tabs .ico{width:20px;height:20px}
.cards{min-height:0;overflow:auto;scrollbar-width:thin;scrollbar-color:#33536f transparent;padding-right:4px}
.cards h4{display:flex;align-items:center;gap:12px;font-size:15px;letter-spacing:2px;color:#89aac7;margin:12px 0}
.cards h4:after{content:'';height:1px;background:#29435e;flex:1}
.cards button{display:grid;grid-template-columns:28px minmax(0,1fr) 14px;align-items:center;gap:10px;width:100%;min-height:72px;height:auto;border-radius:10px;background:#10283f;border:1px solid #24405a;padding:10px 12px;margin:0 0 8px;text-align:left}
.cards button>div{min-width:0;line-height:1.3}
.cards button strong{display:block;font-size:16px;font-weight:650;white-space:nowrap}
.cards button small{display:-webkit-box;overflow:hidden;-webkit-box-orient:vertical;-webkit-line-clamp:2;margin-top:3px;font-size:12px;line-height:1.35;color:#9fb8cd}
.cards button>span{align-self:center;justify-self:end;color:#83a9c6;font-size:15px}
.cards .ico{width:24px;height:24px;color:#88bcdf;margin:0 2px}
.prompts .cards button:hover,.prompts .cards button[aria-pressed=true],#atlas .prompts .cards button:is(:hover,[aria-pressed=true]){border-color:var(--cyan);background:#123b50;color:#efffff}
.cards button:is(:hover,[aria-pressed=true]) .ico{color:var(--cyan)}
.preview{position:absolute;left:calc(100% + 12px);bottom:100px;z-index:4;width:405px;border:1px solid #407695;padding:18px;background:#102b42;box-shadow:0 10px 30px #0006;border-radius:12px;line-height:1.6;pointer-events:none}
.preview b{display:block;font-size:16px;color:var(--cyan);margin-bottom:5px}
.chat-layout{display:grid;grid-template-columns:minmax(0,1fr) 324px;grid-template-rows:minmax(0,1fr);gap:18px;min-width:0;min-height:0}
.chat-layout.sidebar-closed{grid-template-columns:minmax(0,1fr)}
.chat{min-width:0;grid-template-columns:minmax(0,1fr)}
.chat .top{gap:12px}
.chat .top .sidebar-toggle,#atlas .chat .sidebar-toggle{margin-left:0;width:46px;height:46px;display:grid;place-items:center;padding:0;border:1px solid #305577;border-radius:9px;color:#b9d7eb}
.chat .top .sidebar-toggle:is(:hover,[aria-expanded=true]){background:#123b50;color:var(--cyan);border-color:var(--cyan)}
.sidebar-toggle svg,.session-delete svg{width:24px;height:24px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.session-sidebar{min-width:0;padding:20px 14px;gap:14px;background:linear-gradient(180deg,#0d223a,#091828)}
.session-heading{display:flex;align-items:center;justify-content:space-between;padding:0 8px 16px;height:56px;flex:none;border-bottom:1px solid var(--edge)}
.session-heading span{font-size:16px;color:#9fbfd6;background:#15334d;padding:3px 10px;border-radius:12px}
.session-empty{padding:14px 8px;color:#9dbbd3;font-size:17px;line-height:1.7}
.session-list{overflow:auto;scrollbar-width:thin;scrollbar-color:#33536f transparent}
.session-row{display:grid;grid-template-columns:minmax(0,1fr) 42px;align-items:center;gap:2px;padding:4px 6px;margin-bottom:8px;border:1px solid transparent;border-radius:10px}
.session-row:hover,.session-row:focus-within,.session-row.active{background:#112e49;border-color:#285072}
.session-row.active{box-shadow:inset 3px 0 var(--cyan)}
.session-item,#atlas .session-item{display:flex;flex-direction:column;align-items:flex-start;gap:7px;padding:9px 8px;text-align:left;color:#daebfa;min-width:0;border-radius:7px}
.session-item:hover,#atlas .session-item:hover{background:transparent;color:var(--cyan)}
.session-title{width:100%;overflow:hidden;text-overflow:ellipsis;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow-wrap:anywhere;line-height:1.5;font-size:18px}
.session-item small,#atlas .session-item small{font-size:15px;color:#95b1c9}
.session-delete,#atlas .session-delete{display:grid;place-items:center;color:#94b2cb;border-radius:8px;padding:10px}
.session-delete svg{width:21px;height:21px}
.session-delete:is(:hover,[aria-expanded=true]),#atlas .session-delete:is(:hover,[aria-expanded=true]){color:#ffaaa5;background:#482b38}
.delete-confirm{grid-column:1/-1;padding:10px 6px 6px;border-top:1px solid #36506a;text-align:right;font-size:16px}
.delete-confirm span{display:block;text-align:left;margin-bottom:8px;color:#ffd1c8}
.delete-confirm button,#atlas .delete-confirm button{border-radius:7px;padding:7px 12px;margin-left:8px;background:#24435e}
.delete-confirm .confirm-delete,#atlas .delete-confirm .confirm-delete{background:#9b3544;color:white}
.delete-confirm button:hover{filter:brightness(1.2)}
.storage-warning{padding-top:8px;font-size:16px;color:#ffd17a}
.clarify-history{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:12px 0 16px;font-size:17px;color:#a4c6dd;line-height:1.6}
.clarify-history i{width:9px;height:9px;border-radius:50%;background:#77d8e3;box-shadow:0 0 9px #47d8e390}
.clarify-history button{padding:4px 10px;white-space:nowrap;color:var(--cyan);border:1px solid #37617a;border-radius:8px}
.clarify-history .partial{background:#143950}
.history{position:relative;padding:0 36px}
.empty button{width:760px;max-width:100%;display:flex;align-items:center;gap:20px;line-height:1.6}
.empty button span{margin-left:auto;color:var(--cyan)}
.reply{font-size:18px;line-height:1.7;overflow-wrap:anywhere;overflow-x:auto;white-space:normal;color:#e0effd}
.reply :deep(p){font-size:inherit;line-height:inherit;color:#e0effd;margin:10px 0}
.reply :deep(table){border-collapse:separate;border-spacing:0;margin:10px 0 16px;width:100%;font-size:16px;line-height:1.55;border:1px solid #315271;border-radius:9px;overflow:hidden;font-variant-numeric:tabular-nums}
.reply :deep(th),.reply :deep(td){padding:10px 12px;text-align:left;vertical-align:middle;overflow-wrap:normal}
.reply :deep(th){background:#143956;color:#93e3fa;white-space:nowrap;font-weight:600}
.reply :deep(td){background:#0c2138;border-top:1px solid #284864;word-break:normal;min-width:4em}
.reply :deep(tr:nth-child(even) td){background:#10293f}
.reply :deep(td:first-child){font-weight:600;color:white;white-space:nowrap}
.reply :deep(tr:hover td){background:#163854}
.reply :deep(h2),.reply :deep(h3){margin:20px 0 8px;color:#f1faff;line-height:1.5;font-size:19px}
.answer-notes{display:block;padding:13px 18px;margin-top:15px;border-radius:9px;background:#0b2035;border:1px solid #30516d;color:#b1cde2;font-size:16px;line-height:1.65}
.answer-notes strong{color:#9ddfee;font-size:17px}
.answer-notes ul{padding:0 0 0 1.3em;margin:4px 0 0}
.answer-notes li{list-style:disc}
.answer-notes li::marker{color:#66b7d4}
.actions{display:flex;flex-wrap:wrap;align-items:center;gap:22px;margin-top:20px;border-top:1px solid #29435e;padding-top:12px;font-size:16px;color:var(--cyan)}
.actions summary{color:inherit}
.word-download{display:inline-flex;align-items:center;gap:9px;margin-top:12px}
.report-references{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.report-references section{padding:12px 16px;background:#0b1f32;border-radius:8px}
.report-references strong{color:var(--cyan)}
.report-references code{display:block;font-size:15px;color:#a6c6e3;overflow-wrap:anywhere}
.actions details[open]{width:100%}
.actions details div{margin-top:8px;color:#c0d5e8;overflow-wrap:anywhere}
.compose form:focus-within{border-color:var(--cyan);box-shadow:0 0 0 3px #50dfe712}
.compose textarea{height:52px;line-height:1.65;padding:10px;outline:0}
.compose form .primary{min-width:110px;height:48px;background:var(--cyan)}
.decision{display:flex;align-items:center;gap:15px;border:1px solid #997e51;border-radius:10px;padding:10px 16px;background:#282d36;color:#ffda99}
.decision button{color:#e4f6ff;background:#234762;border-radius:7px;padding:9px 13px}
.decision button:first-child{margin-left:auto}
</style>
