// @vitest-environment jsdom
import {test,expect,vi,afterEach} from 'vitest'
import {mount,flushPromises} from '@vue/test-utils'
import AskDesk from './components/AskDesk.vue'
import TraceCharts from './components/TraceCharts.vue'
import {beijing} from './course'

afterEach(()=>vi.unstubAllGlobals())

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
