// @vitest-environment jsdom
import {test,expect,vi,afterEach} from 'vitest'
import {mount,flushPromises} from '@vue/test-utils'
import AskDesk from './components/AskDesk.vue'
import TraceCharts from './components/TraceCharts.vue'
import {beijing} from './course'

afterEach(()=>vi.unstubAllGlobals())

test('切换到问答时读取参数，联合研判的默认起报留出一小时实况',async()=>{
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
  await wrapper.findAll('.prompts button')[6].trigger('click')
  expect(wrapper.get('textarea').element.value).toContain('当前回放帧')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
 }
 await query()
 expect(requests[0]).toMatchObject({context:{},current_frame:currentFrame})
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
