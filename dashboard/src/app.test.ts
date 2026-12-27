// @vitest-environment jsdom
import {mount} from '@vue/test-utils'
import {expect,test,vi} from 'vitest'
import {nextTick} from 'vue'
import {defineComponent,h,onBeforeUnmount,onMounted} from 'vue'
import sample from '../../model_training/mock/probability_frame.mock.json'
import App from './App.vue'
import {origins} from './useFrozen'

function mountPage(){return mount(App,{global:{stubs:{CourseMap:true,AskDesk:true}}})}
test('默认只接受本地目录，网关返回模拟能力时不显示统计或样例',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify({ok:true,data:{is_mock:true,lines:[],forecast_ranges:[]}}))))
 const app=mountPage()
 try{
  await vi.waitFor(()=>expect(app.get('[role=alert]').text()).toContain('本地数据'))
  expect(app.find('.stats').exists()).toBe(false)
  expect(app.text()).not.toMatch(/DEMO-|MOCK/)
 }finally{app.unmount();vi.unstubAllGlobals()}
})
test('冻结预测读取连续 +08:00 起报，切换后不保留旧帧且不回退 mock',async()=>{
 const meta={frame_time:'2026-06-21T21:30:00+08:00',product:'1h_24',head:1,model_version:'freeze-v1',sidecar_sha256:'abc',valid_start:'2026-06-21T21:30:00+08:00',valid_end:'2026-06-21T22:30:00+08:00',threshold:.05,stage:'frozen',is_mock:false}
 const frame={...sample,is_mock:false,product:'1h_24',frame_time:meta.frame_time,model_version:meta.model_version}
 const urls:string[]=[]
 vi.stubGlobal('fetch',vi.fn(async (input:RequestInfo|URL)=>{
  const url=String(input);urls.push(url)
  if(url.includes('/dashboard/catalog'))return new Response(JSON.stringify({ok:true,data:{is_mock:false,lines:[],forecast_ranges:[{product:'1h_24',head:1,start:meta.frame_time,frames:2,stage:'frozen'}]}}))
  if(url.includes('/verification'))return new Response(JSON.stringify({source_kind:'post_event_verification',meta,lightning_points:[],actual_count:Array.from({length:65},()=>Array(71).fill(0)),actual_peak_ka:Array.from({length:65},()=>Array(71).fill(0)),grade_lower_bounds:{probability:[.2,.35,.5],conditional_count:[2,5,10],conditional_peak_ka:[10,30,60]},grades:{probability:Array.from({length:65},()=>Array(71).fill(1)),conditional_count:Array.from({length:65},()=>Array(71).fill(1)),conditional_peak_ka:Array.from({length:65},()=>Array(71).fill(1))},metrics:{tp:0,fp:0,fn:0,tn:4615,POD:null,FAR:null,CSI:null}}))
  if(url.includes('21%3A45%3A00'))return new Response(JSON.stringify({detail:'该时段预测不可用。'}),{status:404})
  return new Response(JSON.stringify({ok:true,meta,frame,rank:[],conditional_count:Array.from({length:65},()=>Array(71).fill(0)),conditional_peak_ka:Array.from({length:65},()=>Array(71).fill(0))}))
 }))
 const app=mountPage()
 try{
  await app.findAll('nav button')[2].trigger('click');await vi.waitFor(()=>expect(app.find('[aria-label="冻结起报时间"]').exists()).toBe(true))
  await vi.waitFor(()=>expect(app.get('.stats').text()).toContain('同窗实况落雷 0 次'))
  expect(app.findAll('[aria-label="冻结起报时间"] option')).toHaveLength(2)
  const before=urls.filter(u=>u.includes('/api/forecast?')).length
  await app.get('footer button').trigger('click')
  await vi.waitFor(()=>expect(urls.filter(u=>u.includes('/api/forecast?')).length).toBeGreaterThan(before))
  expect(urls.some(url=>url.includes('time=2026-06-21T21%3A30%3A00%2B08%3A00'))).toBe(true)
  await app.get('[aria-label="冻结起报时间"]').setValue('1')
  await vi.waitFor(()=>expect(app.get('[role=alert]').text()).toContain('该时段预测不可用'))
  expect(app.find('.stats').exists()).toBe(false)
  expect(app.find('[role=alert]').text()).not.toContain('MOCK-LINE')
 }finally{app.unmount();vi.unstubAllGlobals()}
})

test('冻结校验 503 时预测保留、实况 KPI 不冒充零，问答切回仍保持缺失状态',async()=>{
 const meta={frame_time:'2026-06-21T21:30:00+08:00',product:'1h_24',head:1,model_version:'freeze-v1',sidecar_sha256:'abc',valid_start:'2026-06-21T21:30:00+08:00',valid_end:'2026-06-21T22:30:00+08:00',threshold:.05,stage:'frozen',is_mock:false}
 const frame={...sample,is_mock:false,product:'1h_24',frame_time:meta.frame_time,model_version:meta.model_version}
 vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{
  const url=String(input)
  if(url.includes('/dashboard/catalog'))return new Response(JSON.stringify({ok:true,data:{is_mock:false,lines:[],forecast_ranges:[{product:'1h_24',head:1,start:meta.frame_time,frames:2,stage:'frozen'}]}}))
  if(url.includes('/verification'))return new Response(JSON.stringify({detail:'same-window data unavailable'}),{status:503})
  return new Response(JSON.stringify({ok:true,meta,frame,rank:[],conditional_count:Array.from({length:65},()=>Array(71).fill(0)),conditional_peak_ka:Array.from({length:65},()=>Array(71).fill(0))}))
 }))
 const app=mountPage()
 try{
  const nav=app.findAll('nav button');await nav[2].trigger('click')
  await vi.waitFor(()=>expect(app.get('.monitor').text()).toContain('实况与校验指标不可用'))
  expect(app.get('.stats').text()).toContain('不可用');expect(app.get('.stats').text()).not.toContain('同窗实况落雷 0 次')
  await nav[3].trigger('click')
  expect(nav[3].attributes('aria-pressed')).toBe('true')
  await nav[2].trigger('click')
  expect(app.get('.stats').text()).toContain('不可用')
 }finally{app.unmount();vi.unstubAllGlobals()}
})

test('切起报期间保留地图实例、线路与有效格点，并以最新帧更新所选线路',async()=>{
 const first='2026-06-21T21:30:00+08:00',second='2026-06-21T21:45:00+08:00'
 const makeMeta=(time:string)=>({frame_time:time,product:'1h_24',head:1,model_version:'freeze-state-test',sidecar_sha256:'digest-'+time,valid_start:time,valid_end:'2026-06-21T22:45:00+08:00',threshold:.35,stage:'frozen',is_mock:false})
 const makePayload=(time:string)=>{const meta=makeMeta(time);return {ok:true,meta,frame:{...sample,is_mock:false,product:'1h_24',frame_time:time,model_version:meta.model_version,lightning_points:[]},rank:[{line_id:'L1',risk_level:'红',risk_score:.8,tower_count:10,exposed_towers:8,tower_prob_mean:.7},{line_id:'L2',risk_level:'橙',risk_score:.5,tower_count:10,exposed_towers:5,tower_prob_mean:.4}],conditional_count:Array.from({length:65},()=>Array(71).fill(1.5)),conditional_peak_ka:Array.from({length:65},()=>Array(71).fill(12))}}
 let resolveSecond!:(response:Response)=>void,mounted=0,unmounted=0
 const mapStub=defineComponent({props:['frame','line','cell'],emits:['select'],setup(props,{emit}){onMounted(()=>mounted++);onBeforeUnmount(()=>unmounted++);return ()=>h('button',{class:'map-state-test',onClick:()=>emit('select',2307,'L2',[2307,null,'22:01:00',-12])},`${props.line}|${props.cell}|${(props.frame as {time:string}).time}`)}})
 vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{
  const url=String(input)
  if(url.includes('/dashboard/catalog'))return new Response(JSON.stringify({ok:true,data:{is_mock:false,lines:['L1','L2'].map(id=>({id,towers:Array(10).fill(2307)})),forecast_ranges:[{product:'1h_24',head:1,start:first,frames:2,stage:'frozen'}]}}))
  if(url.includes('/forecast/verification')){const time=url.includes('21%3A45')?second:first,meta=makeMeta(time),zero=Array.from({length:65},()=>Array(71).fill(0));return new Response(JSON.stringify({source_kind:'post_event_verification',meta,lightning_points:[{cell_id:2307,event_time:'2026-06-21T22:01:00+08:00',current_ka:-12}],actual_count:zero,actual_peak_ka:zero,grade_lower_bounds:{probability:[.2,.35,.5],conditional_count:[2,5,10],conditional_peak_ka:[10,30,60]},grades:{probability:zero.map(row=>row.map(()=>1)),conditional_count:zero.map(row=>row.map(()=>1)),conditional_peak_ka:zero.map(row=>row.map(()=>2))},metrics:{tp:1,fp:0,fn:0,tn:4614,POD:1,FAR:0,CSI:1}}))}
  if(url.includes('21%3A45'))return new Promise<Response>(resolve=>{resolveSecond=resolve})
  return new Response(JSON.stringify(makePayload(first)))
 }))
 const app=mount(App,{global:{stubs:{CourseMap:mapStub,AskDesk:true}}})
 try{
  await app.findAll('nav button')[2].trigger('click');await app.findAll('nav button')[2].trigger('click');await vi.waitFor(()=>expect(app.find('.map-state-test').exists()).toBe(true))
  const frozenMounts=mounted,frozenUnmounts=unmounted
  await app.get('.map-state-test').trigger('click');await nextTick()
  expect(app.get('.cell-detail').text()).toContain('负闪 -12.0 kA');expect(app.get('.hint h3').text()).toContain('L2');expect(mounted).toBe(frozenMounts)
  await app.get('[aria-label="冻结起报时间"]').setValue('1')
  await vi.waitFor(()=>expect(app.get('[role=status]').text()).toContain('正在读取冻结帧'))
  expect(app.get('.cell-detail').text()).toContain('格点 2307');expect(app.get('.hint h3').text()).toContain('L2');expect(mounted).toBe(frozenMounts);expect(unmounted).toBe(frozenUnmounts)
  expect(app.get('.cell-detail').text()).not.toContain('事件不可用')
  await app.get('[aria-label="冻结起报时间"]').setValue('0')
  await vi.waitFor(()=>expect(app.get('.monitor .tools').text()).toContain('2026-06-21 21:30:00'))
  resolveSecond(new Response(JSON.stringify(makePayload(second))))
  await new Promise(resolve=>setTimeout(resolve,0))
  expect(app.get('.monitor .tools').text()).toContain('2026-06-21 21:30:00')
  expect(app.get('.hint h3').text()).toContain('L2');expect(app.get('.cell-detail').text()).toContain('格点 2307');expect(app.get('.cell-detail').text()).toContain('负闪 -12.0 kA');expect(mounted).toBe(frozenMounts)
 }finally{app.unmount();vi.unstubAllGlobals()}
})

test('合并同一预测头的多段起报，不填补断档，不混用其他头或验证帧',()=>{
 const r={product:'1h_24' as const,head:1,stage:'frozen',start:'2026-06-23T00:00:00+08:00',frames:2,count_available:true,intensity_available:true}
 const last='2026-06-23T23:45:00+08:00'
 expect(origins([{...r,start:last,frames:1},r,{...r,head:2},{...r,stage:'validation'}],'1h_24',1))
  .toEqual([r.start,'2026-06-23T00:15:00+08:00',last])
})
