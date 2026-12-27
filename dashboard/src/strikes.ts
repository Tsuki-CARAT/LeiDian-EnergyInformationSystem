// Display only. Forecast verification always uses the original 2 km cells.
export type StormArea = {
  left:number; bottom:number; right:number; top:number
  count:number; active:number; peak:number; peakCount:number
}

export function countStrikes(points:ReadonlyArray<readonly [number,...unknown[]]>){
  const counts=new Array<number>(71*65).fill(0)
  for(const [id] of points) counts[id]++
  return counts
}

export function stormAreas(counts:readonly number[]){
  const areas=new Map<number,StormArea>()
  counts.forEach((count,id)=>{
    if(!count)return
    const col=id%71,row=Math.floor(id/71)
    const left=col-col%12,bottom=row-row%13
    const key=bottom*71+left
    const area=areas.get(key)??{
      left,bottom,right:Math.min(left+11,70),top:bottom+12,
      count:0,active:0,peak:id,peakCount:count
    }
    area.count+=count
    area.active++
    if(count>area.peakCount){area.peak=id;area.peakCount=count}
    areas.set(key,area)
  })
  return [...areas.values()]
}

export type Marker={x:number;y:number;width:number;area:StormArea}
export type EventStyle={color:string;diameter:number;polarity:'positive'|'negative'|'zero'|'unknown'}
export type EventOffset={col:number;row:number}
export function eventStyle(currentKa:number|null|undefined):EventStyle{
  if(currentKa===null||currentKa===undefined||!Number.isFinite(currentKa))return {color:'#d7e0e9',diameter:6,polarity:'unknown'}
  const magnitude=Math.abs(currentKa)
  return {color:currentKa>0?'#ff5b67':currentKa<0?'#45c8ff':'#ffd36a',diameter:Math.max(5,Math.min(15,5+Math.sqrt(magnitude)*.8)),polarity:currentKa>0?'positive':currentKa<0?'negative':'zero'}
}
export function eventOffset(index:number,count:number):EventOffset{
  if(count<=1)return {col:0,row:0}
  const angle=2*Math.PI*index/count-Math.PI/2
  return {col:.36*Math.cos(angle),row:.36*Math.sin(angle)}
}
export function markerFor(area:StormArea):Marker{
  const single=area.active===1
  const col=single?area.peak%71:(area.left+area.right)/2
  const row=single?Math.floor(area.peak/71):(area.bottom+area.top)/2
  const width=area.count===1?24:36+String(area.count).length*11
  const x=35+col*11,y=751-row*11
  return {x,y,width,area}
}

export function drawStrikes(c:CanvasRenderingContext2D,counts:number[],group:boolean){
  c.save()
  const markers:Marker[]=[]
  if(group){
    const bolt=new Path2D('M2 -10 L-7 1 H-1 L-3 10 L7 -2 H1 L4 -10 Z')
    c.font='bold 18px Segoe UI'
    c.textAlign='center'
    c.textBaseline='middle'
    for(const area of stormAreas(counts)){
      const marker=markerFor(area)
      const {x,y,width}=marker
      markers.push(marker)
      const single=area.count===1
      c.save()
      c.translate(x,y)
      c.beginPath()
      c.roundRect(-width/2,-14,width,28,8)
      c.shadowColor='#03132299';c.shadowBlur=7
      c.fillStyle='#07192cf2';c.fill();c.shadowBlur=0
      c.strokeStyle='#ffdc80';c.lineWidth=1.3;c.stroke()
      if(!single){
        c.fillStyle='#fff7df';c.fillText(String(area.count),10,0)
        c.translate(14-width/2,0)
      }
      c.fillStyle='#ffd463';c.fill(bolt)
      c.restore()
    }
  }else{
    // Exact grid footprints. Floors keep low-count cells legible on the heatmap.
    const max=Math.max(...counts,1)
    counts.forEach((n,id)=>{
      if(!n)return
      const x=35+id%71*11,y=751-Math.floor(id/71)*11
      const size=3+6*Math.sqrt(n/max)
      c.fillStyle='#ffdc77';c.strokeStyle='#35230e';c.lineWidth=1
      c.fillRect(x-size/2,y-size/2,size,size)
      c.strokeRect(x-size/2,y-size/2,size,size)
    })
  }
  c.restore()
  return markers
}
