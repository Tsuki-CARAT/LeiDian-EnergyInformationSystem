import {test,expect} from 'vitest'
import raw from '../../model_training/mock/probability_frame.mock.json'
import {adapt} from './course'
import {shared,demo} from './fixtures'
test('团队 JSON、格点和缺失值',()=>{
 const f=shared()
 expect(f.probability).toEqual(raw.probability_grid.flat())
 expect(f.points[0]).toEqual([2307,null,'08:04:00'])
 expect(f.lines[0].cells).toEqual([])
 expect(()=>adapt({...raw,probability_grid:[]})).toThrow(/概率场/)
 expect(()=>adapt({...raw,lightning_points:[{...raw.lightning_points[0],cell_id:5}]})).toThrow(/格点/)
})
test('演示帧、产品、时间步与线路',()=>{
 for(const [p,h] of [['1h_24',23],['3h_8',7],['1h_3h',1]] as const){
  const f=demo(p,95,h)
  expect(f.mock).toBe(true)
  expect(f.probability.length).toBe(4615)
  expect(f.probability).not.toEqual(demo(p,94,h).probability)
  expect(f.probability).not.toEqual(demo(p,95,0).probability)
  expect(f.lines.every(l=>l.cells.every(id=>id>=0&&id<4615))).toBe(true)
 }
})
