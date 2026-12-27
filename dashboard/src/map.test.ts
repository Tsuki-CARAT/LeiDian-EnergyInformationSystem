// @vitest-environment jsdom
import {mount} from '@vue/test-utils'
import {afterEach,expect,test,vi} from 'vitest'
import CourseMap from './components/CourseMap.vue'
import type {Frame} from './course'
import {shared,demo} from './fixtures'

afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals()})

function setup(frame:Frame){
 const commands:string[]=[]
 let eventPoint:number[]=[]
 const eventCircles:{x:number;y:number;radius:number;color:string}[]=[]
 let lastArc:number[]=[]
 const contexts=new WeakMap<HTMLCanvasElement,CanvasRenderingContext2D>()
 const makeContext=()=>new Proxy<Record<string,unknown>>({globalAlpha:1},{
  get(target,name:string){
   if(name in target)return target[name]
   return (...args:number[])=>{
    if(name==='arc'&&target.fillStyle==='#d7e0e9')eventPoint=args.slice(0,2)
    if(name==='arc')lastArc=args
    if(name==='fill'&&['#ff5b67','#45c8ff','#ffd36a'].includes(String(target.fillStyle)))eventCircles.push({x:lastArc[0],y:lastArc[1],radius:lastArc[2],color:String(target.fillStyle)})
    if(name==='clearRect'){commands.length=0;eventCircles.length=0}
    const style=name.startsWith('fill')?target.fillStyle:name.startsWith('stroke')?target.strokeStyle:''
    commands.push([name,style,style?target.globalAlpha??1:'',...args].join('/'))
   }
  }
 })
 vi.stubGlobal('Path2D',class {moveTo(){} lineTo(){}})
 vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockImplementation(function(this:HTMLCanvasElement){
  if(!contexts.has(this))contexts.set(this,makeContext() as unknown as CanvasRenderingContext2D)
  return contexts.get(this)!
 })
 vi.spyOn(HTMLCanvasElement.prototype,'getBoundingClientRect').mockReturnValue(new DOMRect(0,0,840,790))
 vi.stubGlobal('PointerEvent',MouseEvent)
 const props={frame,grouped:false,line:frame.lines[0].line_id,cell:null,threshold:.35,sigma:1.2,opacity:.9,layers:Array(5).fill(true)}
 const app=mount(CourseMap,{props})
 const canvas=app.get('canvas')
 canvas.element.setPointerCapture=vi.fn()
 const click=async()=>{
  expect(eventPoint).toHaveLength(2)
  await canvas.trigger('click',{clientX:eventPoint[0],clientY:eventPoint[1]})
  const [id,,point]=app.emitted('select')!.at(-1)!
  expect(id).toBe(2307)
  expect(point).toEqual([2307,null,'08:04:00'])
  expect(frame.probability[Number(id)]).toBeCloseTo(.18)
 }
 return {app,canvas,click,render:()=>commands.join('|'),eventCircles}
}

test('逐格落雷按旋转、缩放、复位后的投影选中，拖动不会触发选择',async()=>{
 const {app,canvas,click}=setup(shared())
 await click()
 await canvas.trigger('pointerdown',{clientX:210,clientY:310})
 await canvas.trigger('pointermove',{clientX:295,clientY:350})
 await canvas.trigger('pointerup')
 await canvas.trigger('click',{clientX:295,clientY:350})
 expect(app.emitted('select')).toHaveLength(1)
 await click()
 await canvas.trigger('wheel',{deltaY:-100})
 await click()
 await app.findAll('button').find(b=>b.text()==='复位视角')!.trigger('click')
 await click()
 expect(app.emitted('select')).toHaveLength(4)
 app.unmount()
})

test.each(['3D地形','平面核验'])('%s 五层独立显隐，平滑、阈值和透明度不改原值',async mode=>{
 const f=demo('1h_24',0,0)
 const before=JSON.stringify(f)
 const {app,render}=setup(f)
 await app.findAll('button').find(b=>b.text()===mode)!.trigger('click')
 const baseline=render()
 for(let i=0;i<5;i++){
  await app.setProps({layers:Array.from({length:5},(_,k)=>k!==i)})
  expect(render()!==baseline,'layer '+i).toBe(true)
  await app.setProps({layers:Array(5).fill(true)})
  expect(render()===baseline).toBe(true)
 }
 for(const [key,value] of [['sigma',2.4],['threshold',.7],['opacity',.3]] as const){
  const previous=render()
  await app.setProps({[key]:value})
  expect(render()!==previous,key).toBe(true)
 }
 expect(JSON.stringify(f)).toBe(before)
 app.unmount()
})
test.each(['3D地形','平面核验'])('%s 正闪、负闪、零电流和同格多事件使用独立有符号事件符号',async mode=>{
 const f=demo('1h_24',0,0)
 f.points=[[2307,null,'08:01:00',12],[2307,null,'08:02:00',-48],[2307,null,'08:03:00',0]]
 const {app,eventCircles}=setup(f)
 await app.findAll('button').find(b=>b.text()===mode)!.trigger('click')
 expect(eventCircles).toHaveLength(3)
 expect(eventCircles.map(e=>e.color).sort()).toEqual(['#45c8ff','#ff5b67','#ffd36a'])
 expect(new Set(eventCircles.map(e=>`${e.x.toFixed(2)},${e.y.toFixed(2)}`)).size).toBe(3)
 expect(Math.max(...eventCircles.map(e=>e.radius))).toBeGreaterThan(Math.min(...eventCircles.map(e=>e.radius)))
 app.unmount()
})

test('悬停格点区分缺少实况、有效零值和恢复后的落雷次数',async()=>{
 const frame:Frame={...shared(),mock:false,verification:null,points:[]}
 const {app,canvas}=setup(frame)
 try{
  await app.findAll('button').find(b=>b.text()==='平面核验')!.trigger('click')
  const hover=async()=>{
   await canvas.trigger('pointermove',{clientX:420,clientY:399})
   return app.get('.hover').text()
  }
  expect(await hover()).toContain('落雷不可用')
  const zeros=()=>Array.from({length:65},()=>Array(71).fill(0))
  const verification={actual_count:zeros(),actual_peak_ka:zeros(),grades:{},
   metrics:{tp:0,fp:0,fn:0,tn:4615,POD:null,FAR:null,CSI:null}}
  await app.setProps({frame:{...frame,verification}})
  expect(await hover()).toContain('落雷 0 次')
  await app.setProps({frame})
  expect(await hover()).toContain('落雷不可用')
  const recovered=structuredClone(verification)
  recovered.actual_count[32][35]=1
  recovered.actual_peak_ka[32][35]=12
  const restored:Frame={...frame,verification:recovered,points:[[2307,null,'08:04:00',12]]}
  await app.setProps({frame:restored})
  expect(await hover()).toContain('落雷 1 次')
 }finally{app.unmount()}
})
