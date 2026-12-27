import {afterEach,expect,test,vi} from 'vitest'
import sample from '../../model_training/mock/probability_frame.mock.json'
import {loadForecastRanges,loadFrozenForecast} from './forecast'
const meta={frame_time:'2026-06-21T21:30:00Z',product:'1h_24',head:1,model_version:'freeze-v1',sidecar_sha256:'abc123',valid_start:'2026-06-21T21:30:00Z',valid_end:'2026-06-21T22:30:00Z',threshold:.35,stage:'frozen',is_mock:false}
const grid=Array.from({length:65},()=>Array(71).fill(.1))
const frame={...sample,is_mock:false,product:'1h_24',frame_time:meta.frame_time,model_version:meta.model_version,probability_grid:grid,line_risks:[]}
const actual=grid.map(r=>r.map(()=>0));actual[0][1]=1
const actualPeak=grid.map(r=>r.map(()=>0));actualPeak[0][1]=12
const check={source_kind:'post_event_verification',meta,lightning_points:[{row:0,col:1,cell_id:1,event_time:'2026-06-21T22:01:00Z',current_ka:-12}],actual_count:actual,actual_peak_ka:actualPeak,grade_lower_bounds:{probability:[.2,.35,.5],conditional_count:[2,5,10],conditional_peak_ka:[10,30,60]},grades:{probability:grid,conditional_count:grid,conditional_peak_ka:grid},metrics:{tp:1,fp:2,fn:3,tn:4,POD:.25,FAR:.5,CSI:.2}}
const ranked=[{line_id:'L1',risk_level:'橙',risk_score:.4,tower_count:12,exposed_towers:3,tower_prob_mean:.31}]
const frozenPayload=()=>({ok:true,meta,frame,rank:ranked,conditional_count:grid,conditional_peak_ka:grid})
afterEach(()=>vi.unstubAllGlobals())
test('只接受 frozen capability 并把 65×71 帧与同窗校验映射到视图',async()=>{
 vi.stubGlobal('fetch',vi.fn(async url=>{
  if(String(url).includes('capabilities'))return new Response(JSON.stringify({ok:true,data:{forecast_ranges:[{product:'1h_24',head:1,start:meta.frame_time,frames:2,stage:'frozen'},{product:'3h_8',head:1,start:meta.frame_time,frames:1,stage:'draft'}]}}))
  return new Response(JSON.stringify(frozenPayload()))
 }))
 const ranges=await loadForecastRanges();expect(ranges).toHaveLength(1);expect(ranges[0].stage).toBe('frozen')
 vi.stubGlobal('fetch',vi.fn(async url=>String(url).includes('/verification')?new Response(JSON.stringify(check)):new Response(JSON.stringify(frozenPayload()))))
 const result=await loadFrozenForecast(meta.frame_time,'1h_24',1)
 expect(result.probability).toHaveLength(4615);expect(result.points[0]).toEqual([1,null,'06:01:00',-12]);expect(result.gradeLowerBounds).toEqual(check.grade_lower_bounds);expect(result.lines[0]).toMatchObject({risk_level:'橙',tower_count:12,exposed_towers:3})
 expect(result.verification?.metrics).toEqual(check.metrics)
 expect(String(vi.mocked(fetch).mock.calls[1][0])).toContain('sidecar_sha256=abc123')
})
test('版本不一致时保留预测并清空实况指标',async()=>{
 vi.stubGlobal('fetch',vi.fn(async url=>String(url).includes('/verification')?new Response(JSON.stringify({...check,meta:{...meta,sidecar_sha256:'wrong'}})):new Response(JSON.stringify(frozenPayload()))))
 const result=await loadFrozenForecast(meta.frame_time,'1h_24',1)
 expect(result.probability).toHaveLength(4615);expect(result.points).toEqual([]);expect(result.verification).toBeNull();expect(result.verificationError).toContain('版本不一致')
})
test('缺失预测接口时拒绝 mock fallback',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify({detail:'该时段预测不可用。'}),{status:404})))
 await expect(loadFrozenForecast(meta.frame_time,'1h_24',1)).rejects.toThrow(/不可用/)
})
test('校验 503 保留预测并标记实况不可用，随后恢复成功',async()=>{
 vi.stubGlobal('fetch',vi.fn(async url=>String(url).includes('/verification')?new Response(JSON.stringify({detail:'校验不可用'}),{status:503}):new Response(JSON.stringify(frozenPayload()))))
 const unavailable=await loadFrozenForecast(meta.frame_time,'1h_24',1)
 expect(unavailable.probability).toHaveLength(4615);expect(unavailable.verification).toBeNull();expect(unavailable.points).toEqual([]);expect(unavailable.verificationError).toContain('不可用')
 vi.stubGlobal('fetch',vi.fn(async url=>String(url).includes('/verification')?new Response(JSON.stringify({...check,lightning_points:[],actual_count:grid.map(r=>r.map(()=>0)),actual_peak_ka:grid.map(r=>r.map(()=>0)),metrics:{tp:0,fp:0,fn:0,tn:4615,POD:null,FAR:null,CSI:null}})):new Response(JSON.stringify(frozenPayload()))))
 const recovered=await loadFrozenForecast(meta.frame_time,'1h_24',1)
 expect(recovered.verification?.actual_count.flat().reduce((a,b)=>a+b,0)).toBe(0);expect(recovered.points).toEqual([]);expect(recovered.verification?.metrics.tp).toBe(0)
})
test('校验版本错配清空实况、等级和指标并保留预测帧',async()=>{
 vi.stubGlobal('fetch',vi.fn(async url=>String(url).includes('/verification')?new Response(JSON.stringify({...check,meta:{...meta,sidecar_sha256:'different'}})):new Response(JSON.stringify(frozenPayload()))))
 const result=await loadFrozenForecast(meta.frame_time,'1h_24',1)
 expect(result.probability).toHaveLength(4615);expect(result.verification).toBeNull();expect(result.points).toEqual([]);expect(result.verificationError).toContain('版本不一致')
})
