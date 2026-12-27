import {test,expect} from 'vitest'
import {camera,pickTile,terrain} from './projection'

test.each([0,Math.PI/2,-1,Math.PI])('北向与行递增方向一致，倾斜视角可拾取非中心格 %f',yaw=>{
 const {project,north}=camera(yaw,.8,1.3)
 const a=project(35,32),b=project(35,33)
 expect(Math.atan2(b.x-a.x,a.y-b.y)).toBeCloseTo(north)
 if(!yaw)expect(b.y).toBeLessThan(a.y)
 const tiles=terrain(Array(4615).fill(.05),project).sort((a,b)=>a.depth-b.depth)
 for(const id of [0,1270,2307,4614]){
  const {x,y}=tiles.find(t=>t.id===id)!.center
  expect(pickTile(tiles,x,y)).toBe(id)
 }
 expect(pickTile(tiles,-500,-500)).toBeNull()
})
