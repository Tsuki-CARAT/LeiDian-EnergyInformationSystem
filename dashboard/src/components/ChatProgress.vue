<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import type {Step,Turn} from '../chat'
const props=defineProps<{turn:Turn}>()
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

function observation(s:Step){
 const d=s.result.data
 if(!s.result.ok)return s.result.error||'调用失败，未取得结果'
 if(s.tool==='query_lightning'&&Number.isFinite(d?.total_strokes)){
  const start=d.start_time??d.frame_time
  const dated=start&&d.end_time&&start.slice(0,10)!==d.end_time.slice(0,10)
  const stamp=(t:string)=>t.slice(dated?5:11,16).replace('T',' ')
  const period=start&&d.end_time?stamp(start)+'–'+stamp(d.end_time)+' ':''
  if(d.detail){
   const count=d.detail.limited?'列出 '+d.detail.items.length+' 条':'共 '+d.detail.total+' 条'
   return period+(d.line_id||'全域')+' '+(d.detail.sign||'落雷')+'明细 · '+count
  }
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
 if(s.tool==='search_measures'&&d?.items)return (d.profile?.line||'措施库')+' · '+d.items.length+' 条措施，'+Object.keys(d.cards||{}).length+' 条参考依据'
 if(s.tool==='build_report'&&d?.top_line?.line_id)return d.line_id?'已生成 '+d.line_id+' 线路预警报告':'全网风险分最高的线路为 '+d.top_line.line_id
 return s.result.summary||'已返回结果，点击核对详情'
}

const t=computed(()=>props.turn)
const ended=computed(()=>!!(t.value.reply||t.value.error))
const failed=computed(()=>!!t.value.error||['error','limit','partial'].includes(t.value.reply?.outcome||''))
const open=ref(!ended.value||failed.value)
watch(ended,()=>open.value=failed.value)
const titles:Record<string,string>={answered:'研判已完成',refused:'超出数据能力',partial:'部分完成',limit:'达到轮次上限',clarify:'待补充信息',error:'研判失败'}
const status=computed(()=>failed.value?'bad':ended.value?(['clarify','refused'].includes(t.value.reply!.outcome)?'warn':'ok'):'running')
const context=computed(()=>t.value.context)
const batch=computed(()=>t.value.plan.length>1&&t.value.plan.every(j=>j.tool==='query_lightning'))
const mixed=computed(()=>t.value.plan.some(j=>j.tool==='query_lightning')&&!batch.value)
const prettyTime=(s:string)=>s.slice(0,16).replace('T',' ')
function jobLabel(j:Turn['plan'][number]){
 if(j.args?.detail_order)return '查询落雷明细'
 if(mixed.value&&j.args){
  const scope=j.args.line_id||(j.args.cell_id!=null?'格点 '+j.args.cell_id:j.tool==='rank_risk_lines'?'全网':j.tool==='query_lightning'?'全域':'')
  if(scope)return scope+' '+(labels[j.tool]||j.tool)
 }
 if(!batch.value)return labels[j.tool]||j.tool
 const a=j.args
 const span=a.start_time&&a.end_time?'（'+a.start_time.slice(5,16).replace('T',' ')+' 至 '+a.end_time.slice(5,16).replace('T',' ')+'）':''
 return (a.line_id||'全域')+span
}
const reviewed=computed(()=>t.value.trace.filter(s=>s.decision))
const visiblePlan=computed(()=>t.value.plan.filter((job,i)=>{
 const row=t.value.trace[i]
 // Keep the guard in the audit trace while hiding its successful internal
 // step from the normal user-facing timeline.
 return !(job.tool==='get_data_capabilities' && row?.result.ok &&
  t.value.plan.some(other=>other.tool==='build_report'))
}))
const jobs=computed(()=>visiblePlan.value.map(job=>{
 const row=t.value.trace.find(s=>s.step===job.step)
 const active=job.step===t.value.active?.step
 const state=row?(row.result.ok?'ok':'bad'):active?(ended.value?'bad':'running'):'waiting'
 return {job,row,state}
}))
</script>
<template>
 <details class="method" :open="open" @toggle="open=($event.target as HTMLDetailsElement).open">
  <summary :class="status">
   <i class="mark" :class="status"/>
   {{t.error?'研判中断':t.reply?titles[t.reply.outcome]||'研判已结束':'正在进行智能研判…'}}
   <span v-if="ended||t.trace.length">· 已调用 {{t.trace.length+(t.active?1:0)}} 次工具</span>
   <span v-if="t.trace.some(s=>!s.result.ok)" class="bad">含失败记录</span>
   <span>· 耗时 {{(t.elapsed/1000).toFixed(1)}} 秒</span>
  </summary>
  <ol>
   <li v-if="t.phase==='connecting'&&!ended"><i class="mark running"/>正在等待问答服务响应</li>
   <li v-if="t.phase==='planning'&&!ended"><i class="mark running"/>理解查询需求，制定研判计划</li>
   <template v-if="t.plan.length||Object.keys(context).length">
    <li><i class="mark ok"/>理解查询需求
     <small v-if="batch">分范围统计实况落雷</small>
     <small v-else-if="mixed">
      <template v-for="job in t.plan" :key="job.step">
       <template v-if="job.tool==='query_lightning'&&job.args?.start_time&&job.args?.end_time">{{job.args.line_id||'全域'}} 实况 {{prettyTime(job.args.start_time)}} 至 {{prettyTime(job.args.end_time)}}　</template>
      </template>
      <template v-if="context.valid_start&&context.valid_end">{{context.line_id||(context.cell_id!=null?'格点 '+context.cell_id:'全网')}} 预测 {{prettyTime(context.valid_start)}} 至 {{prettyTime(context.valid_end)}}</template>
     </small>
     <small v-else>{{[context.line_id,context.time,context.valid_start&&('预测窗口 '+context.valid_start.slice(5,16).replace('T',' ')+' 至 '+context.valid_end?.slice(5,16).replace('T',' '))].filter(Boolean).join('　·　')}}</small>
    </li>
    <li v-if="t.plan.length"><i class="mark ok"/>制定研判计划
     <small>{{visiblePlan.map(jobLabel).join(' → ')}}</small>
    </li>
   </template>
   <li v-for="{job,row,state} in jobs" :key="job.step">
    <i class="mark" :class="state"/>
    <details class="call">
     <summary :class="state">
      {{job.agent}}子智能体 · {{job.args?.detail_order?'查询落雷明细':labels[job.tool]||job.tool}}
      <span v-if="row">{{row.elapsed_ms}} ms</span>
      <span v-else>{{ended?(state==='bad'?'执行中断':'未执行'):state==='running'?'执行中':'等待执行'}}</span>
     </summary>
     <div class="call-body">
      <code>{{job.tool}}</code> · {{purpose[job.tool]}}
      <h4>输入参数</h4><pre>{{JSON.stringify(job.args,null,2)}}</pre>
      <template v-if="row">
       <p>数据来源　{{row.result.sources?.join(' · ')||'未提供'}}</p>
       <p v-if="row.reason">核验结果　{{row.reason}}</p>
       <h4>返回结果</h4><pre>{{JSON.stringify(row.result,null,2)}}</pre>
      </template>
     </div>
    </details>
    <small :class="{bad:state==='bad'}">{{row?observation(row):purpose[job.tool]}}</small>
   </li>
   <li v-if="t.phase==='dispatch'&&!ended"><i class="mark running"/>主智能体正在安排下一步任务</li>
   <li v-if="t.phase==='tool_end'&&!ended"><i class="mark running"/>正在核验工具返回的证据</li>
   <li v-else-if="reviewed.length"><i class="mark" :class="['stop','partial'].includes(reviewed.at(-1)!.decision!)?'bad':'ok'"/>证据核验 · {{reviewed.at(-1)?.reason}}</li>
   <li v-if="ended||t.phase==='answering'"><i class="mark" :class="status"/>{{t.error|| (t.reply?titles[t.reply.outcome]:'正在生成最终回答')}}</li>
  </ol>
 </details>
</template>
<style scoped>
.method{font-size:17px;line-height:1.55}
.method summary{display:flex;align-items:center;gap:11px;list-style:none;cursor:pointer;padding:5px 0;color:#d8e8f6;width:fit-content;max-width:100%}
.method summary::-webkit-details-marker{display:none}
.method summary:focus-visible{outline:2px solid var(--cyan)}
.method summary:hover{color:var(--cyan)}
.method summary span{color:#a5bfd6;font-size:16px}
.method summary::after{content:"";width:7px;height:7px;border:solid currentColor;border-width:0 1.6px 1.6px 0;transform:rotate(-45deg);opacity:.75}
.method[open]>summary::after,.call[open]>summary::after{transform:translateY(-2px) rotate(45deg)}
.method ol{list-style:none;margin:10px 0 18px 9px;padding:0}
.method li{position:relative;border-left:1px solid #365672;padding:0 0 14px 24px}
.method li:last-child{border-color:transparent;padding-bottom:0}
.method li small{display:block;margin-top:3px;overflow-wrap:anywhere}
.mark{display:inline-grid;place-items:center;width:18px;height:18px;border-radius:50%;font:700 15px/1 "Segoe UI";border:2px solid #778ca4}
li>.mark{position:absolute;left:-10px;top:4px;background:#102b46}
.mark.ok{background:#174748;color:#62efb7;border:none}
.mark.ok::before{content:"✓"}
.mark.running{border-color:#4699fc;border-right-color:transparent;animation:spin .85s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.method .bad{color:#ff9996}
.method .warn{color:#ffd17a}
.mark.warn,.mark.bad{border-color:currentColor}
.mark.warn::before,.mark.bad::before{content:"!"}
.call summary{padding:0}
.call-body{padding:14px 18px;margin:10px 0;background:#091e33;border-radius:9px;overflow-wrap:anywhere;font-size:16px}
.call-body code,.call-body h4{color:#92e3f9}
.call-body h4{margin-top:12px}
.call-body pre{margin:5px 0 0;max-height:230px;background:#051425}
</style>
