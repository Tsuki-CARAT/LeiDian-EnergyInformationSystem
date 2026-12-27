import {expect,test} from 'vitest'
import {N,blur,demoCatalog,demoDay,forecast,interval,rank,replayFrameForChat,streamFrame,summarise,verify,type Strike} from './data'
import {initial,project,pick} from './surface'

const points:Strike[]=[[2307,5,'08:04:00'],[2307,-10,'08:05:00'],[2,0,'08:05:01'],[3,-40,'08:06:00']]
test('演示目录可确定性生成，不依赖课程观测文件或真实线路身份',()=>{
 const a=demoCatalog(),b=demoCatalog(),day=demoDay(15)
 expect(a).toEqual(b)
 expect(a.lines).toHaveLength(8)
 expect(a.lines.every(l=>l.id.startsWith('模拟线路-'))).toBe(true)
 expect(a.evaluation).toEqual([])
 expect(a.totals).toHaveLength(30*96)
 expect(day.frames).toHaveLength(96)
 expect(day.frames.flat().every(e=>e[0]>=0&&e[0]<N&&Number.isFinite(e[1]))).toBe(true)
 expect(()=>demoDay(31)).toThrow()
})
test('问答只在实时回放有活动帧时携带当前帧时间',()=>{
 const stamp='2026-06-15 12:45'
 expect(replayFrameForChat(false,false,false,stamp)).toBeNull()
 expect(replayFrameForChat(true,false,true,stamp)).toBeNull()
 expect(replayFrameForChat(true,true,false,stamp)).toBeNull()
 expect(replayFrameForChat(true,true,true,stamp)).toBe('2026-06-15T12:45:00+08:00')
})
test('入格计数、正负闪、零值、电流绝对值和分级边界',()=>{
 const s=summarise(points)
 expect([s.positive,s.negative,s.active,s.peak,s.mean]).toEqual([1,2,3,40,13.75])
 expect(s.bins).toEqual([[0,0,1],[1,0,0],[0,1,0],[0,0,0],[0,1,0]])
 expect(s.count[2307]).toBe(2)
})
test('显示平滑不改变原始格点与线路，杆塔按基数加权且故障修正封顶',()=>{
 const prob=new Float64Array(N);prob[1]=.5;prob[2]=.2
 const line={id:'a',kv:10,faults:9,towers:[1,1,2]}
 const smoothed=blur(prob,1.2)
 expect(smoothed[1]).not.toBe(.5)
 const r=rank([line],prob)[0]
 expect(r.score).toBeCloseTo(.48)
 expect([r.exposed,r.level]).toEqual([2,2])
 expect(prob[1]).toBe(.5)
})
test('三种预报的最后一个时段及月末无标签降级',()=>{
 expect([interval(0,23),interval(1,7),interval(2,1)].map(v=>[v.start,v.size])).toEqual([[92,4],[84,12],[0,12]])
 expect(verify(new Float64Array(N),[[]],4)).toBeNull()
 expect(forecast([points],0,4)).toBeNull()
})
test('持续性基线仅使用前四帧，提前量衰减，未来观测只进入校验',()=>{
 const input=[[],[],[],points]
 const a=forecast(input,0,4)!,b=forecast(input,4,4)!
 expect(a.prob[2307]).toBeGreaterThan(b.prob[2307])
 expect(a.strength[2307]).toBe(10)
 const before=a.prob.slice()
 verify(a.prob,[points,points,points,points],4)
 expect(a.prob).toEqual(before)
})
test('原始概率校验的命中、空报与漏报按格而非次数计算',()=>{
 const prob=new Float64Array(N);prob[2307]=.35;prob[11]=.8
 const c=verify(prob,[points,[],[],[]],4)!
 expect([c.hit,c.empty,c.miss,c.pod,c.far,c.csi]).toEqual([1,1,2,1/3,.5,1/4])
})
test('回放只接收同一时窗的入格观测，UTC 转为北京时间并保留毫秒',()=>{
 const frame_time='2026-06-15T00:00:00Z'
 const msg={mode:'observation_replay',status:'playing',frame_index:32,frame_time,observation:{
  schema_version:'observation.frame.v2',frame_time,events:[{in_grid:false},{cell_id:2307,current_ka:-2.1,in_grid:true,event_time:'2026-06-15T00:04:00.002Z'}],
  summary:{in_grid_count:1,out_of_grid_count:1}
 }}
 expect(streamFrame(15,msg).events).toEqual([[2307,-2.1,'08:04:00.002']])
 expect(()=>streamFrame(16,msg)).toThrow()
 expect(()=>streamFrame(15,{...msg,frame_index:33})).toThrow()
})
test('平面北向，旋转、平移及缩放后落雷点优先于网格',()=>{
 const cam=initial()
 expect(project({...cam,flat:true},1,1,0).y).toBeLessThan(project({...cam,flat:true},1,0,0).y)
 for(const c of [cam,{...cam,flat:true},{...cam,yaw:2,zoom:2.2,dx:90,dy:-130}]){
  const p=project(c,35,32,.18)
  const h=pick([{...p,id:1881,r:7},{...p,id:2307,r:5,event:points[0]}],p.x,p.y)
  expect(h?.id).toBe(2307)
 }
})
