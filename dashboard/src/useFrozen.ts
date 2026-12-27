import {computed,ref,shallowRef,onBeforeUnmount} from 'vue'
import {beijing,products,type Product} from './course'
import {json,loadFrozenForecast,type ForecastRange,type ForecastView} from './forecast'
import type {Line} from './atlas/data'

export type Catalog={
 version:string;lines:Line[];evaluation:string[][];forecast_ranges:ForecastRange[]
 forecast_error?:string;is_mock:false;frame_counts?:number[]
}
export async function loadCatalog():Promise<Catalog>{
 const {ok,data,error}=await json('/api/dashboard/catalog')
 if(!ok||data?.is_mock!==false||!Array.isArray(data.lines)||!Array.isArray(data.forecast_ranges))
  throw Error(error||'未接入本地数据，请检查网关配置。')
 return data
}

// Only use published origins. Missing periods must not be filled by interpolation.
export function origins(ranges:ForecastRange[],product:Product,head:number){
 return ranges.filter(r=>r.stage==='frozen'&&r.product===product&&r.head===head)
  .flatMap(r=>Array.from({length:r.frames},(_,i)=>
   beijing(new Date(Date.parse(r.start)+i*900000).toISOString()).replace(' ','T')+'+08:00'
  )).sort()
}
export function useFrozen(){
 const catalog=shallowRef<Catalog>(),frame=shallowRef<ForecastView>()
 const product=ref<Product>('1h_24'),head=ref(1),index=ref(0)
 const busy=ref(false),error=ref(''),playing=ref(false),speed=ref(1)
 const ranges=computed(()=>catalog.value?.forecast_ranges.filter(r=>r.stage==='frozen'&&r.frames>0&&Object.hasOwn(products,r.product))||[])
 const options=computed(()=>[...new Set(ranges.value.map(r=>r.product))])
 const heads=computed(()=>[...new Set(ranges.value.filter(r=>r.product===product.value).map(r=>r.head))].sort((a,b)=>a-b))
 const times=computed(()=>origins(ranges.value,product.value,head.value))
 let revision=0,controller:AbortController|undefined,timer:number|undefined
 function pause(){playing.value=false;clearTimeout(timer)}
 function cancel(){
  revision++;controller?.abort();pause();busy.value=false
 }
 function schedule(){
  clearTimeout(timer)
  if(!playing.value)return
  if(index.value>=times.value.length-1){pause();return}
  timer=window.setTimeout(()=>{index.value++;void read()},900/speed.value)
 }
 async function read(){
  const id=++revision
  controller?.abort();controller=new AbortController()
  busy.value=true;error.value=''
  try{
   const when=times.value[index.value]
   if(!when)throw Error('当前时次未发布冻结预测。')
   const f=await loadFrozenForecast(when,product.value,head.value,controller.signal)
   if(id!==revision)return
   const paths=new Map(catalog.value!.lines.map(l=>[l.id,l.towers]))
   if(paths.size!==f.lines.length||new Set(f.lines.map(l=>l.line_id)).size!==paths.size)
    throw Error('冻结风险表与线路目录不一致。')
   for(const l of f.lines){
    const cells=paths.get(l.line_id)
    if(!cells||cells.length!==l.tower_count)throw Error('线路杆塔数与模型风险表不一致。')
    l.cells=cells
   }
   frame.value=f
   schedule()
  }catch(e){
   if(id!==revision)return
   frame.value=undefined;error.value=(e as Error).message;pause()
  }finally{if(id===revision)busy.value=false}
 }
 function select(i:number){
  pause();index.value=i;void read()
 }
 function change(p:Product,h?:number){
  const previous=times.value[index.value]
  product.value=p;head.value=h??heads.value[0]
  select(Math.max(0,times.value.indexOf(previous)))
 }
 async function start(preferred?:string){
  cancel();const id=revision
  busy.value=true;error.value='';frame.value=undefined;catalog.value=undefined
  try{
   const c=await loadCatalog()
   if(id!==revision)return
   catalog.value=c
   if(!options.value.length)throw Error(c.forecast_error||'服务未发布冻结预测，请检查 LIGHTNING_FORECAST_DIR。')
   if(!options.value.includes(product.value))product.value=options.value[0]
   if(!heads.value.includes(head.value))head.value=heads.value[0]
   index.value=preferred?Math.max(0,times.value.indexOf(preferred)):Math.min(index.value,times.value.length-1)
   await read()
  }catch(e){if(id===revision){error.value=(e as Error).message;busy.value=false}}
 }
 function toggle(){
  if(playing.value){pause();return}
  playing.value=true
  if(index.value===times.value.length-1){index.value=0;void read()}else schedule()
 }
 onBeforeUnmount(cancel)
 return {catalog,frame,product,head,index,busy,error,playing,speed,options,heads,times,select,change,start,toggle,pause,cancel}
}
