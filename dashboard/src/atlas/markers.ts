import type {Strike} from './data'
import type {Hit} from './surface'

export type Group={x:number;y:number;peak:Strike;positive:number;negative:number;count:number}
type Position=(id:number)=>{x:number;y:number}
export function cluster(events:Strike[],position:Position,filter:number,spacing:number){
 const byCell=new Map<number,Group>()
 for(const event of events){
  const [id,v]=event
  if(filter&&Math.sign(v)!==filter)continue
  if(!byCell.has(id)){
   const {x,y}=position(id)
   byCell.set(id,{x,y,peak:event,positive:0,negative:0,count:0})
  }
  const g=byCell.get(id)!
  g.count++
  if(v>0)g.positive++
  if(v<0)g.negative++
  if(Math.abs(v)>Math.abs(g.peak[1]))g.peak=event
 }
 // Start from the strongest original observation. Never invent a centroid event.
 const ordered=[...byCell.values()].sort((a,b)=>Math.abs(b.peak[1])-Math.abs(a.peak[1]))
 const groups:Group[]=[]
 const buckets=new Map<string,Group[]>()
 for(const g of ordered){
  const i=Math.floor(g.x/spacing),j=Math.floor(g.y/spacing)
  let target:Group|undefined,dist=1
  for(let dx=-1;dx<=1;dx++)for(let dy=-1;dy<=1;dy++){
   for(const q of buckets.get((i+dx)+','+(j+dy))||[]){
    const d=((g.x-q.x)/spacing)**2+((g.y-q.y)/(.68*spacing))**2
    if(d<dist){dist=d;target=q}
   }
  }
  if(target){
   target.count+=g.count;target.positive+=g.positive;target.negative+=g.negative
  }else{
   groups.push(g)
   const key=i+','+j
   if(!buckets.has(key))buckets.set(key,[])
   buckets.get(key)!.push(g)
  }
 }
 return groups
}
export function markers(c:CanvasRenderingContext2D,groups:Group[],hits:Hit[]){
 c.save()
 c.textAlign='left';c.textBaseline='middle'
 for(const g of groups){
  const {x,y,peak,count}=g
  if(x<12||y<12||x>1068||y>700)continue
  const color=peak[1]>0?'#ffc568':peak[1]<0?'#66f2f3':'#a6b7cc'
  const size=count>99?18:16
  c.font='600 '+size+'px Bahnschrift,Segoe UI,sans-serif'
  const w=count>1?34+c.measureText(''+count).width:26,h=count>99?32:27
  c.beginPath();c.roundRect(x-w/2,y-h/2,w,h,8)
  c.fillStyle='#071425ef';c.fill()
  c.strokeStyle=color;c.lineWidth=1.45;c.stroke()
  const left=x-w/2+13
  c.beginPath();c.moveTo(left+3,y-9);c.lineTo(left-6,y+1);c.lineTo(left-1,y+1)
  c.lineTo(left-3,y+9);c.lineTo(left+6,y-2);c.lineTo(left+1,y-2);c.closePath()
  c.fillStyle=color;c.fill()
  if(count>1){c.fillStyle='#f5fbff';c.fillText(''+count,left+11,y+1)}
  hits.push({x,y,id:peak[0],r:h/2+3,halfWidth:w/2,event:peak,group:g})
 }
 c.restore()
}
