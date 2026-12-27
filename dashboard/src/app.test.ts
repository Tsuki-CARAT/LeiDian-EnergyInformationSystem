// @vitest-environment jsdom
import {mount} from '@vue/test-utils'
import {expect,test} from 'vitest'
import sample from '../../model_training/mock/probability_frame.mock.json'
import App from './App.vue'

test.each(['line_risks','lightning_points','probability_grid'] as const)(
 '缺少 %s 时保留导航和动态演示，团队样例显示字段名', async key=>{
  const saved=sample[key]
  Reflect.deleteProperty(sample,key)
  try{
   const app=mount(App,{global:{stubs:{CourseMap:true,AskDesk:true}}})
   try{
    const nav=app.findAll('nav button')
    expect(app.get('.stats').text()).toContain('概率峰值')
    await nav[1].trigger('click')
    expect(app.get('[role=alert]').text()).toContain(key)
    await nav[0].trigger('click')
    expect(app.get('.stats').text()).toContain('概率峰值')
   }finally{app.unmount()}
  }finally{Reflect.set(sample,key,saved)}
 }
)
