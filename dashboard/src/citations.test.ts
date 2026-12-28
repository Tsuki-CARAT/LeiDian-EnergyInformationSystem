// @vitest-environment jsdom
import {test,expect} from 'vitest'
import {mount} from '@vue/test-utils'
import {nextTick} from 'vue'
import CitedReply from './components/CitedReply.vue'
import {present} from './answer'

test('正文只渲染已知编号，悬停、键盘、点按与 PDF 页码均可用',async()=>{
 const w=mount(CitedReply,{attachTo:document.body,props:{
  body:'**格点概率[E1]** 与作业边界[K3]，未知 [E99] <img src="x">',
  citations:{
   E1:{title:'全域',detail:'峰值 31%',sources:['month.json']},
   K3:{title:'电力安全',detail:'1.2.9',pdf:'NEA-2023',page:10,sources:['NEA-2023.pdf']}
  }
 }})
 const tip=()=>document.querySelector('.source-panel')
 expect(w.findAll('sup button')).toHaveLength(2)
 expect(w.find('img').exists()).toBe(false)
 const e=w.get('[data-cite="E1"]'),k=w.get('[data-cite="K3"]')
 await e.trigger('mouseover')
 expect(tip()?.textContent).toContain('峰值 31%')
 await k.trigger('focusin')
 expect(tip()?.querySelector('a')?.getAttribute('href')).toBe('/api/knowledge/NEA-2023#page=10')
 document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))
 await nextTick()
 expect(tip()).toBeNull()
 await k.trigger('click')
 expect(tip()?.textContent).toContain('1.2.9')
 await w.setProps({body:'新报告'})
 expect(tip()).toBeNull()
 w.unmount()
})

test('答案备注不出现规划器未调用模型或模型响应状态文案',()=>{
 const turn=(planner:string,attempts:number,responses:number)=>present({
  query:'测试',phase:'final',context:{},plan:[],trace:[],elapsed:1,
  reply:{query:'测试',context:{},answer:'已完成研判。',outcome:'answered',trace:[],is_mock:false,
   planner,model_attempts:attempts,model_responses:responses}
 } as any)
 for(const view of [turn('rule',0,0),turn('deepseek',1,0),turn('deepseek',2,2)]){
  const notes=view.notes.join('\n')
  expect(notes).not.toMatch(/未调用大模型|未发送模型请求|模型响应|RulePlanner|DeepSeek 请求失败/)
 }
})
