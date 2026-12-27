// @vitest-environment jsdom
import {mount} from '@vue/test-utils'
import {expect,test,vi} from 'vitest'
import {nextTick} from 'vue'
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
    expect(nav.map(b=>b.text())).toEqual(['动态演示','团队样例','智能问答'])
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
