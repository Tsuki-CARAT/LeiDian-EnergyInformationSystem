// @vitest-environment jsdom
import {mount} from '@vue/test-utils'
import {afterEach,expect,test,vi} from 'vitest'
import CourseMap from './components/CourseMap.vue'
import {shared,demo,type Frame} from './course'

afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals()})

function setup(frame:Frame){
 const commands:string[]=[]
 let gold:number[]=[]
 const contexts=new WeakMap<HTMLCanvasElement,CanvasRenderingContext2D>()
 const makeContext=()=>new Proxy<Record<string,unknown>>({globalAlpha:1},{
  get(target,name:string){
   if(name in target)return target[name]
   return (...args:number[])=>{
    if(name==='fillRect'&&target.fillStyle==='#ffdc77'){
     const [x,y,w,h]=args
     gold=[x+w/2,y+h/2]
    }
    if(name==='clearRect')commands.length=0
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
  expect(gold).toHaveLength(2)
  await canvas.trigger('click',{clientX:gold[0],clientY:gold[1]})
  const [id,,point]=app.emitted('select')!.at(-1)!
  expect(id).toBe(2307)
  expect(point).toEqual([2307,null,'08:04:00'])
  expect(frame.probability[Number(id)]).toBeCloseTo(.18)
 }
 return {app,canvas,click,render:()=>commands.join('|')}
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
