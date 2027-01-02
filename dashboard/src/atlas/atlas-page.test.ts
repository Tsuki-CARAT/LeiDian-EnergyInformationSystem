// @vitest-environment jsdom
import {mount} from '@vue/test-utils'
import {expect,test,vi} from 'vitest'
import {nextTick} from 'vue'

vi.mock('../useFrozen',async importOriginal=>({
 ...await importOriginal<typeof import('../useFrozen')>(),
 loadCatalog:async()=>({lines:[],version:'test',evaluation:[],forecast_ranges:[]})
}))

vi.mock('./data',async importOriginal=>{
 const actual=await importOriginal<typeof import('./data')>()
 return {
  ...actual,
  loadRange:async()=>({today:{frames:Array.from({length:96},()=>[]),outside:Array(96).fill(0)},previous:[],next:[],version:'test'})
 }
})

class ReplaySource extends EventTarget{
 static current:ReplaySource|undefined
 closed=false
 constructor(public url:string){super();ReplaySource.current=this}
 close(){this.closed=true}
}

test('智能研判不继承待回放、正在回放、已停止或服务结束的旧帧',async()=>{
 const previous=location.href
 window.history.replaceState(null,'','/?live=1&day=2026-06-15&start=0')
 expect(location.search).toContain('live=1')
 vi.stubGlobal('EventSource',ReplaySource)
 const {default:Atlas}=await import('./Atlas.vue')
 const app=mount(Atlas,{global:{stubs:{
  Relief:true,Trend:true,
  AskDesk:{props:['currentFrame'],template:'<div data-testid="current-frame">{{currentFrame || "null"}}</div>'}
 }}})
 try{
  await vi.waitFor(()=>expect(ReplaySource.current,app.text()).toBeDefined())
  const frame=()=>app.get('[data-testid="current-frame"]').text()
  expect(frame()).toBe('null')

  const source=ReplaySource.current!
  const frameTime='2026-06-15T00:00:00+08:00'
  source.dispatchEvent(new MessageEvent('frame',{data:JSON.stringify({
   mode:'observation_replay',is_mock:false,source_kind:'csv_historical_observation',status:'playing',frame_index:0,frame_time:frameTime,
   observation:{schema_version:'observation.frame.v2',frame_time:frameTime,events:[],summary:{in_grid_count:0,out_of_grid_count:0}}
  })}))
  await nextTick()
  expect(frame()).toBe('2026-06-15T00:00:00+08:00')

  source.dispatchEvent(new MessageEvent('end',{data:JSON.stringify({status:'complete'})}))
  await nextTick()
  expect(frame()).toBe('null')

  await app.get('.mast .tabs button:nth-child(4)').trigger('click')
  expect(source.closed).toBe(true)
  expect(frame()).toBe('null')

  await app.get('.mast .tabs button:nth-child(1)').trigger('click')
  await vi.waitFor(()=>expect(ReplaySource.current).not.toBe(source))
  const active=ReplaySource.current!
  active.dispatchEvent(new MessageEvent('frame',{data:JSON.stringify({
   mode:'observation_replay',is_mock:false,source_kind:'csv_historical_observation',status:'playing',frame_index:0,frame_time:frameTime,
   observation:{schema_version:'observation.frame.v2',frame_time:frameTime,events:[],summary:{in_grid_count:0,out_of_grid_count:0}}
  })}))
  await nextTick()
  expect(frame()).toBe('2026-06-15T00:00:00+08:00')
  await app.get('button.play').trigger('click')
  await nextTick()
  expect(active.closed).toBe(true)
  expect(frame()).toBe('null')
  await app.get('.mast .tabs button:nth-child(4)').trigger('click')
  expect(active.closed).toBe(true)
  expect(frame()).toBe('null')
 }finally{
  app.unmount();vi.unstubAllGlobals();window.history.replaceState(null,'',new URL(previous).pathname+new URL(previous).search+new URL(previous).hash)
 }
})

test('默认历史页沿用 main 原版底图入口',async()=>{
 const {default:Atlas}=await import('./Atlas.vue')
 const app=mount(Atlas,{global:{stubs:{Relief:true,Trend:true,AskDesk:true}}})
 try{
  await vi.waitFor(()=>expect(app.find('relief-stub').exists()).toBe(true))
  expect(app.get('relief-stub').attributes('scene')).toBe((await import('./city')).CITY_SCENE)
  expect(app.get('.tabs .active').text()).toBe('历史回放')
  expect(app.get('.identity').text()).toContain('雷迹')
 }finally{app.unmount()}
})

test('问答直达链接保留雷迹四个入口并可回到历史页',async()=>{
 const previous=location.href
 window.history.replaceState(null,'','/#ask')
 const {default:Atlas}=await import('./Atlas.vue')
 const app=mount(Atlas,{global:{stubs:{Relief:true,Trend:true,AskDesk:true}}})
 try{
  expect(app.findAll('.tabs button').map(b=>b.text())).toEqual(['实时监测','历史回放','风险预测','智能研判'])
  expect(app.get('.tabs .active').text()).toBe('智能研判')
  expect(app.find('.baseBar').exists()).toBe(false)
  await app.get('.tabs button:nth-child(2)').trigger('click')
  expect(app.get('.baseBar').text()).toContain('历史观测')
  await vi.waitFor(()=>expect(app.find('relief-stub').exists()).toBe(true))
  expect(app.get('.tabs .active').text()).toBe('历史回放')
 }finally{app.unmount();window.history.replaceState(null,'',previous)}
})

test.each(['local','kafka_flink'])('%s 切页沿用回放连接，锁定后关闭流，继续后断流清空旧值',async sourceMode=>{
 const previous=location.href
 window.history.replaceState(null,'','/?live=1&day=2026-06-15&start=0&source='+sourceMode)
 ReplaySource.current=undefined
 vi.stubGlobal('EventSource',ReplaySource)
 const {default:Atlas}=await import('./Atlas.vue')
 const app=mount(Atlas,{global:{stubs:{
  Relief:true,Trend:true,
  AskDesk:{name:'AskDesk',props:['currentFrame','screen'],template:'<div data-testid="snapshot">{{screen}} {{currentFrame}}</div>'}
 }}})
 try{
  await vi.waitFor(()=>expect(ReplaySource.current).toBeDefined())
  const initial=ReplaySource.current!
  expect(initial.url).toContain('day=2026-06-15')
  await app.get('select[aria-label="观测日期"]').setValue('30')
  await vi.waitFor(()=>expect(ReplaySource.current?.url).toContain('day=2026-06-30'))
  expect(initial.closed).toBe(true)
  const source=ReplaySource.current!
  expect(source.url).toContain(sourceMode==='kafka_flink'?'/api/dashboard/kafka-replay?':'/api/observations/replay?')
  const stamp='2026-06-30T00:00:00+08:00'
  source.dispatchEvent(new MessageEvent('frame',{data:JSON.stringify({
   mode:'observation_replay',is_mock:false,source_kind:'csv_historical_observation',status:'playing',frame_index:0,frame_time:stamp,
   observation:{schema_version:'observation.frame.v2',frame_time:stamp,events:[],summary:{in_grid_count:0,out_of_grid_count:0}}
  })}))
  await nextTick()
  await app.get('.mast .tabs button:nth-child(4)').trigger('click')
  const status=()=>app.get('[data-testid="snapshot"]').text()
  expect(source.closed).toBe(false)
  expect(status()).toBe('following '+stamp)
  const next='2026-06-30T00:15:00+08:00'
  const advance=(s:ReplaySource)=>s.dispatchEvent(new MessageEvent('frame',{data:JSON.stringify({
   mode:'observation_replay',is_mock:false,source_kind:'csv_historical_observation',status:'playing',frame_index:1,frame_time:next,
   observation:{schema_version:'observation.frame.v2',frame_time:next,events:[],summary:{in_grid_count:0,out_of_grid_count:0}}
  })}))
  advance(source)
  await nextTick()
  expect(status()).toBe('following '+next)
  const chat=app.getComponent({name:'AskDesk'})
  chat.vm.$emit('liveControl','lock','')
  await nextTick()
  expect(source.closed).toBe(true)
  expect(status()).toBe('snapshot '+next)
  chat.vm.$emit('liveControl','resume','')
  await nextTick()
  const fresh=ReplaySource.current!
  expect(fresh).not.toBe(source)
  expect(fresh.url).toContain(sourceMode==='kafka_flink'?'/api/dashboard/kafka-replay?':'/api/observations/replay?')
  expect(fresh.url).toContain('start=1')
  expect(status()).toBe('connecting')
  advance(fresh)
  await nextTick()
  expect(status()).toBe('following '+next)
  ;(fresh as any).onerror()
  advance(fresh)
  await nextTick()
  expect(status()).toBe('disconnected')
  expect(fresh.closed).toBe(true)
 }finally{
  app.unmount();vi.unstubAllGlobals();window.history.replaceState(null,'',previous)
 }
})
