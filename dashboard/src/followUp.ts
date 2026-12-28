import type {Context,FollowUpQuestion,Reply,Turn} from './chat'

// History created before per-question metadata was introduced can still be resumed.
export function questions(reply:Reply):FollowUpQuestion[]{
 const form=reply.clarification!
 if(form.questions?.length)return form.questions
 const lightning=reply.context.intent==='lightning'
 const fields:FollowUpQuestion[]=[
  {key:'line_id',label:'线路编号',question:'需要查询哪条线路？',hint:'输入完整线路编号'},
  {key:'time',label:lightning?'实况时间':'起报时间',question:lightning?'要查哪天、几点的实况？':'从哪一天、几点起报？',hint:'输入日期和时间'},
  {key:'forecast',label:'预测时段',question:'要查看哪个预测时段？',hint:'例如未来 3 小时'}
 ].filter(item=>form.missing?.includes(item.key))
 if(!fields.length)fields.push({key:'answer',label:'本项',question:''})
 const first=fields[0]
 first.question=form.question||form.prompt||first.question
 first.hint=form.hint||first.hint
 first.detail=form.detail
 first.options=form.options
 return fields
}

export function remaining(turn:Turn){
 return questions(turn.reply!).filter(item=>!turn.omitted?.includes(item.key))
}

export function skippedLabels(turn:Turn){
 return questions(turn.reply!).filter(item=>turn.omitted?.includes(item.key)).map(q=>q.label).join('、')
}

// Calendar answers apply to the first unresolved window. A skipped date must be
// removed before dispatch, while the original rows remain intact for reopening.
export function replyContext(turn:Turn,confirmedOnly=false):Context{
 const context=turn.reply!.context
 const rows:Context[]|undefined=context.observation_windows
 if(!rows||!confirmedOnly&&!turn.omitted?.some(k=>k.startsWith('window:')))return context
 const kept=rows.filter((row,i)=>confirmedOnly
  ?row.time&&!row.calendar_day&&!row.needs_line&&(row.end_time||row.minutes)
  :!turn.omitted?.includes('window:'+i))
 return {intent:'lightning',observation_windows:kept,memory_id:context.memory_id}
}

export function partialLabel(turn:Turn){
 if(!turn.skipped||turn.cancelled||!turn.reply?.context.observation_windows)return ''
 const ready:Context[]=replyContext(turn,true).observation_windows
 if(!ready.length||ready.length===turn.reply.context.observation_windows.length)return ''
 return '仅查询'+(ready.length===1?(ready[0].line_id||'全域'):'已确认的 '+ready.length+' 个范围')
}

export function historyNotice(turn:Turn){
 if(turn.cancelled)return '已取消本轮查询，未执行。'
 const labels=skippedLabels(turn)
 if(turn.skipped)return labels&&labels!=='本项'?'已跳过'+labels+'，本轮未执行。':'已跳过本次追问，本轮未执行。'
 const current=remaining(turn)[0]
 return (labels?'已跳过'+labels+'。':'')+(current?.question||'')
}
