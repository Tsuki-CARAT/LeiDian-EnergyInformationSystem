// @vitest-environment jsdom
import {mount} from '@vue/test-utils'
import {expect,test} from 'vitest'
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

test.each(['line_risks','lightning_points','probability_grid','grid','schema_version','grid.rows','grid.coordinate_origin'])(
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
