export type Slot={time?:string;frame_time?:string;count:number;positive?:number|null;negative?:number|null}
export type Group='quarter'|'hour'|'day'
export const stampOf=(slot:Slot)=>slot.frame_time??slot.time??''
export const longWindow=(a?:string,b?:string)=>!!a&&!!b&&Date.parse(b)-Date.parse(a)>86400000

// The API returns contiguous Beijing quarter-hours, already clipped to the request.
// Keep their timestamps so the first and last partial groups can be labelled exactly.
export function groupedFrames(frames:Slot[],group:Group):Slot[]{
 if(group==='quarter'||frames.some(f=>!stampOf(f)))return frames
 const bins:Slot[]=[]
 let previous=''
 for(const f of frames){
  const key=stampOf(f).slice(0,group==='day'?10:13)
  const last=bins.at(-1)
  if(!last||key!==previous){
   bins.push({...f})
   previous=key
   continue
  }
  last.count+=f.count
  for(const k of ['positive','negative'] as const){
   const a=last[k],b=f[k]
   last[k]=a==null||b==null?null:a+b
  }
 }
 return bins
}
