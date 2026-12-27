<script setup lang="ts">
import {computed,nextTick,ref,onBeforeUnmount,watch,reactive} from 'vue'
import MarkdownIt from 'markdown-it'
import TraceCharts from './TraceCharts.vue'
import ChatProgress from './ChatProgress.vue'
import Icon from '../atlas/Icon.vue'
import {exportText} from '../course'
import {makeSamples,products,readChat,updateTurn,type Capabilities,type Turn} from '../chat'
const props=defineProps<{visible?:boolean;forecast?:{product:string;head:number;sidecar_sha256:string;frame_time:string};local?:boolean;stamp:string;line:string;cell:number|null;currentFrame:string|null}>()
const md=new MarkdownIt({html:false,breaks:true}).disable(['image','link','autolink'])
const caps=ref<Capabilities>(),unavailable=ref(false)
const line=ref(props.line),product=ref(products[1].key),stamp=ref(props.stamp.slice(0,16))
const lines=computed(()=>caps.value?.line_ids?.length?caps.value.line_ids:[props.line])
const selection=computed(()=>products.find(p=>p.key===product.value)!)
const ranges=computed(()=>caps.value?.forecast_ranges?.filter(r=>r.product===selection.value.product&&r.head===selection.value.head)||[])
const localTime=(iso:string)=>iso.slice(0,16).replace('T',' ')
const minTime=computed(()=>caps.value?.time?.start.slice(0,16))
const noForecast=computed(()=>caps.value&&!caps.value.is_mock&&!ranges.value.some(r=>stamp.value>=localTime(r.start)&&stamp.value<localTime(r.end_exclusive)))
const mock=computed(()=>caps.value?.is_mock??!props.local)
const samples=computed(()=>makeSamples(line.value,stamp.value,selection.value.text,props.cell))
const input=ref(''),selected=ref(-1),dirty=ref(false),regen=ref(false),choice=ref(-1),hover=ref(-1)
const area=ref<HTMLTextAreaElement>(),scroll=ref<HTMLElement>()
const busy=ref(false),turns=ref<Turn[]>([]),copied=ref(-1),copyError=ref(false)
const context=computed(()=>turns.value.findLast(t=>t.reply)?.reply?.context||{})
const answerText=(text:string)=>text.replace(/^【[^】]* · [^】]*】\n/,'')
const markdown=computed(()=>turns.value.map(t=>md.render(answerText(t.reply?.answer||''))))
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
  // Joint analysis needs an hour of observations before the issue time.
  const earliest=new Date(Date.parse(start.replace(' ','T')+'Z')+3600000).toISOString().slice(0,16).replace('T',' ')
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
 const time=value.slice(0,16),window=caps.value?.time
 if(!window||time>=localTime(window.start)&&time<localTime(window.end_exclusive))stamp.value=time
})
watch([line,product,stamp,()=>props.cell],()=>{
 if(!template.value)return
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
 else deselect()
}
function reset(){
 turns.value=[]
 copied.value=-1
 clear()
}
function bottom(){
 nextTick(()=>{
  const pane=scroll.value
  if(!pane)return
  const last=pane.querySelector<HTMLElement>('.turn:last-child')
  pane.scrollTop=busy.value?pane.scrollHeight:Math.max(0,(last?.offsetTop||0)-12)
 })
}
async function send(){
 const query=input.value.trim()
 if((props.local&&!caps.value)||busy.value||!query||input.value.length>500||choice.value>=0)return
 const f=props.forecast
 const payload={message:query,context:context.value,current_frame:f?.frame_time??props.currentFrame,
  replay:f?{product:f.product,head:f.head,sidecar_sha256:f.sidecar_sha256,line_id:line.value||undefined}:undefined}
 const turn=reactive<Turn>({query,phase:'connecting',context:{},plan:[],trace:[],elapsed:0})
 turns.value.push(turn)
 busy.value=true
 clear()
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
   if(follow)bottom()
  })
 }catch(e){
  turn.error=controller.signal.aborted?'等待超时，请检查问答服务。':e instanceof Error&&!(e instanceof TypeError||e instanceof SyntaxError)?e.message:'问答服务不可用，请检查本机网关。'
  turn.elapsed=performance.now()-start
 }finally{
  clearInterval(tick)
  clearTimeout(timeout)
  busy.value=false
  bottom()
 }
}
async function copy(i:number){
 try{await navigator.clipboard.writeText(answerText(turns.value[i].reply!.answer));copyError.value=false}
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
function report(t:Turn){return t.trace.find(s=>s.result.ok&&s.result.data?.markdown)?.result.data.markdown}
onBeforeUnmount(()=>{controller?.abort();settings.abort()})
</script>
<template>
<aside class="box prompts" @keydown.esc="escape">
 <div class="top"><h2>常用问题</h2><small>点击填入输入框</small></div>
 <label>线路<select v-model="line"><option v-for="l in lines" :key="l">{{l}}</option></select></label>
 <label>产品<select v-model="product" :title="product">
  <option v-for="p in products" :key="p.key" :value="p.key" :title="p.key">{{p.label}}</option>
 </select></label>
 <label>起报<input type="datetime-local" step="900" :min="minTime" :value="stamp.replace(' ','T')" @change="e=>{const v=(e.target as HTMLInputElement).value;if(v)stamp=localTime(v)}"/></label>
 <small v-if="noForecast" class="warning">该时段未查到预测数据。{{ranges.length?'可选起报时间从 '+localTime(ranges[0].start)+' 开始。':''}}</small>
 <div class="cards">
  <template v-for="([label,icon,description,q],i) in samples" :key="label">
   <h4 v-if="i===0||i===4||i===6">{{i===0?'智能研判':i===4?'辅助决策':'更多查询'}}</h4>
   <button :aria-pressed="selected===i" :aria-label="label+'，点击填入输入框。'+q" @click="choose(i)" @mouseenter="hover=i" @mouseleave="hover=-1" @focus="hover=i" @blur="hover=-1">
    <Icon :name="icon"/><div>{{label}}<small>{{description}}</small></div><span>↗</span>
   </button>
  </template>
 </div>
 <div v-if="hover>=0" class="preview" role="tooltip"><b>点击填入输入框</b>{{samples[hover][3]}}</div>
</aside>
<article class="box chat" @keydown.esc="escape">
 <div class="top"><h2>雷电智能问答</h2><span class="chip">{{unavailable?'网关未连接':caps?(mock?'模拟数据':'本地教学数据'):'智能研判'}}</span><button class="minor" :disabled="busy" @click="reset">＋ 新对话</button></div>
 <div class="history" ref="scroll">
  <div v-if="!turns.length" class="empty">
   <svg viewBox="0 0 120 120" fill="none" stroke="currentColor"><circle cx="60" cy="60" r="51" stroke-dasharray="2 5"/><circle cx="60" cy="60" r="40" stroke-width="2"/><path fill="currentColor" d="M70 26 38 65H56L50 94 83 53H64Z"/></svg>
   <h3>想了解哪条线路的雷电风险？</h3>
   <p>选择左侧模板或下方示例，编辑问题后发送。</p>
   <button v-for="([label,,,q],i) in samples.slice(0,3)" :key="label" @click="choose(i)" title="点击填入输入框">{{q}}<span>↗</span></button>
  </div>
  <section class="turn" v-for="(t,i) in turns" :key="i">
   <div class="user">{{t.query}}</div>
   <div class="answer" :class="{active:i===turns.length-1}">
    <ChatProgress :turn="t"/>
    <template v-if="t.reply">
     <TraceCharts :steps="t.trace"/>
     <div class="reply" v-html="markdown[i]"/>
     <button v-if="report(t)" class="primary" @click="exportText('雷电预警报告.md',report(t))">下载报告 ↓</button>
     <button v-if="t.reply.outcome==='clarify'&&i===turns.length-1&&t.reply.context.intent" :disabled="!!input" @click="reuse(t.reply.context.line_id?stamp:line)">填入 {{t.reply.context.line_id?stamp:line}} ↗</button>
    </template>
    <button v-if="t.error" :disabled="!!input" @click="reuse(t.query)">重新填入问题</button>
    <div v-if="t.reply||t.error" class="actions">
     <details><summary>数据来源</summary><div>{{sources(t).join(' · ')||'本轮未返回数据来源'}}</div></details>
     <details><summary>查看执行详情</summary>
      <div><span v-if="t.reply?.model_attempts">模型响应 {{t.reply.model_responses}} / {{t.reply.model_attempts}}</span><pre>{{JSON.stringify(t.reply||t,null,2)}}</pre></div>
     </details>
     <button @click="exportText('研判记录-'+(i+1)+'.json',JSON.stringify(t.reply?{...t.reply,elapsed_ms:t.elapsed}:t,null,2))">下载研判记录 ↓</button>
     <button v-if="t.reply" @click="copy(i)">{{copied===i?(copyError?'复制失败，请手动选择':'已复制'):'复制'}}</button>
    </div>
   </div>
  </section>
 </div>
 <div class="compose">
  <div v-if="choice>=0" class="decision" role="dialog" aria-label="输入框中已有正在编辑的问题">
   输入框中已有正在编辑的问题
   <button @click="fill(choice)">替换当前内容</button>
   <button :disabled="input.length+1+samples[choice][3].length>500" @click="fill(choice,true)">追加问题</button>
   <button @click="escape">取消</button>
  </div>
  <div v-else-if="regen" class="decision">参数已更新，是否重新生成问题？
   <button @click="fill(selected)">使用新参数重新生成</button><button @click="regen=false">保留编辑内容</button>
  </div>
  <div class="top">
   <small role="status">{{selected>=0?'已填入'+samples[selected][0]+'模板'+(dirty?' · 已编辑':''):context.time||'可直接提问，或点击左侧模板'}}</small>
   <small>Enter 发送　Shift + Enter 换行　Esc 取消模板</small>
  </div>
  <form @submit.prevent="send">
   <textarea v-model="input" ref="area" maxlength="500" rows="1" aria-label="问题" placeholder="请输入您的问题…" @input="edit" @keydown.enter="e=>{if(!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();send()}}"/>
   <small v-if="input">{{input.length}} / 500</small>
   <button type="button" :disabled="!input" @click="clear">清空</button>
   <button class="primary" :disabled="(local&&!caps)||busy||!input.trim()||choice>=0">{{busy?'研判中…':'发送 ↑'}}</button>
  </form>
 </div>
</article>
</template>
<style scoped>
.prompts{position:relative;padding:22px;gap:11px}
.prompts .top{justify-content:space-between;margin-bottom:6px}
.prompts label{display:grid;grid-template-columns:48px minmax(0,1fr);align-items:center;font-size:17px;color:#afc7dc}
.prompts input,.prompts select{height:43px;padding:7px 11px;font:inherit;color:#e1effe;background:#10263d;border:1px solid #2b4863;border-radius:8px;color-scheme:dark}
.prompts .warning{color:#ffd17a}
.cards{min-height:0;overflow:auto;scrollbar-width:thin;scrollbar-color:#33536f transparent;padding-right:4px}
.cards h4{display:flex;align-items:center;gap:12px;font-size:15px;letter-spacing:2px;color:#89aac7;margin:12px 0}
.cards h4:after{content:'';height:1px;background:#29435e;flex:1}
.cards button{display:flex;align-items:center;justify-content:flex-start;gap:15px;width:100%;height:67px;border-radius:10px;background:#10283f;border:1px solid #24405a;padding:9px 14px;margin:0 0 8px;text-align:left;font-size:18px}
.cards button small{display:block;font-size:15px}
.cards .ico{width:26px;height:26px;color:#88bcdf;margin:0 5px}
.prompts .cards button:hover,.prompts .cards button[aria-pressed=true],#atlas .prompts .cards button:is(:hover,[aria-pressed=true]){border-color:var(--cyan);background:#123b50;color:#efffff}
.cards button:is(:hover,[aria-pressed=true]) .ico{color:var(--cyan)}
.preview{position:absolute;left:calc(100% + 12px);bottom:100px;z-index:4;width:405px;border:1px solid #407695;padding:18px;background:#102b42;box-shadow:0 10px 30px #0006;border-radius:12px;line-height:1.6;pointer-events:none}
.preview b{display:block;font-size:16px;color:var(--cyan);margin-bottom:5px}
.chat{min-width:0;grid-template-columns:minmax(0,1fr)}
.history{position:relative;padding:0 36px}
.empty button{width:760px;max-width:100%;display:flex;align-items:center;gap:20px;line-height:1.6}
.empty button span{margin-left:auto;color:var(--cyan)}
.reply{font-size:18px;line-height:1.8;overflow-wrap:anywhere;overflow-x:auto}
.reply :deep(p){font-size:inherit;line-height:inherit;color:#e0effd;margin:10px 0}
.reply :deep(table){border-collapse:collapse;margin:15px 0;font-size:17px}
.reply :deep(th),.reply :deep(td){border:1px solid #315271;padding:8px 18px}
.reply :deep(th){background:#143956;color:var(--cyan)}
.reply :deep(h2),.reply :deep(h3){margin:20px 0 10px}
.actions{display:flex;flex-wrap:wrap;align-items:center;gap:22px;margin-top:20px;border-top:1px solid #29435e;padding-top:12px;font-size:16px;color:var(--cyan)}
.actions summary{color:inherit}
.actions details[open]{width:100%}
.actions details div{margin-top:8px;color:#c0d5e8;overflow-wrap:anywhere}
.compose form:focus-within{border-color:var(--cyan);box-shadow:0 0 0 3px #50dfe712}
.compose textarea{height:52px;line-height:1.65;padding:10px;outline:0}
.compose form .primary{min-width:110px;height:48px;background:var(--cyan)}
.decision{display:flex;align-items:center;gap:15px;border:1px solid #997e51;border-radius:10px;padding:10px 16px;background:#282d36;color:#ffda99}
.decision button{color:#e4f6ff;background:#234762;border-radius:7px;padding:9px 13px}
.decision button:first-child{margin-left:auto}
</style>
