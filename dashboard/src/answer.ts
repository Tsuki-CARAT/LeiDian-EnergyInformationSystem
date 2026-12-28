import type {Turn} from './chat'
import {shownDetail,type Detail} from './detailPage'
import {groupedFrames,longWindow,stampOf} from './observationBins'

// Build display and clipboard content from the same verified result, including saved turns.
type Data=Record<string,any>
type Cell=string|number|null|undefined
const cell=(v:Cell)=>String(v??'—').replace(/\|/g,'\\|').replace(/[\r\n]+/g,' ')
function table(title:string,headers:string[],rows:Cell[][]){
 const row=(values:Cell[])=>'| '+values.map(cell).join(' | ')+' |'
 return ['### '+title,'',row(headers),row(headers.map(()=>'---')),...rows.map(row)].join('\n')
}
function clock(t:string){
 const m=t.slice(11).split(/Z|[+-]/)[0]
 return /^\d\d:\d\d:00(?:\.0+)?$/.test(m)?m.slice(0,5):m
}
function interval(start:string,end:string){
 const date=start.slice(0,10)
 return date+' '+clock(start)+' – '+(date===end.slice(0,10)?'':end.slice(5,10)+' ')+clock(end)
}
function duration(start:string,end:string){
 const minutes=(Date.parse(end)-Date.parse(start))/60000
 return minutes%60===0?minutes/60+' 小时':Number.isInteger(minutes)?minutes+' 分钟':Math.round(minutes*60)+' 秒'
}
const scope=(d:Data)=>d.line_id?d.line_id+' 走廊':d.cell_id!=null?'格点 '+d.cell_id:'全域'
const percent=(x:number,places=2)=>Number.isFinite(x)?(x*100).toFixed(places)+'%':'—'
const units=(x:number|null,suffix:string)=>x==null?'—':x+' '+suffix

function observations(data:Data[],notes:Set<string>){
 const sections=[table(data[0]?.only_sign?'实况落雷 · 仅统计'+data[0].only_sign+' · 北京时间':'实况落雷 · 北京时间',
  ['范围','统计时段','时长','落雷（次）','活跃格','正闪','负闪','峰值电流（绝对值）'],
  data.map(d=>[scope(d),interval(d.start_time,d.end_time),duration(d.start_time,d.end_time),
   d.total_strokes,d.active_cells,d.positive,d.negative,units(d.max_current_ka,'kA')]))]
 if(data.some(d=>d.positive_peak_ka!=null||d.negative_peak_ka!=null)){
  const mean=data.some(d=>Number.isFinite(d.mean_abs_ka))
  sections.push(table('分极性峰值 · 绝对值',['范围','时段','正闪','负闪',...(mean?['平均绝对电流']:[])],
   data.map(d=>[scope(d),interval(d.start_time,d.end_time),units(d.positive_peak_ka,'kA'),units(d.negative_peak_ka,'kA'),...(mean?[Number.isFinite(d.mean_abs_ka)?d.mean_abs_ka.toFixed(1)+' kA':'—']:[])])))
 }
 if(new Set(data.map(d=>d.start_time+'/'+d.end_time)).size>1)
  notes.add('各行按各自的起止时间统计，时段不同，请结合时长比较。')
 if(data.some(d=>!d.line_id&&data.some(l=>l.line_id&&l.start_time<d.end_time&&l.end_time>d.start_time)))
  notes.add('走廊与全域的统计范围有重叠，次数不能直接相加。')
 for(const d of data){
  if(d.start_time===d.end_time)notes.add('起止相同，左闭右开区间为空。')
  else if(d.frame_time&&Date.parse(d.frame_time)<Date.parse(d.start_time))notes.add('首帧按 '+clock(d.frame_time)+' 对齐，仅统计请求区间内的事件。')
  if(clock(d.end_time)==='00:00'){
   // Use the supplied Beijing calendar date even on a browser in another time zone.
   const day=d.end_time.slice(0,10)
   const boundary=Date.parse(day+'T00:00:00Z')
   if(Number.isFinite(boundary)){
    const previous=new Date(boundary-86400000).toISOString().slice(0,10)
    notes.add(previous+' 24:00 与 '+day+' 00:00 是同一时刻，统计不含该时刻。')
   }
  }
  if(!longWindow(d.start_time,d.end_time)||!d.frames?.length)continue
  const days=groupedFrames(d.frames,'day')
  if(!stampOf(days[0])||days.reduce((sum,f)=>sum+f.count,0)!==d.total_strokes)continue
  sections.push(table(scope(d)+' · 逐日落雷',['实际统计时段（北京时间）','落雷（次）','正闪','负闪'],
   days.map((day,i)=>[interval(i?stampOf(day):d.start_time,days[i+1]?stampOf(days[i+1]):d.end_time),day.count,day.positive,day.negative])))
 }
 const rows:Cell[][]=[]
 for(const d of data){
  if(!d.total_strokes||!d.hotspots?.length)continue
  const cells:{cell_id:number;count:number}[]=d.hotspots
  const n=cells.length,other=d.active_cells-n
  const sum=cells.reduce((v,c)=>v+c.count,0)
  const name=data.filter(x=>scope(x)===scope(d)).length>1?scope(d)+' · '+interval(d.start_time,d.end_time):scope(d)
  const listing=cells.map(c=>c.cell_id+'（'+c.count+' 次）').join('、')
  const allEqual=other>0&&cells[0].count*d.active_cells===d.total_strokes
  if(allEqual){
   rows.push([name,'全部 '+d.active_cells+' 格','每格 '+cells[0].count+' 次',d.total_strokes+' 次','—',d.total_strokes+' 次'])
   notes.add(name+'各格次数相同，按编号列出的前 '+n+' 个格点为 '+cells.map(c=>c.cell_id).join('、')+'。')
  }else{
   rows.push([name,(other?'前 ':'全部 ')+n+' 格',listing, sum+' 次'+(other?'（'+percent(sum/d.total_strokes,1)+'）':''),
    other?other+' 格，共 '+(d.total_strokes-sum)+' 次':'—',d.total_strokes+' 次'])
  }
 }
 if(rows.length)sections.push(table('落雷格点分布',['范围','列示范围','格点编号（次数）','列示合计','其余格点','总计'],rows))
 const empty=data.filter(d=>d.total_strokes===0)
 if(empty.length)sections.push(empty.map(d=>scope(d)+(data.length>1?'（'+interval(d.start_time,d.end_time)+'）':'')+'未记录到落雷，无电流峰值。').join('\n'))
 return sections
}

function forecast(tool:string,d:Data){
 const sections:string[]=[]
 if(tool==='query_grid_probability'){
  if(!Number.isFinite(d.prob_mean)||!d.top_cells?.length)return []
  const threshold=d.query_threshold??d.threshold
  if(d.cell_id!=null){
   sections.push(table('单格预测',['格点编号','行（从 0 起）','列（从 0 起）','落雷概率'],
    [[d.cell_id,Math.floor(d.cell_id/71),d.cell_id%71,Number((d.prob_mean*100).toPrecision(5))+'%']]))
   sections.push('格点编号 cell_id = 行 × 71 + 列。')
  }else sections.push(table('格点概率',['范围','平均概率','最高概率','峰值格点','达到查询阈值','达到 35%'],
    [[scope(d),percent(d.prob_mean,4),percent(d.prob_max),d.top_cells[0].cell_id,
      d.cells_ge_threshold+' 格（≥ '+percent(threshold,4)+'）',d.cells_ge_expose+' 格']]))
  if(!d.is_mock){
   const metric=(x:Data)=>x&&Number.isFinite(x.mean)&&Number.isFinite(x.maximum)?[units(+x.mean.toPrecision(4),x.unit),units(+x.maximum.toPrecision(4),x.unit)]:['不可用','不可用']
   sections.push(table('有落雷条件下的预测值',['指标','格点均值','最大值'],
    [['次数',...metric(d.count)],['绝对电流强度',...metric(d.intensity)]]))
  }
 }else{
  const rows:Data[]=d.rank??[d]
  if(!rows.length||!rows.every(r=>Number.isFinite(r.risk_score)))return []
  const dist:Record<string,number>=d.level_distribution??{}
  const total=Object.values(dist).reduce((a,b)=>a+b,0)
  const label=total>rows.length?' · 前 '+rows.length+' 条':''
  sections.push(table('线路风险'+label,['线路','等级','风险分','暴露杆塔 / 总数','暴露占比'],
   rows.map(r=>[r.line_id,r.risk_level+'色',r.risk_score.toFixed(4),r.exposed_towers+' / '+r.tower_count,
    r.tower_count?percent(r.exposed_towers/r.tower_count,1):'—'])))
  if(total)sections.push('全网共 '+total+' 条线路，'+Object.entries(dist).map(([k,n])=>k+'色 '+n+' 条').join('、')+'。')
 }
 return sections
}

function structured(t:Turn,notes:Set<string>){
 if(t.reply?.action==='exposure')return ''
 if(t.reply?.outcome!=='answered'||t.reply.analysis||!t.trace.length||t.trace.some(s=>!s.result.ok||!s.result.data))return ''
 const obs:Data[]=[],other:string[]=[]
 let window=''
 for(const {tool,result} of t.trace){
  const d=result.data
  if(tool==='query_lightning'){
   if(!d.start_time||!d.end_time||!Number.isFinite(d.total_strokes)||!Array.isArray(d.hotspots))return ''
   obs.push(d)
  }else if(['rank_risk_lines','assess_line_risk','query_grid_probability'].includes(tool)){
   const blocks=forecast(tool,d)
   if(!blocks.length)return ''
   if(d.valid_start&&d.valid_end){
    window='**预测时段（北京时间）**　'+interval(d.valid_start,d.valid_end)+'　·　'+duration(d.valid_start,d.valid_end)
    if(d.frame_time)window+='\n起报时间　'+d.frame_time.slice(0,10)+' '+clock(d.frame_time)
    if(d.stage)window+='　·　'+(d.stage==='frozen'?'冻结预测':'验证预览')
    const products:Record<string,string>={'1h_3h':'短临累计预测','1h_24':'逐小时预测','3h_8':'三小时分段预测'}
    if(d.product)window+='　·　'+(products[d.product]??d.product)+' 第 '+d.head+' 头'
    if(Number.isFinite(d.threshold))window+='　·　模型阈值 '+percent(d.threshold)
   }
   other.push(...blocks)
  }else if(tool==='search_measures'&&d.items?.length){
   if(d.cards)return ''
   other.push(table('防雷措施',['编号','措施','适用电压','优先级','依据'],
    d.items.map((r:Data)=>[r.measure_id,r.measure_text,r.applicable_voltage,r.priority,r.citation+(r.reg_ids?.length?'（'+r.reg_ids.join('、')+'）':'')])))
  }else return ''
 }
 return [...(obs.length?observations(obs,notes):[]),window,...other].filter(Boolean).join('\n\n')
}

function detailTable(d:Data,detail:Detail,notes:Set<string>){
 const {order,sign,page,total,size,items,limited}=detail
 const sort=order==='peak'?'按绝对电流从大到小':order==='latest'?'按时间从晚到早':'按时间从早到晚'
 const title=scope(d)+' · '+(sign||'落雷')+'明细'
 const period='北京时间 '+interval(d.start_time,d.end_time)+'　·　'+sort
 for(const note of notes)if(/^格点按落雷次数/.test(note))notes.delete(note)
 if(!items.length)return '### '+title+'\n\n'+period+'\n\n没有符合条件的记录。'
 notes.add('格点行列从 0 开始。')
 const count=limited?(total<size?'仅有 '+total+' 条':'前 '+size+' 条'):'共 '+total+' 条'
 const rows=items.map((row,i)=>[(page-1)*size+i+1,row.event_time.slice(11,23),row.cell_id,row.row,row.col,
  row.polarity,(row.current_ka>0?'+':'')+row.current_ka])
 return period+'\n\n'+table(title+' · '+count,['序号','北京时间','格点编号','行','列','极性','电流（kA）'],rows)
}

export function present(t:Turn,override?:Detail){
 const notes=new Set<string>()
 const caveats=new Set(t.trace.flatMap(s=>s.result.caveats??[]))
 const text=(t.reply?.answer??'').replace(/^【[^】]* · [^】]*】\n/,'')
 const prose=text.split('\n').filter(line=>{
  const value=line.trim()
  if(caveats.has(value)||/^(本地历史观测，非实时监测。|纯模拟历史回放，|统计包含起始时刻|按事件时间左闭右开|格点按落雷次数从高到低)/.test(value)){
   notes.add(value)
   return false
  }
  return true
 }).join('\n').trim()
 const detail=shownDetail(t,override)
 const formatted=detail?detailTable(t.trace[0].result.data,detail,notes):structured(t,notes)
 const pager=detail&&!detail.limited&&detail.total>detail.size?
  {page:detail.page,pages:Math.ceil(detail.total/detail.size)}:undefined
 const body=t.reply?.replay_note&&!prose.includes(t.reply.replay_note)&&!formatted?t.reply.replay_note+'\n\n'+prose:formatted&&t.reply?.replay_note?t.reply.replay_note+'\n\n'+formatted:formatted||prose
 // The time, prediction product and threshold are already visible. Keep long version IDs with the sources.
 const versions=[...caveats].filter(c=>/^(冻结版本|验证预览) · /.test(c))
 if(formatted)for(const v of versions)notes.delete(v)
 const items=[...notes].sort((a,b)=>Number(/^(本地历史观测|纯模拟历史)/.test(a))-Number(/^(本地历史观测|纯模拟历史)/.test(b)))
 const pageLabel=pager?'\n\n第 '+pager.page+' / '+pager.pages+' 页':''
 return {body,notes:items,versions,pager,copy:body+pageLabel+(items.length?'\n\n备注\n'+items.map(s=>'• '+s).join('\n'):'')}
}
