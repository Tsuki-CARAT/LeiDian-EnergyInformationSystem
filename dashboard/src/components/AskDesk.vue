<script setup lang="ts">
import {computed,nextTick,ref,onBeforeUnmount} from 'vue'
import TraceCharts from './TraceCharts.vue'
import {exportText} from '../course'
const props=defineProps<{stamp:string;line:string;cell:number|null;currentFrame:string|null}>()
type Step={tool:string;worker:string;round:number;ms:number;args:Record<string,any>;result:{ok:boolean;summary:string;data:any;sources:string[];error?:string}}
type Reply={query:string;answer:string;notice:string;status:string;context:Record<string,any>;trace:Step[]}
const labels:Record<string,string>={query_lightning:'统计落雷',query_grid_probability:'计算格点概率',assess_line_risk:'研判线路',rank_risk_lines:'风险排序',search_measures:'查找防雷措施',get_data_capabilities:'核对能力边界',build_report:'生成预警报告'}
const purpose:Record<string,string>={
 query_lightning:'核对时间范围内的落雷活动和空间分布',
 query_grid_probability:'对照格点均值和峰值，找出风险集中的位置',
 assess_line_risk:'汇总沿线杆塔概率，检查暴露规模和风险等级',
 rank_risk_lines:'按风险分比较线路，确定优先复核顺序',
 search_measures:'从知识库查找适用措施并保留出处',
 get_data_capabilities:'确认可用数据、空间分辨率和研判范围',
 build_report:'汇总风险、实况和措施，整理带依据的报告'
}
const samples=computed(()=>{
 const t=props.stamp,l=props.line
 return [
 ['联合研判','结合实况落雷与格点概率，研判 '+l+' 在 '+t+' 的雷电风险'],
 ['重点线路',t+' 哪些线路需要重点值守？'],
 ['历史落雷','查询 '+t+' 起一小时全域实况落雷，并统计 '+l+' 走廊落雷'],
 ['网格预测',t+' '+(props.cell===null?l+' 走廊':'格点 '+props.cell)+' 的概率是多少？'],
 ['防雷措施',l+' 线路有哪些防雷措施建议？'],
 ['预警报告','生成 '+t+' 起的雷电预警报告'],
 ['当前帧落雷','当前回放帧全域落雷情况如何？'],
 ['多轮追问',l+' 风险怎么样？'],
 ['能力边界','哪座杆塔风险最高？']]
})
const input=ref(''),busy=ref(false),turns=ref<Reply[]>([]),selected=ref(-1),scroll=ref<HTMLElement>(),pending=ref('')
const evidence=ref<HTMLElement>()
function observation(s:Step){
 const d=s.result.data
 if(!s.result.ok)return s.result.error||'调用失败，未取得结果'
 if(s.tool==='query_lightning'&&Number.isFinite(d?.total_strokes)){
  const period=d.frame_time&&d.end_time?d.frame_time.slice(11,16)+'–'+d.end_time.slice(11,16)+' ':''
  return period+(s.args.line_id||'全域')+' 落雷 '+d.total_strokes+' 次'
 }
 if(s.tool==='assess_line_risk'&&Number.isFinite(d?.risk_score)){
  const exposure=Number.isFinite(d.exposed_towers)&&d.tower_count>0?'，暴露杆塔 '+d.exposed_towers+'/'+d.tower_count+' 基':''
  return (d.line_id||'该线路')+' 风险分 '+d.risk_score.toFixed(4)+exposure
 }
 if(s.tool==='query_grid_probability'&&Number.isFinite(d?.prob_max)){
  const hot=d.top_cells?.[0]
  const id=hot?.probability===d.prob_max?'（格点 '+hot.cell_id+'）':''
  return (Number.isFinite(d.prob_mean)?'平均概率 '+(100*d.prob_mean).toFixed(1)+'%，':'')+'峰值 '+(100*d.prob_max).toFixed(1)+'%'+id
 }
 if(s.tool==='rank_risk_lines'&&d?.rank?.length)return '按风险分排序，首位为 '+d.rank[0].line_id
 if(s.tool==='build_report'&&d?.top_line?.line_id)return '汇总报告依据，首位线路为 '+d.top_line.line_id
 return s.result.summary||'已返回结果，点击核对详情'
}
const current=computed(()=>turns.value[selected.value])
const context=computed(()=>turns.value.at(-1)?.context||{})
let controller:AbortController|undefined
function reset(){turns.value=[];selected.value=-1;input.value=''}
async function bottom(){
 await nextTick()
 const el=scroll.value
 if(el)el.scrollTop=busy.value?el.scrollHeight:Math.max(0,(el.querySelector('.turn:last-child') as HTMLElement)?.offsetTop-8||0)
 if(evidence.value)evidence.value.scrollTop=0
}
// Keep newly opened records in the chat viewport, without scrolling the page.
function showRecord(event:Event){
 const row=event.currentTarget as HTMLDetailsElement
 const pane=scroll.value
 if(!row.open||!pane||!pane.clientHeight)return
 const bounds=pane.getBoundingClientRect()
 const area=row.getBoundingClientRect()
 const scale=bounds.height/pane.offsetHeight
 if(!scale||area.bottom<=bounds.bottom)return
 const distance=Math.min(area.bottom-bounds.bottom+12,area.top-bounds.top-12)
 if(distance>0)pane.scrollTop+=distance/scale
}
async function send(question:string){
 const query=question.trim()
 if(busy.value||!query)return
 input.value='';pending.value=query;busy.value=true
 controller=new AbortController()
 const timer=setTimeout(()=>controller?.abort(),20000)
 const previous=context.value
 const capturedFrame=props.currentFrame
 await bottom()
 try{
  const resp=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},signal:controller.signal,body:JSON.stringify({message:query,context:previous,current_frame:capturedFrame})})
  if(!resp.ok)throw Error()
  const body=await resp.json()
  if(!Array.isArray(body.trace)||!body.context||typeof body.answer!=='string'||body.is_mock!==true)throw Error()
  const trace=body.trace.map((s:{iteration:number;agent:string;elapsed_ms:number})=>({...s,round:s.iteration,worker:s.agent,ms:s.elapsed_ms}))
  const outcomes:Record<string,string>={clarify:'待补充信息',refused:'超出数据能力',limit:'达到轮次上限',error:'工具执行失败'}
  turns.value.push({...body,trace,notice:outcomes[body.outcome]||''})
 }catch{
  turns.value.push({query,context:previous,status:'error',answer:'模拟问答服务不可用。请按 dashboard/README 启动 #14 后端并核对代理端口，再重试。',notice:'',trace:[]})
 }finally{
  clearTimeout(timer);busy.value=false;pending.value='';selected.value=turns.value.length-1;await bottom()
 }
}
onBeforeUnmount(()=>controller?.abort())
</script>
<template>
<aside class="box prompts">
 <h2>常用问题</h2>
 <p>使用团队样例或正在回放的模拟帧</p>
 <div class="scope">{{stamp}}　·　北京<br>{{line}}</div>
 <button v-for="([label,q],i) of samples" :key="label" :disabled="busy" @click="send(q)" :title="q">
  <em>0{{i+1}}</em>{{label}}<span>↗</span>
 </button>
 <p>{{currentFrame?'回放中 · 当前帧问题取发送时刻的帧':'当前无回放帧。可在「团队样例」开始回放。'}}<br>新对话中点「多轮追问」，再补充时间。</p>
</aside>
<article class="box chat">
  <div class="top"><h2>雷电智能问答</h2><span class="chip">LangGraph · 模拟数据与规则规划</span><button class="minor" :disabled="busy" @click="reset">＋ 新对话</button></div>
  <div class="history" ref="scroll" aria-live="polite">
    <div v-if="!turns.length&&!busy" class="empty">
      <svg viewBox="0 0 120 120" fill="none" stroke="currentColor"><circle cx="60" cy="60" r="51" stroke-dasharray="2 5"/><circle cx="60" cy="60" r="40" stroke-width="2"/><path fill="currentColor" d="M70 26 38 65H56L50 94 83 53H64Z"/></svg>
      <h3>想了解哪条线路的雷电风险？</h3>
      <p>查询历史落雷，结合格点概率比较线路，或生成可下载的预警报告。</p>
      <button v-for="[label,q] of samples.slice(0,3)" :key="label" @click="send(q)">{{q}}　↗</button>
    </div>
    <div class="turn" v-for="(r,i) in turns" :key="i">
      <div class="user">{{r.query}}</div>
      <div class="answer" :class="{active:i===selected}" @click="selected=i">
        <div class="top"><b>研判助手</b></div>
        <TraceCharts :steps="r.trace"/>
        <div v-if="r.trace.at(-1)?.result.data?.markdown" class="report">
          <template v-for="(lineText,k) in r.answer.split('\n')" :key="k">
            <h4 v-if="lineText.startsWith('## ')">{{lineText.slice(3)}}</h4>
            <div v-else-if="lineText.startsWith('|')&&!lineText.includes('---')" class="tableline"><span v-for="(v,j) in lineText.split('|').slice(1,-1)" :key="j">{{v}}</span></div>
            <div v-else-if="!lineText.startsWith('|')">{{lineText}}</div>
          </template>
          <button class="primary" @click="exportText('雷电预警报告.md',r.trace.at(-1)?.result.data.markdown)">下载报告 ↓</button>
        </div>
        <div v-else class="reply">{{r.answer}}</div>
        <details v-if="r.trace.length" class="method" @click.stop @toggle="showRecord">
          <summary>
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <rect x="2" y="3" width="20" height="18" rx="4"/>
              <path d="m7 9 3 3-3 3m6 0h4"/>
            </svg>
            已调用 {{r.trace.length}} 次工具
            <span v-if="r.trace.some(s=>!s.result.ok)" class="failed">含失败记录</span>
          </summary>
          <ol>
            <li v-for="(s,k) in r.trace" :key="k">
              <details class="call" @toggle="showRecord">
                <summary :class="{failed:!s.result.ok}">
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <rect x="2" y="3" width="20" height="18" rx="4"/>
                    <path d="m7 9 3 3-3 3m6 0h4"/>
                  </svg>
                  <span>{{s.result.ok?'已运行':'调用失败'}} {{labels[s.tool]||s.tool}}</span>
                  <span class="preview">{{observation(s)}}</span>
                  <span v-if="Number.isFinite(s.ms)" class="duration">{{s.ms}} ms</span>
                </summary>
                <div class="call-body">
                  <code>{{s.tool}}</code><span v-if="s.worker"> · {{s.worker}}</span>
                  <p v-if="purpose[s.tool]">{{purpose[s.tool]}}</p>
                  <p class="result">{{s.result.summary||observation(s)}}</p>
                  <p>数据来源　{{s.result.sources?.join(' · ')||'未提供'}}</p>
                  <h4>输入参数</h4>
                  <pre>{{JSON.stringify(s.args,null,2)}}</pre>
                  <h4>返回结果</h4>
                  <pre>{{JSON.stringify(s.result,null,2)}}</pre>
                </div>
              </details>
            </li>
          </ol>
        </details>
        <p v-if="r.notice">{{r.notice}}</p>
        <button v-if="r.status==='error'" @click="send(r.query)">重试</button>
        <button v-if="r.notice==='待补充信息'&&i===turns.length-1&&r.context.intent" @click="send(r.context.line_id?stamp:line)">补充 {{r.context.line_id?stamp:line}} →</button>
      </div>
    </div>
    <div v-if="busy"><div class="user">{{pending}}</div><p>正在调用团队模拟工具…</p></div>
  </div>
  <div class="compose">
    <div class="top"><p>{{context.time||'可输入完整日期和时间'}}　{{context.line_id||''}}</p><small>Enter 发送　Shift + Enter 换行</small></div>
    <form @submit.prevent="send(input)">
      <textarea v-model="input" maxlength="400" rows="2" aria-label="问题" placeholder="例如，2026-06-01 08:00 哪些线路需要重点值守？" @keydown.enter="e=>{if(!e.shiftKey&&!e.isComposing){e.preventDefault();send(input)}}"/>
      <button class="primary" :disabled="busy||!input.trim()">发送 ↑</button>
    </form>
  </div>
</article>
<aside class="box evidence" ref="evidence">
  <h2>研判分析</h2>
  <p v-if="!current?.trace.length">提问后，这里会汇总研判依据。工具记录可在每条回答下方展开。</p>
  <template v-else>
    <p>第 {{selected+1}} 轮 · {{current.query}}</p>
    <section class="trace-step" v-for="(s,i) in current.trace" :key="selected+'-'+i">
      <div class="top"><b>{{i+1}}　{{labels[s.tool]||s.tool}}</b><small v-if="!s.result.ok" class="fail">未取得结果</small></div>
      <p>{{purpose[s.tool]}}</p>
      <div class="observation">{{s.result.summary||s.result.error}}</div>
    </section>
    <button class="minor" @click="exportText('研判轨迹.json',JSON.stringify(current,null,2))">下载本轮轨迹 ↓</button>
  </template>
  <div class="hint"><h3>数据范围</h3><p>实况来自团队模拟帧，仅支持北京时间 2026 年 6 月 1 日。</p><p>问答风险分由独立模拟杆塔汇总。大屏展示共享帧的风险概率，二者口径不同。</p></div>
</aside>
</template>
<style scoped>
.history{position:relative}
.trace-step{border-left:2px solid #3689ad;background:#0e2943;padding:14px 15px;border-radius:0 9px 9px 0}
.trace-step .top{justify-content:space-between;gap:4px;color:#8aeaff}
.trace-step small{color:#74dfc1;font-size:14px}
.trace-step .fail{color:#ff8f91}
.trace-step p{margin:6px 0;font-size:15px}
.observation{font-size:16px;line-height:1.6;overflow-wrap:anywhere}
.reply{font-size:17px;line-height:1.65}
.evidence .primary,.evidence .minor{flex:none}
.evidence{position:relative}
.method{margin-top:16px;font-size:17px;line-height:1.55}
.method summary{display:flex;align-items:center;gap:11px;list-style:none;cursor:pointer;padding:7px 0;color:#d8e8f6;width:fit-content;max-width:100%}
.method summary::-webkit-details-marker{display:none}
.method summary:focus-visible{outline:2px solid var(--cyan);outline-offset:3px}
.method summary:hover{color:var(--cyan)}
.method svg{width:19px;height:19px;flex:none;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;opacity:.8}
.method summary::after{content:"";width:7px;height:7px;border:solid currentColor;border-width:0 1.6px 1.6px 0;transform:rotate(-45deg);opacity:.75;flex:none}
.method[open]>summary::after,.call[open]>summary::after{transform:translateY(-2px) rotate(45deg)}
.method ol{list-style:none;border-left:1px solid #41617d;margin:6px 0 4px 9px;padding-left:22px}
.call summary{width:100%;color:#afc7dc;font-size:16px;padding:9px 6px 9px 0}
.call[open]>summary{color:#9eeaff}
.call .preview{flex:1;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;min-width:0}
.call .duration{font-variant-numeric:tabular-nums;font-size:15px}
.method .failed,.method .call summary.failed{color:#ffb2a7}
.call-body{padding:15px 18px;margin:2px 0 12px 30px;background:#091e33;border-radius:9px;overflow-wrap:anywhere;font-size:16px}
.call-body code,.call-body h4{font-size:16px;color:#92e3f9}
.call-body h4{margin-top:14px}
.call-body p{margin:5px 0}
.call-body .result{color:#e4f3ff}
.call-body pre{margin:5px 0 0;max-height:230px;background:#051425;cursor:text}
</style>
