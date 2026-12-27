import {blur,N,signed,type Strike,type Line} from './data'
import {cluster,markers,type Group} from './markers'
export type Camera={yaw:number;pitch:number;zoom:number;dx:number;dy:number;flat:boolean}
export const initial=():Camera=>({yaw:-.31,pitch:.57,zoom:1,dx:0,dy:0,flat:false})
export type MapLine=Line & {score?:number;level?:number}
export type View={raw:Float64Array;events:Strike[];lines:MapLine[];active:string;layers:boolean[];sigma:number;opacity:number;threshold:number;prob:Float64Array|null;focus:number|null;filter:number;metric:number;selected:Strike|null}
export type Hit={x:number;y:number;id:number;event?:Strike;line?:string;r:number;group?:Group;halfWidth?:number}
export const colors=['#101e37','#173e77','#116bc2','#0abac7','#52ebd6','#dee883','#ffb33e','#ff6d37','#ff4253']
const stops=colors.map(s=>[1,3,5].map(k=>parseInt(s.slice(k,k+2),16)))
export const clamp=(t:number,low=0,high=1)=>Math.max(low,Math.min(high,t))
function tint(t:number,light:number){
 const v=clamp(t)*7.999,i=Math.floor(v),w=v-i
 const ch=(n:number)=>Math.round((stops[i][n]*(1-w)+stops[i+1][n]*w)*light)
 return 'rgb('+ch(0)+','+ch(1)+','+ch(2)+')'
}
export function project(cam:Camera,x:number,y:number,z:number){
 const {flat,yaw,pitch,dx,dy,zoom}=cam
 const a=flat?0:yaw,c=Math.cos(a),s=Math.sin(a),k=(flat?8.35:11.05)*zoom
 return {x:540+dx+((x-35)*c-(y-32)*s)*k,y:(flat?350:399)+dy-((x-35)*s+(y-32)*c)*k*(flat?1:Math.sin(pitch))-z*(flat?0:186*Math.cos(pitch))*zoom}
}
type Pt={x:number;y:number}
export function draw(c:CanvasRenderingContext2D,v:View,cam:Camera,grouped=true){
 const hits:Hit[]=[]
 const {layers}=v
 c.setTransform(c.canvas.width/1080,0,0,c.canvas.height/712,0,0)
 c.clearRect(0,0,1080,712)
 const field=blur(v.raw,v.sigma)
 const max=Math.max(...field,.00001)
 const data=field.map(n=>{
  const norm=v.metric===1?n:Math.log1p(n*90/max)/Math.log(91)
  return layers[0]?clamp(norm*(v.threshold===0?1:clamp(norm/v.threshold))):0
 })
 function pt(x:number,y:number){
  const i=clamp(x,0,70),j=clamp(y,0,64),cell=Math.floor(i)+71*Math.floor(j)
  const d=i%1,e=j%1
  const val=(data[cell]*(1-d)+(data[cell+1]||0)*d)*(1-e)+((data[cell+71]||0)*(1-d)+(data[cell+72]||0)*d)*e
  // Leave room for the controls above high-probability plateaus on the far edge.
  return {...project(cam,x,y,v.prob?val*.76:val),val}
 }
 function stroke(points:Pt[],color:string,w=1,fill=''){
  c.beginPath()
  points.forEach((p,i)=>i?c.lineTo(p.x,p.y):c.moveTo(p.x,p.y))
  if(fill){c.closePath();c.fillStyle=fill;c.fill()}
  if(w){c.lineWidth=w;c.strokeStyle=color;c.stroke()}
 }
 function dot(p:Pt,r:number,color:string,edge='',w=1){
  c.beginPath();c.arc(p.x,p.y,r,0,Math.PI*2);c.fillStyle=color;c.fill()
  if(edge){c.strokeStyle=edge;c.lineWidth=w;c.stroke()}
 }
 function glow(p:Pt,r:number,col:string){
  const g=c.createRadialGradient(p.x,p.y,0,p.x,p.y,r)
  g.addColorStop(0,col);g.addColorStop(1,'transparent')
  c.fillStyle=g;c.fillRect(p.x-r,p.y-r,2*r,2*r)
 }
 const base=(i:number,j:number)=>project(cam,i,j,0)
 const corners=[base(-.5,-.5),base(70.5,-.5),base(70.5,64.5),base(-.5,64.5)]
 if(!cam.flat){
  for(let i=0;i<4;i++){
   const a=corners[i],b=corners[(i+1)%4]
   if(a.x>b.x)continue
   const drop=(p:Pt)=>({x:p.x,y:p.y+13})
   stroke([a,b,drop(b),drop(a)],'#47719488',1,'#0c2237')
   stroke([drop(a),drop(b)],'#52bef655',1)
  }
 }
 stroke(corners,'#5f9dc9aa',1.6,'#0d1e32')
 for(let j=0;j<=66;j++){
  const y=j-.5,x=j-.5
  const col=j%5?'#37628754':'#40759f99'
  if(j<=65)stroke([base(-.5,y),base(70.5,y)],col,.8)
  stroke([base(x,-.5),base(x,64.5)],col,.8)
 }
 for(let i=67;i<=71;i++)stroke([base(i-.5,-.5),base(i-.5,64.5)],'#37628754',.8)
 const far=Math.cos(cam.flat?0:cam.yaw)>0,right=Math.sin(cam.flat?0:cam.yaw)>0
 const sub=2,cols=71*sub,rows=65*sub
 const row=(y:number)=>Array.from({length:cols+1},(_,i)=>pt(i/sub-.5,y))
 let prev=row(far?64.5:-.5)
 c.save()
 c.globalAlpha=v.opacity
 if(layers[0])for(let j=1;j<=rows;j++){
  const current=row(far?64.5-j/sub:j/sub-.5)
  for(let k=0;k<cols;k++){
   const i=right?cols-k-1:k
   const a=prev[i],b=prev[i+1],d=current[i],e=current[i+1]
   const value=(a.val+b.val+d.val+e.val)/4
   if(value<.009)continue
   const shade=cam.flat?1:clamp(.97+(b.val-a.val)*1.45+(d.val-a.val)*1.22,.55,1.2)
   const col=tint(v.metric===1?Math.sqrt(value):value,shade)
   stroke([a,b,e,d],col,1.15,col)
   if(!cam.flat){
    stroke([d,e],j%2?'#c5faff30':'#c5faff63',.72)
    if(!(i%2))stroke([a,d],'#b2f2ff3d',.62)
   }
  }
  prev=current
 }
 c.restore()
 c.font='13px Consolas,monospace';c.textAlign='center';c.fillStyle='#7490ab'
 for(let i=0;i<=70;i+=10){
  const p=base(i,far?-2:66)
  if(p.y<641)c.fillText(''+i,p.x,p.y+6)
  if(i<=60){const q=base(right?-2:72,i);c.fillText(''+i,q.x,q.y+3)}
 }
 const position=(id:number)=>pt(id%71,Math.floor(id/71))
 for(const id of data.keys()){
  const {x,y}=position(id)
  hits.push({x,y,id,r:cam.zoom*8})
 }
 function line(l:MapLine,active:boolean){
  const ids=l.towers.filter((v,i,a)=>!i||v!==a[i-1])
  const path=ids.map(position)
  const col=active?'#fff199':'#aa99ef'
  if(path.length>1){
   stroke(path,'#071224dd',active?6:3.6);stroke(path,col,active?3:1.5)
  }
  path.forEach((p,i)=>{
   if(active||path.length===1){
    c.fillStyle=col;c.fillRect(p.x-3,p.y-3,6,6)
   }
   hits.push({...p,id:ids[i],r:6,line:l.id})
   if(i){
    const q=path[i-1],n=Math.ceil(Math.hypot(q.x-p.x,q.y-p.y)/7)
    for(let k=1;k<n;k++)hits.push({x:q.x+(p.x-q.x)*k/n,y:q.y+(p.y-q.y)*k/n,id:ids[i],r:6,line:l.id})
   }
  })
 }
 if(layers[1])v.lines.forEach(l=>line(l,false))
 const active=v.lines.find(l=>l.id===v.active)
 if(layers[2]&&active)line(active,true)
 if(layers[3]&&v.prob)for(const id of new Set(v.lines.flatMap(l=>l.towers)))if(v.prob[id]>=.35){
  const p=position(id);dot(p,5,'#ff604d','#fff2cb',1.5)
 }
 const groups=new Map<number,Strike>()
 if(layers[4])for(const event of v.events){
  const [id,ka]=event
  if(v.filter&&Math.sign(ka)!==v.filter)continue
  const key=id*3+1+Math.sign(ka)
  if(!groups.has(key)||Math.abs(groups.get(key)![1])<Math.abs(ka))groups.set(key,event)
 }
 const pts=[...groups.values()].sort((a,b)=>Math.abs(a[1])-Math.abs(b[1]))
 const location=(ev:Strike)=>{
  const p=position(ev[0]),sign=Math.sign(ev[1])
  if(groups.has(ev[0]*3+1-sign)&&sign)p.x+=sign*2.4
  return p
 }
 if(grouped&&layers[4])markers(c,cluster(v.events,position,v.filter,cam.zoom<1.35?119:85),hits)
 else for(const ev of pts){
  const p=location(ev),v=ev[1],col=v>0?'#ffd27a':v<0?'#79eeff':'#eee'
  const r=clamp(.85+Math.sqrt(Math.abs(v))*.32,1.2,5.6)*clamp(cam.zoom,.8,1.6)
  if(r>3.5)glow(p,r*3,col+'77')
  dot(p,r+1.5,'#031629',col,1.25)
  stroke([{x:p.x-r*.64,y:p.y},{x:p.x+r*.64,y:p.y}],col,1.4)
  if(v>0)stroke([{x:p.x,y:p.y-r*.64},{x:p.x,y:p.y+r*.64}],col,1.4)
  hits.push({...p,id:ev[0],event:ev,r:r+4})
 }
 const labels:Pt[]=[]
 const highlighted=v.selected?[v.selected]:grouped?[]:[pts.findLast(ev=>ev[1]<0),pts.findLast(ev=>ev[1]>0)]
 if(layers[4])for(const ev of highlighted){
  if(!ev||v.filter&&Math.sign(ev[1])!==v.filter)continue
  const p=location(ev),col=ev[1]>0?'#ffd27a':'#85eeff'
  if(p.x<0||p.y<0||p.x>1080||p.y>712)continue
  const side=p.x<255?1:p.x>805?-1:ev[1]>0?-1:1
  const x=p.x+side*174
  let y=clamp(p.y-95,108,599)
  if(labels.some(l=>Math.abs(l.x-x)<155&&Math.abs(l.y-y)<50))y+=64
  labels.push({x,y})
  glow(p,24,col+'90');dot(p,9,'#03162770',col,1.6);dot(p,4,col)
  stroke([p,{x:p.x+side*54,y},{x,y}],col,1.35)
  c.beginPath();c.roundRect(x-69,y-19,138,38,7);c.fillStyle='#0a1b2df5';c.fill();c.strokeStyle=col+'ae';c.stroke()
  c.fillStyle=col;c.font='bold 18px Consolas,monospace';c.fillText(signed(ev[1])+' kA',x,y+6)
  hits.push({x,y,id:ev[0],event:ev,r:22})
 }
 if(v.focus!==null){
  const p=position(v.focus);dot(p,14,'#0000','#fff',1.8)
 }
 return hits
}
export function pick(hits:Hit[],x:number,y:number){
 let best:Hit|undefined,n=Infinity
 for(const h of hits){
  if(h.group&&Math.abs(x-h.x)<=h.halfWidth!&&Math.abs(y-h.y)<=h.r)return h
  const distance=Math.hypot(x-h.x,y-h.y)
  const score=distance-(h.event?30:h.line?14:0)
  if(distance<h.r&&score<n){best=h;n=score}
 }
 return best
}
