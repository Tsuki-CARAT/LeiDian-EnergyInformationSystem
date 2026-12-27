// @vitest-environment jsdom
import {mount} from '@vue/test-utils'
import {expect,test,vi} from 'vitest'
import {nextTick} from 'vue'
import {defineComponent,h,onBeforeUnmount,onMounted} from 'vue'
import sample from '../../model_training/mock/probability_frame.mock.json'
import App from './App.vue'

test('正常样例可以切回三条产品线，切换产品时重置预报时段',async()=>{
 const app=mount(App,{global:{stubs:{CourseMap:true,AskDesk:true}}})
 try{
  const nav=app.findAll('nav button')
  await nav[1].trigger('click')
  expect(app.get('.monitor').text()).toContain('2026-06-01 08:00:00')
  expect(app.find('[role=alert]').exists()).toBe(false)
  await nav[0].trigger('click')
  for(const [value,count] of [['1h_24',24],['3h_8',8],['1h_3h',2]] as const){
   await app.get('[aria-label="产品线"]').setValue(value)
   const head=app.get<HTMLSelectElement>('[aria-label="时段"]')
   expect(head.element.options).toHaveLength(count)
   expect(head.element.value).toBe('0')
   await head.setValue(String(count-1))
   expect(app.get('.stats').text()).toContain('概率峰值')
  }
 }finally{app.unmount()}
})

test('冻结预测读取连续 +08:00 起报，切换后不保留旧帧且不回退 mock',async()=>{
 const meta={frame_time:'2026-06-21T21:30:00+08:00',product:'1h_24',head:1,model_version:'freeze-v1',sidecar_sha256:'abc',valid_start:'2026-06-21T21:30:00+08:00',valid_end:'2026-06-21T22:30:00+08:00',threshold:.05,stage:'frozen',is_mock:false}
 const frame={...sample,is_mock:false,product:'1h_24',frame_time:meta.frame_time,model_version:meta.model_version}
 const urls:string[]=[]
 vi.stubGlobal('fetch',vi.fn(async (input:RequestInfo|URL)=>{
  const url=String(input);urls.push(url)
  if(url.includes('/capabilities'))return new Response(JSON.stringify({ok:true,data:{forecast_ranges:[{product:'1h_24',head:1,start:meta.frame_time,frames:2,stage:'frozen'}]}}))
  if(url.includes('/verification'))return new Response(JSON.stringify({source_kind:'post_event_verification',meta,lightning_points:[],actual_count:Array.from({length:65},()=>Array(71).fill(0)),actual_peak_ka:Array.from({length:65},()=>Array(71).fill(0)),grade_lower_bounds:{probability:[.2,.35,.5],conditional_count:[2,5,10],conditional_peak_ka:[10,30,60]},grades:{probability:Array.from({length:65},()=>Array(71).fill(1)),conditional_count:Array.from({length:65},()=>Array(71).fill(1)),conditional_peak_ka:Array.from({length:65},()=>Array(71).fill(1))},metrics:{tp:0,fp:0,fn:0,tn:4615,POD:null,FAR:null,CSI:null}}))
  if(url.includes('21%3A45%3A00'))return new Response(JSON.stringify({detail:'该时段预测不可用。'}),{status:404})
  return new Response(JSON.stringify({ok:true,meta,frame,rank:[],conditional_count:Array.from({length:65},()=>Array(71).fill(0)),conditional_peak_ka:Array.from({length:65},()=>Array(71).fill(0))}))
 }))
 const app=mountPage()
 try{
  await app.findAll('nav button')[2].trigger('click');await vi.waitFor(()=>expect(app.find('[aria-label="冻结起报时间"]').exists()).toBe(true))
  await vi.waitFor(()=>expect(app.get('.stats').text()).toContain('同窗实况落雷 0 次'))
  expect(app.findAll('[aria-label="冻结起报时间"] option')).toHaveLength(2)
  expect(urls.some(url=>url.includes('time=2026-06-21T21%3A30%3A00%2B08%3A00'))).toBe(true)
  await app.get('[aria-label="冻结起报时间"]').setValue('1')
  await vi.waitFor(()=>expect(app.get('[role=alert]').text()).toContain('该时段预测不可用'))
  expect(app.find('.stats').exists()).toBe(false)
  expect(app.find('[role=alert]').text()).not.toContain('MOCK-LINE')
 }finally{app.unmount();vi.unstubAllGlobals()}
})

test('冻结校验 503 时预测保留、实况 KPI 不冒充零，动态演示可直接返回',async()=>{
 const meta={frame_time:'2026-06-21T21:30:00+08:00',product:'1h_24',head:1,model_version:'freeze-v1',sidecar_sha256:'abc',valid_start:'2026-06-21T21:30:00+08:00',valid_end:'2026-06-21T22:30:00+08:00',threshold:.05,stage:'frozen',is_mock:false}
 const frame={...sample,is_mock:false,product:'1h_24',frame_time:meta.frame_time,model_version:meta.model_version}
 vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{
  const url=String(input)
  if(url.includes('/capabilities'))return new Response(JSON.stringify({ok:true,data:{forecast_ranges:[{product:'1h_24',head:1,start:meta.frame_time,frames:2,stage:'frozen'}]}}))
  if(url.includes('/verification'))return new Response(JSON.stringify({detail:'same-window data unavailable'}),{status:503})
  return new Response(JSON.stringify({ok:true,meta,frame,rank:[],conditional_count:Array.from({length:65},()=>Array(71).fill(0)),conditional_peak_ka:Array.from({length:65},()=>Array(71).fill(0))}))
 }))
 const app=mountPage()
 try{
  const nav=app.findAll('nav button');await nav[2].trigger('click')
  await vi.waitFor(()=>expect(app.get('.monitor').text()).toContain('实况与校验指标不可用'))
  expect(app.get('.stats').text()).toContain('不可用');expect(app.get('.stats').text()).not.toContain('同窗实况落雷 0 次')
  await nav[0].trigger('click')
  expect(nav[0].attributes('aria-pressed')).toBe('true');expect(app.get('.badge').text()).toContain('MOCK');expect(app.find('.timeline').exists()).toBe(true)
  expect(app.get('.monitor .tools').text()).toContain('演示预测头')
 }finally{app.unmount();vi.unstubAllGlobals()}
})

test('离开冻结预测的延迟能力响应不能覆盖动态演示',async()=>{
 let resolveCapabilities!:(response:Response)=>void
 vi.stubGlobal('fetch',vi.fn(()=>new Promise<Response>(resolve=>{resolveCapabilities=resolve})))
 const app=mountPage()
 try{
  const nav=app.findAll('nav button');await nav[2].trigger('click');await nav[0].trigger('click')
  resolveCapabilities(new Response(JSON.stringify({ok:true,data:{forecast_ranges:[{product:'1h_24',head:1,start:'2026-06-21T21:30:00+08:00',frames:2,stage:'frozen'}]}})))
  await nextTick();await new Promise(resolve=>setTimeout(resolve,0))
  expect(nav[0].attributes('aria-pressed')).toBe('true');expect(app.get('.badge').text()).toContain('MOCK');expect(app.find('.timeline').exists()).toBe(true)
 }finally{app.unmount();vi.unstubAllGlobals()}
})

test('切起报期间保留地图实例、线路与有效格点，并以最新帧更新所选线路',async()=>{
 const first='2026-06-21T21:30:00+08:00',second='2026-06-21T21:45:00+08:00'
 const makeMeta=(time:string)=>({frame_time:time,product:'1h_24',head:1,model_version:'freeze-state-test',sidecar_sha256:'digest-'+time,valid_start:time,valid_end:'2026-06-21T22:45:00+08:00',threshold:.35,stage:'frozen',is_mock:false})
 const makePayload=(time:string)=>{const meta=makeMeta(time);return {ok:true,meta,frame:{...sample,is_mock:false,product:'1h_24',frame_time:time,model_version:meta.model_version,lightning_points:[]},rank:[{line_id:'L1',risk_level:'红',risk_score:.8,tower_count:10,exposed_towers:8,tower_prob_mean:.7},{line_id:'L2',risk_level:'橙',risk_score:.5,tower_count:10,exposed_towers:5,tower_prob_mean:.4}],conditional_count:Array.from({length:65},()=>Array(71).fill(1.5)),conditional_peak_ka:Array.from({length:65},()=>Array(71).fill(12))}}
 let resolveSecond!:(response:Response)=>void,mounted=0,unmounted=0
 const mapStub=defineComponent({props:['frame','line','cell'],emits:['select'],setup(props,{emit}){onMounted(()=>mounted++);onBeforeUnmount(()=>unmounted++);return ()=>h('button',{class:'map-state-test',onClick:()=>emit('select',2307,'L2',[2307,null,'06:01:00',-12])},`${props.line}|${props.cell}|${(props.frame as {time:string}).time}`)}})
 vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{
  const url=String(input)
  if(url.includes('/capabilities'))return new Response(JSON.stringify({ok:true,data:{forecast_ranges:[{product:'1h_24',head:1,start:first,frames:2,stage:'frozen'}]}}))
  if(url.includes('/forecast/verification')){const time=url.includes('21%3A45')?second:first,meta=makeMeta(time),zero=Array.from({length:65},()=>Array(71).fill(0));return new Response(JSON.stringify({source_kind:'post_event_verification',meta,lightning_points:[{cell_id:2307,event_time:'2026-06-21T22:01:00Z',current_ka:-12}],actual_count:zero,actual_peak_ka:zero,grade_lower_bounds:{probability:[.2,.35,.5],conditional_count:[2,5,10],conditional_peak_ka:[10,30,60]},grades:{probability:zero.map(row=>row.map(()=>1)),conditional_count:zero.map(row=>row.map(()=>1)),conditional_peak_ka:zero.map(row=>row.map(()=>2))},metrics:{tp:1,fp:0,fn:0,tn:4614,POD:1,FAR:0,CSI:1}}))}
  if(url.includes('21%3A45'))return new Promise<Response>(resolve=>{resolveSecond=resolve})
  return new Response(JSON.stringify(makePayload(first)))
 }))
 const app=mount(App,{global:{stubs:{CourseMap:mapStub,AskDesk:true}}})
 try{
  await app.findAll('nav button')[2].trigger('click');await vi.waitFor(()=>expect(app.find('.map-state-test').exists()).toBe(true))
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

test.each(['line_risks','lightning_points','probability_grid','grid','schema_version','grid.rows','grid.coordinate_origin','model_version'])(
 '缺少 %s 时保留导航和动态演示，团队样例显示字段名', async key=>{
  const target=key.startsWith('grid.')?sample.grid:sample
  const field=key.split('.').at(-1)!
  const saved=Reflect.get(target,field)
  Reflect.deleteProperty(target,field)
  try{
   const app=mount(App,{global:{stubs:{CourseMap:true,AskDesk:true}}})
   try{
    const nav=app.findAll('nav button')
    expect(nav.map(b=>b.text())).toEqual(['动态演示','团队样例','冻结预测','智能问答'])
    expect(app.get('.stats').text()).toContain('概率峰值')
    await app.get('[aria-label="产品线"]').setValue('3h_8')
    expect(app.findAll('[aria-label="时段"] option')).toHaveLength(8)
    await nav[1].trigger('click')
    expect(app.get('[role=alert]').text()).toContain(key)
    expect(app.get('[role=alert]').text()).toContain('缺失')
    await app.get('[role=alert] button').trigger('click')
    expect(app.find('[role=alert]').exists()).toBe(false)
    expect(app.get('.stats').text()).toContain('概率峰值')
   }finally{app.unmount()}
  }finally{Reflect.set(target,field,saved)}
 }
)

const mountPage=()=>mount(App,{global:{stubs:{CourseMap:true,AskDesk:true}}})
const productSelector='[aria-label="产品线"]'

test.each([['1h_24','1h×24'],['3h_8','3h×8'],['1h_3h','1h&3h']])(
 '团队样例的 %s 产品显示为 %s',async (product,label)=>{
  const saved=sample.product
  sample.product=product
  try{
   const app=mountPage()
   try{
    await app.findAll('nav button')[1].trigger('click')
    const select=app.get<HTMLSelectElement>(productSelector).element
    expect(select.disabled).toBe(true)
    expect(select.selectedOptions[0].textContent).toBe(label)
    expect(select.value).toBe(product)
   }finally{app.unmount()}
  }finally{sample.product=saved}
 })

test('回放产品随帧切换，停止后恢复共享样例，动态演示仍可选时段',async()=>{
 let source:EventTarget
 class Replay extends EventTarget{
  constructor(){super();source=this}
  close(){}
 }
 vi.stubGlobal('EventSource',Replay)
 const saved=sample.product
 sample.product='3h_8'
 try{
  const app=mountPage()
  try{
   const nav=app.findAll('nav button')
   await nav[1].trigger('click')
   await app.get('footer .primary').trigger('click')
   const selected=()=>app.get<HTMLSelectElement>(productSelector).element.selectedOptions[0].textContent
   for(const [product,label] of [['1h_3h','1h&3h'],['1h_24','1h×24']]){
    const data=JSON.stringify({frame:{...sample,product},frame_time:sample.frame_time,status:'playing',frame_index:32,frame_count:96})
    source!.dispatchEvent(new MessageEvent('frame',{data}))
    await nextTick()
    expect(selected()).toBe(label)
   }
   await app.get('footer .primary').trigger('click')
   expect(selected()).toBe('3h×8')
   await nav[0].trigger('click')
   for(const [product,count] of [['1h_24',24],['3h_8',8],['1h_3h',2]] as const){
    await app.get(productSelector).setValue(product)
    expect(app.findAll('[aria-label="时段"] option')).toHaveLength(count)
   }
  }finally{app.unmount()}
 }finally{sample.product=saved;vi.unstubAllGlobals()}
})

test.each([
 {value:null,valid:true},{value:'model-v1',valid:true},{value:12,valid:false},
 {value:false,valid:false},{value:{},valid:false},{value:[],valid:false}
])('团队样例校验 model_version=$value',async({value,valid})=>{
 const saved=sample.model_version
 Reflect.set(sample,'model_version',value)
 try{
  const app=mountPage()
  try{
   const nav=app.findAll('nav button')
   expect(app.get('.stats').text()).toContain('概率峰值')
   await nav[1].trigger('click')
   if(valid){
    expect(app.find('[role=alert]').exists()).toBe(false)
    expect(app.get('.monitor').text()).toContain('共享样例')
   }else{
    expect(app.get('[role=alert]').text()).toMatch(/model_version.*类型/)
   }
   await nav[0].trigger('click')
   expect(app.get('.stats').text()).toContain('概率峰值')
  }finally{app.unmount()}
 }finally{Reflect.set(sample,'model_version',saved)}
})
