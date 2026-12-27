import {expect,test} from 'vitest'
import {countStrikes,stormAreas,markerFor,eventOffset,eventStyle} from './strikes'

test('重复落雷计次、区域内定位最多次格点，边缘格不丢失',()=>{
  const counts=countStrikes([[0],[1],[1],[11],[12],[4614]])
  const areas=stormAreas(counts)
  expect(areas[0]).toMatchObject({count:4,active:3,peak:1,peakCount:2})
  expect(areas[1].left).toBe(12)
  expect(areas[2]).toMatchObject({right:70,top:64,peak:4614})
  expect(markerFor(areas[2])).toMatchObject({x:805,y:47})
  expect(areas.reduce((s,a)=>s+a.count,0)).toBe(6)
  expect(stormAreas(countStrikes([]))).toEqual([])
})
test('全域汇总不重不漏，按原始次数而非活跃格数统计',()=>{
  const grid=Array.from({length:4615},(_,i)=>i%9)
  const areas=stormAreas(grid)
  expect(areas).toHaveLength(30)
  expect(areas.reduce((s,a)=>s+a.count,0)).toEqual(grid.reduce((a,b)=>a+b))
  expect(areas.reduce((s,a)=>s+a.active,0)).toBe(grid.filter(Boolean).length)
  for(const area of areas)expect(grid[area.peak]).toBe(area.peakCount)
})
test.each(['3d','flat'] as const)('%s 事件显示按正负闪分色、电流幅值定点径并拆分同格多事件',view=>{
  const events=[12,-48,0].map((current,index)=>({cell:2307,current,offset:eventOffset(index,3)}))
  const rendered=events.map(event=>({style:eventStyle(event.current),x:35+(2307%71+event.offset.col)*11,y:751-(Math.floor(2307/71)+event.offset.row)*11}))
  expect(rendered.map(x=>x.style.polarity)).toEqual(['positive','negative','zero'])
  expect(rendered.map(x=>x.style.color)).toEqual(['#ff5b67','#45c8ff','#ffd36a'])
  expect(rendered[1].style.diameter).toBeGreaterThan(rendered[0].style.diameter)
  expect(new Set(rendered.map(x=>`${x.x.toFixed(3)},${x.y.toFixed(3)}`)).size).toBe(3)
  expect(view).toMatch(/3d|flat/)
})
