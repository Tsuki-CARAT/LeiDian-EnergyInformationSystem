import type {Turn} from './chat'

export type Report = {
 line_id?:string
 frame_time:string
 product:string
 head?:number
 sidecar_sha256?:string
 report_id?:string
 lookback_minutes?:number
 is_mock:boolean
 references?:[string,string,string[]][]
 evidence?:{tool:string;data:any}[]
}

export function report(t:Turn):Report|undefined{
 return t.trace.find(s=>s.tool==='build_report'&&s.result.ok&&s.result.data?.frame_time)?.result.data
}

export function reportRisk(d:Pick<Report,'line_id'|'evidence'>&{top_line?:any}){
 return d.line_id
  ? d.evidence?.find(e=>e.tool==='assess_line_risk'&&e.data?.line_id===d.line_id)?.data
  : d.top_line
}

export async function saveWord(d:Report,top=3){
 const forecast=d.head?{product:d.product,head:d.head}:null
 const response=await fetch('/api/report/docx',{
  method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({line_id:d.line_id,time:d.frame_time,forecast,top_n:top,lookback_minutes:d.lookback_minutes,
   is_mock:d.is_mock,report_id:d.report_id,sidecar_sha256:d.sidecar_sha256})
 })
 if(!response.ok){
  const body=await response.json().catch(()=>null)
  throw Error(body?.error||'导出失败，请重启本地问答服务并重试。')
 }
 const file=await response.blob()
 if(!file.type.includes('wordprocessingml.document')||!file.size)throw Error('未收到有效的 Word 文件，请检查本地问答服务。')
 const link=document.createElement('a')
 link.href=URL.createObjectURL(file)
 const stamp=d.frame_time.slice(0,16).replace(/[-:]/g,'').replace(/[T ]/,'_')
 const product=d.product==='1h_3h'?'短临'+(d.head===2?3:1)+'小时':d.product==='3h_8'?'三小时分段第'+d.head+'段':d.head?'逐小时第'+d.head+'小时':'教学样例'
 link.download=[d.line_id||'全网','雷电预警报告',stamp,product].join('_')+'.docx'
 document.body.appendChild(link)
 try{link.click()}finally{
  link.remove()
  window.setTimeout(()=>URL.revokeObjectURL(link.href),30000)
 }
}
