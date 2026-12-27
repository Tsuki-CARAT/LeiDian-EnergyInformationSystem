import {expect,test} from 'vitest'
import {cluster} from './markers'
import {CITY_SCENE,screen,startCity,zoomCity,cityGrid} from './city'
import {pick} from './surface'
import type {Strike} from './data'

const events:Strike[]=[[0,3,'00:01'],[0,-9,'00:02'],[1,18,'00:03'],[4614,-40,'00:05'],[4614,0,'00:06']]
test('上海底图模式使用统一的场景标识',()=>{
 expect(CITY_SCENE).toBe('上海')
})
test('密集点计数不重不漏，位置取原始最强闪，筛选不改数据',()=>{
 const cam=startCity(),loc=(id:number)=>cityGrid(cam,id)
 const list=cluster(events,loc,0,100)
 expect(list.map(g=>g.count)).toEqual([2,3])
 expect(list[1]).toMatchObject({...loc(1),positive:2,negative:1,peak:events[2]})
 expect(cluster(events,loc,1,100)[0].count).toBe(2)
 expect(cluster(events,loc,-1,100).map(g=>g.count)).toEqual([1,1])
 expect(events).toHaveLength(5)
})
test('放大拆开邻近观测，同格计数保留，点中数字边缘可选中该组',()=>{
 const cam=startCity(),loc=(id:number)=>cityGrid(cam,id)
 zoomCity(cam,12)
 const list=cluster(events,loc,0,100)
 expect(list.map(g=>g.count)).toEqual([2,1,2])
 const g=list[0],hit={...g,id:g.peak[0],event:g.peak,group:g,halfWidth:32,r:14}
 expect(pick([hit],g.x+29,g.y)?.event).toEqual(events[3])
})
test('地图缩放以光标为中心，缩回全市后位置复原，行号向北增加',()=>{
 const cam=startCity(),pos=screen(cam,1220,-1730)
 zoomCity(cam,7,pos.x,pos.y)
 expect(screen(cam,1220,-1730).x).toBeCloseTo(pos.x)
 expect(screen(cam,1220,-1730).y).toBeCloseTo(pos.y)
 expect(cityGrid(cam,71).y).toBeLessThan(cityGrid(cam,0).y)
 zoomCity(cam,.01)
 expect(cam).toEqual(startCity())
})
