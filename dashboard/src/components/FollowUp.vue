<script setup lang="ts">
import {computed,nextTick,onMounted,ref} from 'vue'
import {products,type Reply,type FollowUpOption} from '../chat'

const props=defineProps<{reply:Reply;stamp:string;line:string;draft:string;disabled:boolean;index:number;total:number;skipped:string}>()
const emit=defineEmits<{choose:[option:FollowUpOption];skip:[];cancel:[];'update:draft':[value:string]}>()
const form=computed(()=>props.reply.clarification!)
const missing=computed(()=>form.value.missing??[])
const editor=ref<HTMLTextAreaElement>()
const writing=ref(!!props.draft)
const pencil=ref<HTMLButtonElement>()
const title=ref<HTMLElement>()
function focusQuestion(){(writing.value?editor.value:title.value)?.focus()}
defineExpose({writing,focusQuestion,collapse})
const text=computed(()=>props.draft.trim())
async function write(){
 writing.value=true
 await nextTick()
 editor.value?.focus()
}
onMounted(()=>{if(writing.value)write()})
function submit(){
 if(!props.disabled&&text.value&&props.draft.length<=500)emit('choose',{label:text.value,value:text.value})
}
function enter(e:KeyboardEvent){
 if(!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();submit()}
}
function collapse(){
 writing.value=false
 nextTick(()=>pencil.value?.focus())
}
function escape(e:KeyboardEvent){
 if(e.isComposing||e.keyCode===229)return
 if(writing.value)return collapse()
 emit('cancel')
}
const lineChoices=computed(()=>form.value.line_ids??[])
const other=ref('')
const choices=computed<FollowUpOption[]>(()=>{
 const f=form.value
 if(f.options?.length)return f.options
 if(missing.value.includes('line_id')){
  const ids=[...lineChoices.value]
  if(ids.includes(props.line))ids.unshift(...ids.splice(ids.indexOf(props.line),1))
  return ids.slice(0,3).map(value=>({label:value,detail:value===props.line?'左侧所选线路':'',value}))
 }
 const ranges=f.forecast_ranges??[]
 if(missing.value.includes('time')){
  const day=props.reply.context.issue_day
  const clock=props.reply.context.issue_clock?.padStart(5,'0')
  const time=clock?props.stamp.slice(0,10)+' '+clock:day?day+' '+props.stamp.slice(11,16):props.stamp
  const windows=f.observation_range?[f.observation_range]:ranges
  const valid=(t:string)=>windows.some(r=>r.start.slice(0,16).replace('T',' ')<=t&&t<r.end_exclusive.slice(0,16).replace('T',' '))
  const values=clock?[time]:[time,...windows.map(r=>r.start.slice(0,16).replace('T',' '))]
  return [...new Set(values)].filter(t=>(!day||t.startsWith(day))&&valid(t)).slice(0,2).map(value=>({
   label:value,detail:clock?'保留已提供的时分，采用左侧日期':value===time?(day?'沿用左侧时分':'左侧所选时间'):'可用时段起点',value
  }))
 }
 if(missing.value.includes('forecast'))return forecasts.value.slice(0,3)
 return []
})
const forecasts=computed(()=>{
 const stamp=props.reply.clarification?.time_unavailable?undefined:props.reply.context.time
 const t=stamp?Date.parse(stamp.replace(' ','T').replace(/^(\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d+)?)?)$/, '$1+08:00')):null
 return products.filter(p=>form.value.forecast_ranges?.some(r=>r.product===p.product&&r.head===p.head&&
  (t===null||Date.parse(r.start)<=t&&t<Date.parse(r.end_exclusive))
 )).map(p=>({label:p.label,value:p.text}))
})
const more=computed<FollowUpOption[]>(()=>{
 if(form.value.options?.length)return []
 if(missing.value.includes('line_id'))return lineChoices.value.map(value=>({value,label:value}))
 if(!missing.value.includes('time')&&missing.value.includes('forecast'))return forecasts.value
 return []
})
function chooseOther(){
 const item=more.value.find(o=>o.value===other.value)
 if(item)emit('choose',item)
}
</script>
<template>
 <section class="follow-up" role="dialog" aria-labelledby="clarification-title" @keydown.esc.stop="escape">
  <header><span class="question-mark">?</span>需要确认
   <span v-if="total>1" class="counter">{{index}} / {{total}}</span>
   <button class="close" aria-label="取消本轮查询" title="取消本轮查询，不再追问" @click="emit('cancel')">×</button>
  </header>
  <div aria-live="polite">
   <p v-if="skipped" class="skipped">已跳过{{skipped}}，请继续确认下一项。</p>
   <h3 ref="title" tabindex="-1" id="clarification-title">{{form.question||form.prompt}}</h3>
   <p v-if="form.detail">{{form.detail}}</p>
  </div>
  <div class="options">
   <button v-for="(o,i) in choices" :key="o.value" class="pick" :disabled="disabled||(writing&&!!text)" @click="emit('choose',o)">
    <span class="num">{{i+1}}</span><strong>{{o.label}}</strong><span v-if="o.detail" class="desc">{{o.detail}}</span><span class="arrow">→</span>
   </button>
  </div>
  <footer>
   <select v-if="more.length>choices.length" aria-label="更多可选条件" v-model="other" :disabled="disabled||(writing&&!!text)" @change="chooseOther">
    <option value="" disabled>更多{{missing.includes('line_id')?'线路':'预测时段'}}</option>
    <option v-for="o in more" :key="o.value" :value="o.value">{{o.label}}</option>
   </select>
   <button v-if="!writing" ref="pencil" class="write" @click="write">✎　{{text?'继续编辑回复':'自行输入回复'}}</button>
   <div v-else class="editor">
    <textarea ref="editor" :value="draft" aria-label="追问回复" :placeholder="form.hint||'输入补充内容…'" rows="1" maxlength="500"
     @input="emit('update:draft',($event.target as HTMLTextAreaElement).value)" @keydown.enter="enter"/>
    <button type="button" class="collapse" title="收起输入框，保留草稿（Esc）" aria-label="收起回复输入框" @click="collapse">收起</button>
    <small v-if="draft.length>400">{{draft.length}} / 500</small>
   </div>
   <button class="skip" :title="index<total?'跳过此项，继续下一项':'跳过此项，结束本轮查询'" @click="emit('skip')">{{index<total?'跳过此项':'跳过'}}</button>
   <button class="send" :disabled="disabled||!writing||!text||draft.length>500" @click="submit">发送</button>
  </footer>
 </section>
</template>
<style scoped>
.follow-up{margin:10px 0 12px;padding:16px 22px 12px;border-radius:16px;border:1px solid #40728e;background:linear-gradient(145deg,#13334c,#10263d);box-shadow:0 9px 28px #020f2044;font-size:17px;line-height:1.45;max-height:405px;overflow:auto;scrollbar-width:thin;scrollbar-color:#477291 #122840}
header,footer,.pick{display:flex;align-items:center;gap:11px}
header{font-size:16px;font-weight:600;color:#92c6df}
.question-mark,.num{display:grid;place-items:center;border:1px solid #54829d;border-radius:50%;width:21px;height:21px;line-height:1;color:#91def1}
.follow-up button,#atlas .follow-up button{background:none;color:#d7eafa;border:0;font:inherit;cursor:pointer}
.follow-up .close,#atlas .follow-up .close{margin-left:auto;font-size:25px;line-height:1;padding:0 5px;color:#a5c6d9}
.follow-up h3,#atlas .follow-up h3{margin:8px 0 4px;font-size:20px;color:#f5fbff;line-height:1.45}
.follow-up p,#atlas .follow-up p{font-size:16px;margin:4px 0 10px;color:#adccdf;overflow-wrap:anywhere}
.options{display:grid;gap:6px;margin-top:12px}
.follow-up .pick,#atlas .follow-up .pick{width:100%;text-align:left;padding:9px 12px;border-radius:9px;border:1px solid #345875;background:#10283e}
.num{border-radius:6px;width:27px;height:27px;font-size:15px;color:#c0e2f1;background:#203e55;border-color:#3d617b}
.desc{font-size:16px;color:#adcce2}
.arrow{margin-left:auto;font-size:20px;line-height:1}
.follow-up .pick:is(:hover,:focus-visible):enabled,#atlas .follow-up .pick:is(:hover,:focus-visible):enabled{border-color:#50d5cf;background:#164156;color:#fff}
.follow-up .pick:disabled,#atlas .follow-up .pick:disabled{cursor:default;opacity:.62}
footer{margin-top:12px;font-size:16px;flex-wrap:wrap}
.counter{font-variant-numeric:tabular-nums;color:#b3d1e7}
.follow-up .skipped,#atlas .follow-up .skipped{color:#f1cf92}
.editor{display:flex;align-items:center;flex:1 1 280px;gap:6px;border:1px solid #43768e;border-radius:10px;background:#091e31;padding:0 10px;min-width:0}
.editor:focus-within{border-color:var(--cyan);box-shadow:0 0 0 3px #50dfe712}
.editor textarea,#atlas .editor textarea{min-width:0;width:100%;height:auto;field-sizing:content;min-height:42px;max-height:105px;line-height:1.5;padding:9px 0;font:inherit;color:#f5fbff;outline:none;background:transparent;border:0}
.editor textarea::placeholder{color:#8daec5}
.editor small,.editor .collapse,#atlas .editor .collapse{white-space:nowrap;font-size:15px;color:#a4cce2}
.follow-up .send,#atlas .follow-up .send{padding:6px 16px;border-radius:18px;font-weight:600;background:var(--cyan);color:#062039}
.follow-up .send:enabled:hover,#atlas .follow-up .send:enabled:hover{background:#a3f0ff;color:#062039}
.follow-up .send:disabled,#atlas .follow-up .send:disabled{cursor:default;color:#a6c3d6;background:#31516b}
.follow-up .skip,#atlas .follow-up .skip{margin-left:auto;padding:4px 13px;border:1px solid #49718b;border-radius:18px}
.follow-up .write,#atlas .follow-up .write{color:#9ed3e8;text-align:left}
.follow-up button:hover,#atlas .follow-up button:hover{color:#64f5e4}
select{font-size:16px;color:#d9f3ff;background:#10304a;border:1px solid #34627d;border-radius:7px;padding:5px}
</style>
