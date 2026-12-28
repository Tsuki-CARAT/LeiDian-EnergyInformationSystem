// @vitest-environment jsdom
import {test,expect,vi,afterEach,beforeEach} from 'vitest'
import {mount,flushPromises} from '@vue/test-utils'
import AskDesk from './components/AskDesk.vue'
import TraceCharts from './components/TraceCharts.vue'
import {beijing} from './course'
import {makeSamples} from './chat'
import {groupedFrames} from './observationBins'

afterEach(()=>vi.unstubAllGlobals())
beforeEach(()=>localStorage.removeItem('lightning-ask-sessions-v1'))

test('切换到问答时读取参数，默认起报留出所选实况时长',async()=>{
 const fetch=vi.fn(async()=>({ok:true,json:async()=>({ok:true,data:{
  line_ids:['MOCK-LINE-001','MOCK-LINE-002'],is_mock:true,forecast_ranges:[],
  time:{start:'2026-06-01T00:00:00+08:00',end_exclusive:'2026-06-02T00:00:00+08:00'}
 }})}))
 vi.stubGlobal('fetch',fetch)
 const w=mount(AskDesk,{props:{visible:true,line:'FDR-05',stamp:'2026-06-15 12:45',cell:null,currentFrame:null}})
 await flushPromises()
 await w.get('.cards button').trigger('click')
 await w.get('select').setValue('MOCK-LINE-002')
 expect(w.get('textarea').element.value).toContain('MOCK-LINE-002 线路在 2026-06-01 12:45')
 expect(fetch).toHaveBeenCalledTimes(1)
 expect(fetch).toHaveBeenCalledWith('/api/capabilities',expect.anything())
 w.unmount()
})

test('UTC 回放时刻和本地时间一致',()=>{
 expect(beijing('2026-05-31T16:00:00Z')).toBe('2026-06-01 00:00:00')
 expect(beijing('2026-06-01T08:00:00+08:00')).toBe('2026-06-01 08:00:00')
})

test('展示成功步骤的概率、风险分和极性，跳过失败的数据',()=>{
 const step=(tool:string,data:object,ok=true)=>({tool,args:{},result:{ok,data}})
 const wrapper=mount(TraceCharts,{props:{steps:[
  step('query_lightning',{total_strokes:3,frames:[{time:'2026-06-01 07:15',count:3,positive:1,negative:2}]}),
  step('rank_risk_lines',{rank:[{line_id:'MOCK-LINE-001',tower_count:4,exposed_towers:1,risk_level:'蓝',risk_score:0.1234}]}),
  step('query_grid_probability',{top_cells:[{cell_id:0,probability:.625}]}),
  step('query_grid_probability',{top_cells:[{cell_id:1,probability:1}]},false)
 ]}})
 expect(wrapper.findAll('figure')).toHaveLength(3)
 for(const value of ['正闪','负闪','0.1234','25.0%','#0','62.5%'])expect(wrapper.text()).toContain(value)
 expect(wrapper.text()).not.toContain('100.0%')
 wrapper.unmount()
})

test('常用问题分为研判与决策，复合提问位于研判区，实时查询保留六个数据入口',async()=>{
 const fetch=vi.fn(async()=>({ok:true,json:async()=>({ok:true,data:{line_ids:['FDR-05','FDR-03'],is_mock:false,forecast_ranges:[],time:{start:'2026-06-01T00:00:00+08:00',end_exclusive:'2026-07-01T00:00:00+08:00'}}})}))
 vi.stubGlobal('fetch',fetch)
 const w=mount(AskDesk,{props:{visible:true,local:true,line:'FDR-05',stamp:'2026-06-15 12:45',cell:null,currentFrame:null}})
 await flushPromises()
 const labels=()=>w.findAll('.cards button').map(b=>b.attributes('aria-label').split('，')[0])
 expect(w.findAll('.cards h4').map(h=>h.text())).toEqual(['智能研判','辅助决策'])
 expect(labels()).toEqual(['联合研判','重点线路','历史落雷','复合提问','防雷措施','预警报告'])
 expect(labels()).not.toContain('网格预测')
 const composite=w.findAll('.cards button')[3]
 expect(composite.attributes('aria-label')).toContain('点击填入输入框')
 expect(composite.attributes('aria-label')).toContain('FDR-01')
 expect(composite.attributes('aria-label')).toContain('FDR-05')
 expect(composite.get('small').text()).toBe('多线路实况、预测、措施与报告')
 expect(w.findAll('.cards h4')[0].element.nextElementSibling?.textContent).toContain('联合研判')
 await composite.trigger('click')
 expect(w.get('textarea').element.value).toBe('查询 2026-06-23 18:15 起3小时 FDR-05 走廊实况落雷，同时研判 FDR-01 线路在 2026-06-23 18:15 起的短临预测未来3小时 的雷电风险，并给出防雷措施、生成预警报告。')
 expect(labels()[4]).toBe('防雷措施')
 expect(w.get('textarea').element.value).not.toBe('')
 expect(fetch.mock.calls.every(([url])=>url!='/api/chat')).toBe(true)
 await w.findAll('.query-tabs button')[1].trigger('click')
 expect(labels()).toEqual(['全域落雷','线路走廊','热点格点','落雷强度','逐点明细','走廊明细'])
 expect(w.get('.live-panel').text()).toContain('开始回放')
 w.unmount()
})

test('传递上下文与当前帧，停播清空帧，新对话重置，缺极性不补零',async()=>{
 const currentFrame='2026-06-01T00:00:00Z'
 const context={time:'2026-06-01 08:00',intent:'lightning'}
 const trace=[{agent:'实况',tool:'query_lightning',iteration:1,args:{},elapsed_ms:1.2,
  result:{ok:true,summary:'落雷 1 次',sources:['模拟帧'],data:{total_strokes:1,frames:[{frame_time:'2026-06-01T08:00:00+08:00',count:1}]}}}]
 const requests:any[]=[]
 vi.stubGlobal('fetch',async (url:string,init:RequestInit)=>{
  expect(url).toBe('/api/chat')
  const req=JSON.parse(String(init.body))
  requests.push(req)
  return {ok:true,json:async()=>({is_mock:true,context,trace,answer:'模拟回答',query:req.message,outcome:'answered'})}
 })
 const wrapper=mount(AskDesk,{props:{line:'MOCK-LINE-001',stamp:context.time,cell:null,currentFrame}})
 const query=async()=>{
  await wrapper.get('textarea').setValue('当前回放帧全域落雷情况如何？')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
 }
 await query()
 expect(requests[0]).toMatchObject({context:{},current_frame:currentFrame})
 expect(wrapper.get('.compose [role=status]').text()).toBe('')
 expect(wrapper.get('.compose').text()).not.toContain(context.time)
  expect(wrapper.find('.answer .method').text()).toContain('落雷 1 次')
  const group=wrapper.get('.answer .method')
  expect(group.attributes('open')).toBeUndefined()
  expect(group.get('summary').text()).toContain('已调用 1 次工具')
  await group.get('summary').trigger('click')
  expect(group.attributes('open')).toBeDefined()
  await group.get('.call summary').trigger('click')
  expect(group.get('.call').attributes('open')).toBeDefined()
  expect(group.get('.call-body').text()).toContain('返回结果')
  expect(wrapper.find('.evidence details').exists()).toBe(false)
  expect(group.get('.call-body').text()).toContain('query_lightning')
  expect(group.get('.call-body').text()).toContain('模拟帧')
 expect(wrapper.text()).toContain('1.2 ms')
 expect(wrapper.text()).toContain('模拟帧')
 expect(wrapper.find('figure').text()).not.toContain('正闪')
 await wrapper.setProps({currentFrame:null})
 await query()
 expect(requests[1]).toMatchObject({context,current_frame:null})
 const groups=wrapper.findAll('.method')
 expect(groups[1].attributes('open')).toBeUndefined()
 expect(groups[0].attributes('open')).toBeDefined()
 await groups[0].get('summary').trigger('click')
 expect(groups[0].attributes('open')).toBeUndefined()
 expect(wrapper.findAll('.answer')[1].classes()).toContain('active')
 expect(wrapper.find('.evidence details').exists()).toBe(false)
 await wrapper.find('.chat .minor').trigger('click')
 await query()
 expect(requests[2].context).toEqual({})
 wrapper.unmount()
})

test('模板只填入，手改内容受保护，替换、追加、取消、清空和快捷键',async()=>{
 const fetch=vi.fn().mockRejectedValue(new Error('离线'))
 vi.stubGlobal('fetch',fetch)
 const w=mount(AskDesk,{attachTo:document.body,props:{line:'FDR-05',stamp:'2026-06-23 18:45',cell:null,currentFrame:null}})
 const cards=w.findAll('.cards button'),area=w.get('textarea')
 await cards[0].trigger('mouseenter')
 expect(w.get('.preview').text()).toContain('点击填入输入框')
 await cards[0].trigger('click')
 await flushPromises()
 expect(document.activeElement).toBe(area.element)
 expect(area.element.selectionStart).toBe(area.element.value.length)
 expect(area.element.value).toContain('未来3小时')
 await w.findAll('select')[1].setValue('1h_24 · 第6头')
 expect(area.element.value).toContain('第6小时')
 await area.setValue('手动编辑')
 await w.get('input').setValue('2026-06-22T09:00')
 expect(area.element.value).toBe('手动编辑')
 await w.get('.decision button').trigger('click')
 expect(area.element.value).toContain('2026-06-22 09:00')
 await area.setValue('手动编辑')
 await cards[1].trigger('click')
 await w.findAll('.decision button')[2].trigger('click')
 expect(area.element.value).toBe('手动编辑')
 await cards[1].trigger('click')
 await w.findAll('.decision button')[1].trigger('click')
 expect(area.element.value).toContain('手动编辑\n')
 await cards[2].trigger('click')
 await w.get('.decision button').trigger('click')
 expect(area.element.value).not.toContain('手动编辑')
 await area.trigger('keydown',{key:'Escape'})
 expect(cards[2].attributes('aria-pressed')).toBe('false')
 await w.get('form button').trigger('click')
 expect(area.element.value).toBe('')
 await w.get('.empty button').trigger('click')
 await area.trigger('keydown',{key:'Enter',shiftKey:true})
 expect(fetch).not.toHaveBeenCalled()
 await area.trigger('keydown',{key:'Enter'})
 expect(fetch).toHaveBeenCalledTimes(1)
 w.unmount()
})

test('流式工具进度、失败原因、最终折叠及 Markdown 表格',async()=>{
 let stream!:ReadableStreamDefaultController
 const body=new ReadableStream({start(c){stream=c}})
 vi.stubGlobal('fetch',async()=>new Response(body,{headers:{'Content-Type':'application/x-ndjson'}}))
 const w=mount(AskDesk,{props:{line:'FDR-05',stamp:'2026-06-23 18:45',cell:null,currentFrame:null}})
 const push=async(event:object)=>{
  const bytes=new TextEncoder().encode(JSON.stringify(event)+'\n')
  stream.enqueue(bytes.slice(0,-4))
  stream.enqueue(bytes.slice(-4))
  await flushPromises()
 }
 await w.get('.empty button').trigger('click')
 await w.get('form').trigger('submit')
 const job={step:1,agent:'实况',tool:'query_lightning',args:{}}
 await push({type:'plan',steps:[job],context:{line_id:'FDR-05'}})
 expect(w.get('.method').attributes('open')).toBeDefined()
 expect(w.find('.mark.waiting').exists()).toBe(true)
 await push({...job,type:'tool_start'})
 expect(w.get('.call').text()).toContain('执行中')
 const row={...job,result:{ok:false,error:'窗口越界'},elapsed_ms:23}
 await push({type:'tool_end',row})
 expect(w.get('.method').text()).toContain('窗口越界')
 await push({type:'final',elapsed_ms:2100,result:{context:{},is_mock:true,outcome:'answered',trace:[row],answer:'|列|\n|---|\n|数据|\n\n<script>bad()</script>'}})
 expect(w.get('.method').attributes('open')).toBeUndefined()
 expect(w.get('.method summary').text()).toContain('2.1 秒')
 expect(w.get('.reply table').text()).toContain('数据')
 expect(w.find('.reply script').exists()).toBe(false)
 w.unmount()
})

test('会话保存到本地，可折叠历史侧栏并恢复会话，操作区仅保留来源和复制',async()=>{
 const trace=[{agent:'实况',tool:'query_lightning',iteration:1,args:{},elapsed_ms:1,result:{ok:true,sources:['本地样例'],data:{}}}]
 vi.stubGlobal('fetch',async(_url:string,init:RequestInit)=>{
  const request=JSON.parse(String(init.body))
  return {ok:true,json:async()=>({is_mock:true,context:{},trace,answer:'回答内容',query:request.message,outcome:'answered'})}
 })
 const wrapper=mount(AskDesk,{props:{line:'FDR-05',stamp:'2026-06-23 18:45',cell:null,currentFrame:null}})
 await wrapper.get('textarea').setValue('测试历史会话')
 await wrapper.get('form').trigger('submit')
 await flushPromises()
 expect(wrapper.find('.session-sidebar').exists()).toBe(false)
 await wrapper.get('[aria-label="展开历史对话"]').trigger('click')
 expect(wrapper.get('.session-sidebar').text()).toContain('测试历史会话')
 expect(wrapper.get('.actions').text()).toContain('数据来源')
 expect(wrapper.get('.actions').text()).toContain('复制')
 expect(wrapper.get('.actions').text()).not.toMatch(/查看执行详情|下载研判记录/)
 await wrapper.get('.sidebar-toggle').trigger('click')
 expect(wrapper.find('.session-sidebar').exists()).toBe(false)
 expect(JSON.parse(localStorage.getItem('lightning-ask-sessions-v1')||'[]')[0].turns[0].reply.answer).toBe('回答内容')
 wrapper.unmount()
 const restored=mount(AskDesk,{props:{line:'FDR-05',stamp:'2026-06-23 18:45',cell:null,currentFrame:null}})
 expect(restored.get('.sidebar-toggle').attributes('aria-expanded')).toBe('false')
 await restored.get('.sidebar-toggle').trigger('click')
 expect(restored.get('.session-sidebar').text()).toContain('测试历史会话')
 expect(restored.get('.reply').text()).toContain('回答内容')
 await restored.get('.minor').trigger('click')
 expect(restored.get('.empty').exists()).toBe(true)
 expect(restored.findAll('.session-item')).toHaveLength(1)
 restored.unmount()
})

const historyKey='lightning-ask-sessions-v1'
test('历史落雷、联合研判和预警报告使用可调整的实况时长',async()=>{
 const page=historyPage()
 const buttons=page.findAll('.cards button')
 const question=()=>page.get('textarea').element.value
 const hours=page.get('[aria-label="实况统计时长"]')
 expect(hours.findAll('option').map(o=>o.text())).toEqual(Array.from({length:24},(_,i)=>(i+1)+' 小时'))
 expect((hours.element as HTMLSelectElement).value).toBe('3')
 await buttons[2].trigger('click')
 expect(question()).toContain('起3小时全域')
 const product=page.findAll('select')[1]
 const original=(product.element as HTMLSelectElement).value
 await product.setValue('1h_24 · 第6头')
 expect(question()).toContain('起3小时全域')
 await product.setValue(original)
 await page.get('[aria-label="实况统计时长"]').setValue('2')
 expect(question()).toContain('起2小时全域')
 await buttons[0].trigger('click')
 expect(question()).toContain('起报前2小时')
 expect(question()).toContain('未来3小时')
 await buttons[5].trigger('click')
 expect(question()).toContain('起报前2小时')
 await page.get('textarea').setValue('手改保留')
 await page.get('[aria-label="实况统计时长"]').setValue('1')
 expect(question()).toBe('手改保留')
 page.unmount()
})
test('复合提问固定使用示例原文，其余模板跟随选择',()=>{
 const samples=makeSamples('FDR-09','2026-06-14 08:15','逐小时预测第6小时',6)
 expect(samples[3][3]).toBe('查询 2026-06-23 18:15 起3小时 FDR-05 走廊实况落雷，同时研判 FDR-01 线路在 2026-06-23 18:15 起的短临预测未来3小时 的雷电风险，并给出防雷措施、生成预警报告。')
 expect(samples[0][3]).toContain('FDR-09 线路在 2026-06-14 08:15 起的逐小时预测第6小时')
})
test('跨午夜三小时的全域及走廊各有十二根柱，右端显示截止时间',()=>{
 const base=Date.parse('2026-06-23T22:15:00Z')
 const iso=(i:number)=>new Date(base+i*900000).toISOString().slice(0,19)+'+08:00'
 const steps=[undefined,'FDR-03'].map(line_id=>({tool:'query_lightning',args:{line_id},result:{ok:true,data:{
  start_time:iso(0),end_time:iso(12),total_strokes:line_id?0:12,
  frames:Array.from({length:12},(_,i)=>({frame_time:iso(i),count:line_id?0:1}))
 }}}))
 const wrapper=mount(TraceCharts,{props:{steps}})
 expect(wrapper.findAll('figure')).toHaveLength(2)
 for(const panel of wrapper.findAll('figure')){
  expect(panel.findAll('.columns > div')).toHaveLength(12)
  expect(panel.get('.time-range').text()).toContain('22:15 – 次日 01:15')
  expect(panel.get('.axis').text()).toContain('01:15')
  expect(panel.findAll('.columns > div')[6].attributes('title')).toContain('23:45 – 次日 00:00')
 }
 wrapper.unmount()
})
test('预警图表展示指定线路，即使它没有进入全网前三名',()=>{
 const risk={line_id:'FDR-03',tower_count:455,exposed_towers:0,risk_score:0.1067,risk_level:'蓝'}
 const data={line_id:risk.line_id,top_line:{...risk,line_id:'FDR-07'},evidence:[{tool:'assess_line_risk',data:risk}]}
 const w=mount(TraceCharts,{props:{steps:[{tool:'build_report',args:{line_id:risk.line_id},result:{ok:true,data}}]}})
 expect(w.text()).toContain('FDR-03')
 expect(w.text()).not.toContain('FDR-07')
 expect(w.text()).toContain('0 / 455')
 w.unmount()
})

test('历史报告用原起报信息导出 Word，数据变更时显示错误',async()=>{
 const session=savedSession('FDR-03',1)
 const data={frame_time:'2026-06-23T18:45:00+08:00',line_id:'FDR-03',product:'1h_3h',head:2,is_mock:true,markdown:'历史记录'}
 Object.assign(session.turns[0],{trace:[{tool:'build_report',args:{},result:{ok:true,data}}]})
 localStorage.setItem(historyKey,JSON.stringify([session]))
 const fetch=vi.fn(async()=>new Response(JSON.stringify({error:'数据已变更'}),{status:409}))
 vi.stubGlobal('fetch',fetch)
 const page=historyPage()
 await page.get('.word-download').trigger('click')
 await flushPromises()
 expect(fetch).toHaveBeenCalledWith('/api/report/docx',expect.objectContaining({method:'POST',body:expect.stringContaining('FDR-03')}))
 expect(page.get('[role=alert]').text()).toBe('数据已变更')
 page.unmount()
})
function historyPage(){
 return mount(AskDesk,{props:{line:'FDR-05',stamp:'2026-06-23 18:45',cell:null,currentFrame:null}})
}
function savedSession(id:string,updatedAt:number){
 const reply={query:id,answer:id+' 回答',is_mock:true,outcome:'answered',context:{line_id:id},trace:[]}
 return {id,title:id,updatedAt,turns:[{query:id,phase:'final',elapsed:10,context:{},plan:[],trace:[],reply}]}
}
test('旧记录按最近更新恢复，取消和确认删除互不干扰，最后一条删除后重开仍为空',async()=>{
 const old=savedSession('甲',1),recent=savedSession('乙',2)
 localStorage.setItem(historyKey,JSON.stringify([old,recent]))
 const page=historyPage()
 expect(page.get('.reply').text()).toBe('乙 回答')
 await page.get('.sidebar-toggle').trigger('click')
 await page.get('.session-delete').trigger('click')
 await page.get('.delete-confirm button').trigger('click')
 expect(page.findAll('.session-item')).toHaveLength(2)
 await page.findAll('.session-item')[1].trigger('click')
 expect(page.get('.reply').text()).toBe('甲 回答')
 await page.get('textarea').setValue('保留草稿')
 await page.get('.session-delete').trigger('click')
 await page.get('.confirm-delete').trigger('click')
 expect(page.get('textarea').element.value).toBe('保留草稿')
 expect(page.get('.reply').text()).toBe('甲 回答')
 expect(JSON.parse(localStorage.getItem(historyKey)!)).toEqual([old])
 await page.get('.session-delete').trigger('click')
 await page.get('.confirm-delete').trigger('click')
 expect(page.find('.empty').exists()).toBe(true)
 expect(page.find('.session-item').exists()).toBe(false)
 page.unmount()
 const reopened=historyPage()
 await reopened.get('.sidebar-toggle').trigger('click')
 expect(reopened.find('.session-empty').exists()).toBe(true)
 expect(reopened.find('.turn').exists()).toBe(false)
 reopened.unmount()
})

test('写入失败时提示且不会假装已删除',async()=>{
 localStorage.setItem(historyKey,JSON.stringify([savedSession('甲',1)]))
 const page=historyPage()
 await page.get('.sidebar-toggle').trigger('click')
 await page.get('.session-delete').trigger('click')
 const write=vi.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw Error('quota')})
 try{
  await page.get('.confirm-delete').trigger('click')
  expect(page.get('[role=alert]').text()).toContain('未保存')
  expect(page.get('.session-item').text()).toContain('甲')
 }finally{write.mockRestore();page.unmount()}
})

test('旧标签页不会把其他页面删除的对话写回',async()=>{
 localStorage.setItem(historyKey,JSON.stringify([savedSession('甲',1),savedSession('乙',2)]))
 const page=historyPage()
 localStorage.setItem(historyKey,JSON.stringify([savedSession('乙',2)]))
 await page.get('.sidebar-toggle').trigger('click')
 await page.get('.session-delete').trigger('click')
 await page.get('.confirm-delete').trigger('click')
 expect(page.get('[role=alert]').text()).toContain('其他页面')
 expect(JSON.parse(localStorage.getItem(historyKey)!)).toEqual([savedSession('乙',2)])
 page.unmount()
})

test('格点概率和线路排行说明只展示排名靠前的结果',()=>{
 const rank=[{line_id:'FDR-03',tower_count:455,exposed_towers:0,risk_score:0.1067,risk_level:'蓝'}]
 const top_cells=Array.from({length:6},(_,i)=>({cell_id:i,probability:.5-i*.05}))
 const w=mount(TraceCharts,{props:{steps:[
  {tool:'rank_risk_lines',args:{},result:{ok:true,data:{rank,level_distribution:{蓝:10}}}},
  {tool:'query_grid_probability',args:{},result:{ok:true,data:{top_cells}}}
 ]}})
 expect(w.text()).toContain('线路风险分 · 前 1 条')
 expect(w.text()).toContain('格点概率 · 前 5 个')
 expect(w.findAll('.cell-row')).toHaveLength(5)
 w.unmount()
})

test('多时段回答与历史记录逐行显示实际范围，复制保留独立备注',async()=>{
 const example=savedSession('统计',1)
 const note='统计包含起始时刻，不含截止时刻。走廊按杆塔所在格去重。'
 const limit='本地历史观测，非实时监测。2 km 格点仅供教学，不能定位单塔或用于生产。'
 const trace=[undefined,'FDR-03'].map((line_id,i)=>({
  tool:'query_lightning',args:{line_id},result:{ok:true,caveats:[note,limit],data:{
   line_id,start_time:'2026-06-23T18:15:00+08:00',end_time:i?'2026-06-24T02:15:00+08:00':'2026-06-23T21:15:00+08:00',
   total_strokes:i?0:498,active_cells:i?0:278,positive:i?0:298,negative:i?0:200,max_current_ka:i?null:183.7,
   hotspots:i?[]:[11,11,9,9,9].map((count,cell_id)=>({cell_id,count}))
  }}
 }))
 Object.assign(example.turns[0],{trace})
 Object.assign(example.turns[0].reply,{answer:['正文',note,note,limit].join('\n'),trace})
 localStorage.setItem(historyKey,JSON.stringify([example]))
 const writeText=vi.fn()
 vi.stubGlobal('navigator',{...navigator,clipboard:{writeText}})
 const w=historyPage()
 const tables=w.findAll('.reply table')
 expect(tables).toHaveLength(2)
 const rows=tables[0].findAll('tbody tr')
 expect(rows[0].text()).toContain('21:15')
 expect(rows[1].text()).toContain('06-24 02:15')
 expect(rows[1].text()).toContain('8 小时')
 expect(rows[1].findAll('td').at(-1)?.text()).toBe('—')
 expect(tables[1].text()).toContain('449 次')
 expect(w.get('.reply').text()).not.toContain(note)
 expect(w.get('.answer-notes').text().split(note)).toHaveLength(2)
 expect(w.get('.answer-notes').text()).toContain(limit)
 await w.get('.actions button').trigger('click')
 expect(writeText.mock.calls[0][0]).toContain('备注\n')
 expect(writeText.mock.calls[0][0]).toContain('449 次')
 w.unmount()
})

test('澄清保留原文和备注，不将已有证据误作完整答复',async()=>{
 const sample=savedSession('缺少时间',1)
 Object.assign(sample.turns[0].reply,{outcome:'clarify',answer:'请补充起点。\n本地历史观测，非实时监测。'})
 localStorage.setItem(historyKey,JSON.stringify([sample]))
 const w=historyPage()
 expect(w.get('.reply').text()).toBe('请补充起点。')
 expect(w.get('.answer-notes').text()).toContain('本地历史观测')
 expect(w.find('.reply table').exists()).toBe(false)
 w.unmount()
})

test('联合研判的版本长编号仅在数据来源中展示',()=>{
 const sample=savedSession('研判',1)
 const version='冻结版本 · 模型编号 12345678'
 const risk='风险分不是跳闸概率。'
 const d={frame_time:'2026-06-23T18:15:00+08:00',valid_start:'2026-06-23T18:15:00+08:00',valid_end:'2026-06-23T21:15:00+08:00',product:'1h_3h',head:2,stage:'frozen',line_id:'FDR-05',tower_count:10,exposed_towers:2,risk_score:.35,risk_level:'橙'}
 const trace=[{tool:'assess_line_risk',args:{},result:{ok:true,data:d,caveats:[risk,version]}}]
 Object.assign(sample.turns[0],{trace})
 Object.assign(sample.turns[0].reply,{answer:['研判',risk,version].join('\n'),trace})
 localStorage.setItem(historyKey,JSON.stringify([sample]))
 const w=historyPage()
 expect(w.get('.reply').text()).toContain('短临累计预测')
 expect(w.get('.reply table').text()).toContain('0.3500')
 expect(w.get('.answer-notes').text()).toContain(risk)
 expect(w.get('.answer-notes').text()).not.toContain(version)
 expect(w.get('.actions details').text()).toContain(version)
 w.unmount()
})


function clarificationPage(extra:object={},next?:object){
 const requests:any[]=[]
 const context={intent:'lightning',observation_windows:[{time:'2026-06-23 18:15',minutes:180},{line_id:'FDR-05',calendar_day:'2026-06-23'}]}
 const clarification={question:'FDR-05 走廊要查哪个时段？',detail:'全域 18:15–21:15',hint:'输入其他时段',
  options:[{label:'统计全天',detail:'00:00–次日 00:00',value:'全天'},{label:'与全域相同',value:'18:15至21:15'}]}
 vi.stubGlobal('fetch',async(_url:string,init:RequestInit)=>{
  const payload=JSON.parse(String(init.body))
  requests.push(payload)
  const first=requests.length===1
  return {ok:true,json:async()=>({query:payload.message,answer:first?'待确认':'已完成',context,trace:[],is_mock:true,
    outcome:first||next?'clarify':'answered',clarification:first?{...clarification,...extra}:next})}
 })
 return {w:historyPage(),context,requests}
}

test('追问展示在输入框上方，确认时携带完整上下文并防止重复发送',async()=>{
 const {w,context,requests}=clarificationPage()
 await w.get('textarea').setValue('统计全域三小时及 FDR-05 当天走廊落雷')
 await w.get('form').trigger('submit')
 await flushPromises()
 expect(w.get('.compose .follow-up').text()).toContain('18:15–21:15')
 expect(w.get('.follow-up h3').text()).toContain('FDR-05')
 expect(w.get('textarea').attributes('placeholder')).toBe('输入其他时段')
 expect(w.find('.turn .actions').exists()).toBe(false)
 expect(w.find('.method').exists()).toBe(false)
 await w.get('.follow-up .pick').trigger('click')
 await flushPromises()
 expect(requests).toHaveLength(2)
 expect(requests[1]).toMatchObject({message:'全天',context})
 expect(w.find('.follow-up').exists()).toBe(false)
 expect(w.get('.reply').text()).toBe('已完成')
 w.unmount()
})

test('跳过追问保留草稿，恢复后允许自填，刷新也可以继续',async()=>{
 const {w,context,requests}=clarificationPage()
 await w.get('textarea').setValue('原问题')
 await w.get('form').trigger('submit')
 await flushPromises()
 w.unmount()
 const page=historyPage()
 await page.get('.follow-up .write').trigger('click')
 expect(page.get('.follow-up .send').attributes('disabled')).toBeDefined()
 expect(page.get('form textarea').attributes('readonly')).toBeDefined()
 await page.get('.follow-up textarea').setValue('8:00 至 12:00')
 await page.get('.follow-up textarea').trigger('keydown.esc')
 expect(page.find('.follow-up textarea').exists()).toBe(false)
 expect(page.get('form textarea').attributes('readonly')).toBeUndefined()
 await page.get('.write').trigger('click')
 expect((page.get('.follow-up textarea').element as HTMLTextAreaElement).value).toBe('8:00 至 12:00')
 expect((page.get('form textarea').element as HTMLTextAreaElement).value).toBe('')
 expect(page.get('.follow-up .pick').attributes('disabled')).toBeDefined()
 await page.get('.follow-up .skip').trigger('click')
 expect(page.find('.follow-up').exists()).toBe(false)
 expect(requests).toHaveLength(1)
 expect(page.get('.clarify-history').text()).toContain('本轮未执行')
 await page.get('.clarify-history button').trigger('click')
 expect((page.get('.follow-up textarea').element as HTMLTextAreaElement).value).toBe('8:00 至 12:00')
 await page.get('.follow-up .send').trigger('click')
 await flushPromises()
 expect(requests[1]).toMatchObject({message:'8:00 至 12:00',context})
 page.unmount()
})

test('关闭追问后新问题不继承未确认的范围',async()=>{
 const {w,requests}=clarificationPage()
 await w.get('textarea').setValue('原问题')
 await w.get('form').trigger('submit')
 await flushPromises()
 await w.get('.follow-up .close').trigger('click')
 expect(w.get('.clarify-history').text()).toContain('已取消本轮查询')
 expect(w.find('.clarify-history button').exists()).toBe(false)
 expect(requests).toHaveLength(1)
 await w.get('textarea').setValue('另一个问题')
 await w.get('form').trigger('submit')
 await flushPromises()
 expect(requests[1].context).toEqual({})
 w.unmount()
})


const twoQuestions={
 missing:['line_id','time'],line_ids:['FDR-03'],questions:[
  {key:'line_id',label:'线路编号',question:'哪条线路？'},
  {key:'time',label:'实况时间',question:'从何时开始？',hint:'输入开始时间'}
 ]
}
test('跳过先进入下一项，刷新仍在第二项，跳完后结束，可重新补充',async()=>{
 const {w,requests}=clarificationPage(twoQuestions)
 await w.get('textarea').setValue('两项')
 await w.get('form').trigger('submit')
 await flushPromises()
 expect(w.get('.counter').text()).toBe('1 / 2')
 await w.get('.follow-up .skip').trigger('click')
 expect(w.get('.follow-up h3').text()).toBe('从何时开始？')
 w.unmount()
 const page=historyPage()
 expect(page.get('.counter').text()).toBe('2 / 2')
 expect(page.get('.skipped').text()).toContain('线路编号')
 await page.get('.follow-up .skip').trigger('click')
 expect(page.find('.follow-up').exists()).toBe(false)
 expect(page.get('.clarify-history').text()).toContain('已跳过线路编号、实况时间')
 expect(requests).toHaveLength(1)
 await page.get('.clarify-history button').trigger('click')
 expect(page.get('.counter').text()).toBe('1 / 2')
 await page.get('.follow-up .close').trigger('click')
 page.unmount()
 const reload=historyPage()
 expect(reload.find('.follow-up').exists()).toBe(false)
 expect(reload.get('.clarify-history').text()).toContain('已取消')
 reload.unmount()
})

test('跳过必填项再回答下一项，不循环追问，不串入下个问题',async()=>{
 const {w,requests}=clarificationPage(twoQuestions,{missing:['line_id'],question:'哪条线路？'})
 await w.get('textarea').setValue('两项')
 await w.get('form').trigger('submit')
 await flushPromises()
 await w.get('.follow-up .skip').trigger('click')
 await w.get('.follow-up .write').trigger('click')
 await w.get('.editor textarea').setValue('2026-06-23 18:15')
 await w.get('.editor textarea').trigger('keydown.enter',{shiftKey:true})
 await w.get('.editor textarea').trigger('keydown.enter',{isComposing:true})
 expect(requests).toHaveLength(1)
 await w.get('.editor textarea').trigger('keydown.enter')
 await flushPromises()
 expect(requests[1].message).toBe('2026-06-23 18:15')
 expect(w.find('.follow-up').exists()).toBe(false)
 expect(w.findAll('.clarify-history').at(-1)!.text()).toContain('已跳过线路编号')
 await w.get('form textarea').setValue('新问题')
 await w.get('form').trigger('submit')
 await flushPromises()
 expect(requests[2].context).toEqual({})
 w.unmount()
})

test('跳过走廊不会自动查询，确认后只查已知全域，不改写主输入框',async()=>{
 const {w,requests,context}=clarificationPage()
 await w.get('textarea').setValue('全域和走廊')
 await w.get('form').trigger('submit')
 await flushPromises()
 await w.get('form textarea').setValue('暂存的另一个问题')
 await w.get('.follow-up .skip').trigger('click')
 expect(requests).toHaveLength(1)
 await w.get('.partial').trigger('click')
 await flushPromises()
 expect(requests[1].context.observation_windows).toEqual([context.observation_windows[0]])
 expect((w.get('form textarea').element as HTMLTextAreaElement).value).toBe('暂存的另一个问题')
 w.unmount()
})

test('正常回答第一项后保留进度，取消第二项则整轮结束',async()=>{
 const {w,requests}=clarificationPage(twoQuestions,{missing:['time'],question:'从何时开始？'})
 await w.get('textarea').setValue('两项')
 await w.get('form').trigger('submit')
 await flushPromises()
 await w.get('.pick').trigger('click')
 await flushPromises()
 expect(w.get('.counter').text()).toBe('2 / 2')
 await w.get('.close').trigger('click')
 expect(w.find('.follow-up').exists()).toBe(false)
 expect(w.findAll('.clarify-history').at(-1)!.text()).toContain('已取消')
 expect(requests).toHaveLength(2)
 w.unmount()
})

test('用户要求列出超过五个格点时，图表与工具返回的数量一致',()=>{
 const top_cells=Array.from({length:8},(_,i)=>({cell_id:i,probability:0.8-i/10}))
 const w=mount(TraceCharts,{props:{steps:[{tool:'query_grid_probability',args:{top_n:8},result:{ok:true,data:{top_cells}}}]}})
 expect(w.get('figcaption').text()).toContain('前 8 个')
 expect(w.findAll('.cell-row')).toHaveLength(8)
 w.unmount()
})

test('多日分组按北京时间累计，切换时保留首尾局部时段和全部原始帧',async()=>{
 const base=Date.parse('2026-06-01T21:00:00Z')
 const iso=(i:number)=>new Date(base+i*900000).toISOString().slice(0,19)+'+08:00'
 const frames=Array.from({length:120},(_,i)=>({frame_time:iso(i),count:3,positive:2,negative:1}))
 const data={start_time:iso(0).replace('21:00','21:07'),end_time:iso(120),total_strokes:360,frames}
 const days=groupedFrames(frames,'day')
 expect(days.map(d=>[d.count,d.positive,d.negative])).toEqual([[36,24,12],[288,192,96],[36,24,12]])
 const w=mount(TraceCharts,{props:{steps:[{tool:'query_lightning',args:{},result:{ok:true,data}}]}})
 const bars=()=>w.findAll('.columns > div')
 expect(bars()).toHaveLength(30)
 expect(w.get('.time-range').text()).toContain('06-01 21:07 – 06-03 03:00')
 await w.get('select').setValue('day')
 expect(bars()).toHaveLength(3)
 expect(bars()[0].attributes('title')).toContain('06-01 21:07 – 06-02 00:00')
 expect(bars()[1].attributes('title')).toContain('288 次')
 await w.get('select').setValue('quarter')
 expect(bars()).toHaveLength(120)
 expect(frames[0].count).toBe(3)
 expect(groupedFrames([{...frames[0],positive:null},frames[1]],'day')[0].positive).toBeNull()
 w.unmount()
})


test('日末提示按北京时间解释 24:00，与次日 00:00 等价，多个范围只说明一次',()=>{
 const example=savedSession('日末',1)
 const trace=[undefined,'FDR-05'].map(line_id=>({tool:'query_lightning',args:{line_id},result:{ok:true,data:{
  line_id,start_time:'2026-06-01T00:00:00+08:00',end_time:'2026-06-06T00:00:00+08:00',
  total_strokes:0,active_cells:0,positive:0,negative:0,hotspots:[]
 }}}))
 Object.assign(example.turns[0],{trace})
 Object.assign(example.turns[0].reply,{trace})
 localStorage.setItem(historyKey,JSON.stringify([example]))
 const page=historyPage()
 expect(page.get('.reply').text()).toContain('120 小时')
 expect(page.get('.answer-notes').text().split('2026-06-05 24:00 与 2026-06-06 00:00')).toHaveLength(2)
 page.unmount()
})


function saveDetails(query:string,limited?:boolean){
 const sample=savedSession(query,1)
 const item={event_time:'2026-06-23T19:30:08.700+08:00',cell_id:2299,row:32,col:27,polarity:'负闪',current_ka:-7.8}
 const data={start_time:'2026-06-23T19:30:00+08:00',end_time:'2026-06-23T19:45:00+08:00',line_id:null,
  data_version:'v1',is_mock:false,total_strokes:14,hotspots:[],
  detail:{order:'time',sign:null,page:1,size:10,total:14,limited,items:Array(10).fill(item)}}
 const trace=[{tool:'query_lightning',args:{},result:{ok:true,data}}]
 Object.assign(sample.turns[0],{trace})
 Object.assign(sample.turns[0].reply,{trace})
 localStorage.setItem(historyKey,JSON.stringify([sample]))
 return {...data,detail:{...data.detail,page:2,items:Array(4).fill({...item,event_time:'2026-06-23T19:35:52.603+08:00'})}}
}

test('旧会话中前十条是截取结果，不显示页码或额外统计表',()=>{
 saveDetails('当前帧全域落雷明细，按时间顺序列出前十条。')
 const w=historyPage()
 expect(w.findAll('.reply table')).toHaveLength(1)
 expect(w.findAll('.reply tbody tr')).toHaveLength(10)
 expect(w.get('.reply').text()).toContain('前 10 条')
 expect(w.get('.reply').text()).not.toContain('页')
 expect(w.find('.detail-nav').exists()).toBe(false)
 w.unmount()
})

test('在原表翻页，保留草稿和原始记录，复制当前页，拒绝版本不一致的结果',async()=>{
 const second=saveDetails('当前帧全部落雷明细，每页10条',false)
 const original=localStorage.getItem(historyKey)
 const writeText=vi.fn()
 vi.stubGlobal('navigator',{...navigator,clipboard:{writeText}})
 const fetch=vi.fn().mockResolvedValueOnce({ok:true,json:async()=>({ok:true,data:{...second,data_version:'changed'}})})
  .mockResolvedValueOnce({ok:true,json:async()=>({ok:true,data:second})})
 vi.stubGlobal('fetch',fetch)
 const w=historyPage()
 await w.get('form textarea').setValue('新问题')
 const [prev,next]=w.findAll('.detail-nav button')
 expect(prev.attributes('disabled')).toBeDefined()
 await next.trigger('click')
 await flushPromises()
 expect(w.get('[role="alert"]').text()).toContain('保留')
 expect(w.findAll('.reply tbody tr')).toHaveLength(10)
 await next.trigger('click')
 await flushPromises()
 expect(w.findAll('.reply tbody tr')).toHaveLength(4)
 expect(w.get('.reply tbody td').text()).toBe('11')
 expect(next.attributes('disabled')).toBeDefined()
 expect(w.findAll('.turn')).toHaveLength(1)
 expect((w.get('form textarea').element as HTMLTextAreaElement).value).toBe('新问题')
 expect(fetch.mock.calls.map(c=>c[0])).toEqual(Array(2).fill('/api/tools/query_lightning'))
 expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({start_time:second.start_time,end_time:second.end_time,line_id:null,
  detail_order:'time',detail_sign:null,detail_page:2,detail_size:10})
 await w.get('.actions button').trigger('click')
 expect(writeText.mock.calls[0][0]).toContain('19:35:52.603')
 expect(writeText.mock.calls[0][0]).not.toContain('19:30:08.700')
 await prev.trigger('click')
 await flushPromises()
 expect(w.get('.reply tbody td').text()).toBe('1')
 expect(fetch).toHaveBeenCalledTimes(2)
 expect(localStorage.getItem(historyKey)).toBe(original)
 w.unmount()
})
