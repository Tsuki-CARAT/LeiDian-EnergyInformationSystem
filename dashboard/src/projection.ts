export type XY={x:number;y:number}
export type Tile={id:number;corners:XY[];center:XY;depth:number;value:number}

// Coordinates are grid centres, with row increasing north. Rotate the ground
// plane before applying camera elevation, using the same transform for overlays.
export function camera(yaw:number,pitch:number,zoom:number){
 const co=Math.cos(yaw),si=Math.sin(yaw),scale=8.55*zoom
 const cp=Math.cos(pitch),sp=Math.sin(pitch)
 function project(col:number,row:number,h=0){
  const x=col-35,n=row-32
  const depth=x*si-n*co
  return {x:420+(x*co+n*si)*scale,y:430+(depth*sp-h*cp)*scale,depth}
 }
 const north=Math.atan2(si,co*sp)
 return {project,north}
}

export function terrain(field:number[],project:ReturnType<typeof camera>['project']){
 // Adjacent faces share corner heights. This avoids gaps along steep slopes.
 const corners=Array.from({length:72*66},(_,i)=>{
   const col=i%72,row=Math.floor(i/72)
   const a=Math.max(0,col-1),b=Math.min(70,col)
   const s=Math.max(0,row-1)*71,n=Math.min(64,row)*71
   return project(col-.5,row-.5,4*(field[s+a]+field[s+b]+field[n+a]+field[n+b]))
 })
 return field.map((value,id)=>{
   const row=Math.floor(id/71),i=id+row
   const poly=[corners[i],corners[i+1],corners[i+73],corners[i+72]]
   const center=project(id%71,row)
   center.y=poly.reduce((sum,p)=>sum+p.y,0)/4
   return {id,center,corners:poly,depth:center.depth,value}
 })
}

export function pickTile(ordered:Tile[],x:number,y:number){
 // Last painted face wins in case of occlusion.
 for(let i=ordered.length-1;i>=0;i--){
  const {corners,id,center}=ordered[i]
  if(Math.abs(x-center.x)>12)continue
  let inside=false
  for(let j=0;j<4;j++){
   const a=corners[j],b=corners[(j+1)%4]
   if((a.y>y)!==(b.y>y)&&x<(b.x-a.x)*(y-a.y)/(b.y-a.y)+a.x)inside=!inside
  }
  if(inside)return id
 }
 return null
}
