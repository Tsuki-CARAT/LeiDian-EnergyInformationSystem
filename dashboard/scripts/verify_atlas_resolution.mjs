// Run from the project root with both Atlas services running. Uses an isolated headless profile.
import {spawn,execFileSync} from 'node:child_process'
import {mkdirSync, mkdtempSync, writeFileSync, existsSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {createHash} from 'node:crypto'
import {setTimeout as pause} from 'node:timers/promises'
const exe=[process.env.ProgramFiles,process.env['ProgramFiles(x86)'],process.env.LOCALAPPDATA].filter(Boolean).flatMap(root=>['Google/Chrome/Application/chrome.exe','Microsoft/Edge/Application/msedge.exe'].map(p=>join(root,p))).find(existsSync)
if(!exe) throw Error('Chrome or Edge required')
const out='results/atlas_resolution/'+new Date().toISOString().replace(/\D/g,'').slice(0,14)
mkdirSync(out,{recursive:true})
console.log(out)
const child=spawn(exe,['--headless=new','--remote-debugging-pipe','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-extensions','--user-data-dir='+mkdtempSync(join(tmpdir(),'atlas-layout-')),'about:blank'],{windowsHide:true,stdio:['ignore','ignore','ignore','pipe','pipe']})
const pending=new Map()
let id=0,sessionId,buf='',current
child.stdio[4].setEncoding('utf8')
child.stdio[4].on('data',chunk=>{
 buf+=chunk
 for(let pos;(pos=buf.indexOf('\0'))>=0;){
  const m=JSON.parse(buf.slice(0,pos)); buf=buf.slice(pos+1)
  if(m.id)pending.get(m.id)?.(m)
  if(current && m.sessionId===sessionId){
   if(m.method==='Runtime.exceptionThrown')current.errors.push(m.params.exceptionDetails.exception?.description||m.params.exceptionDetails.text)
   if(m.method==='Network.responseReceived'){
    const r=m.params.response,u=new URL(r.url)
    if(u.pathname.startsWith('/api/'))current.requests.push([u.pathname+u.search,r.status])
   }
  }
 }
})
function send(method,params={},sid=sessionId){
 const n=++id
 return new Promise((resolve,reject)=>{
  const t=setTimeout(()=>reject(Error('timeout '+method)),20000)
  pending.set(n,m=>{clearTimeout(t);pending.delete(n);m.error?reject(Error(m.error.message)):resolve(m.result)})
  child.stdio[3].write(JSON.stringify({id:n,method,params,sessionId:sid||undefined})+'\0')
 })
}
async function js(expr){
 const r=await send('Runtime.evaluate',{expression:expr,returnByValue:true,awaitPromise:true})
 if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text)
 return r.result.value
}
async function wait(expr,ms=25000){
 const end=Date.now()+ms
 while(Date.now()<end){if(await js(expr))return;await pause(180)}
 throw Error('未满足 '+expr+' '+await js('document.body.innerText.slice(0,280)'))
}
async function click(selector){
 const xy=await js('('+((s)=>{
  const e=document.querySelector(s)
  if(!e||e.disabled)throw Error('不可操作 '+s)
  const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2
  if(!e.contains(document.elementFromPoint(x,y)))throw Error('遮挡 '+s)
  return {x,y}
 }).toString()+')('+JSON.stringify(selector)+')')
 for(const type of ['mousePressed','mouseReleased'])await send('Input.dispatchMouseEvent',{type,...xy,button:'left',clickCount:1})
 await pause(180)
}
function layout(){
 const q=s=>document.querySelector(s),all=s=>Array.from(document.querySelectorAll(s))
 const ask=!!q('.assistant .live-main')&&!q('.panes')
 const boxes={},issues=[],clipping=[],controls=[]
 const rect=e=>e.getBoundingClientRect()
 const label=e=>e.getAttribute('aria-label')||e.title||e.innerText?.trim().slice(0,22)||e.className
 const groups=[['.mast','.identity','.mast .tabs','.system'],...(ask?[['.assistant','.prompts','.assistant article','.compose','textarea','.live-panel']]:[['.kpis','.panes','.transport','.baseBar'],['.panes>.stack:first-child','.center','.panes>.stack:last-child','.center canvas','.datePicker','.sequence','.speedBox']])]
 const outside=r=>r.left < -1||r.top < -1||r.right>innerWidth+1||r.bottom>innerHeight+1
 for(const s of ['#atlas',...groups.flat()]){
  const e=q(s)
  if(!e||!e.clientWidth){issues.push('未显示 '+s);continue}
  const r=rect(e)
  boxes[s]=[r.left,r.top,r.width,r.height].map(Math.round)
  if(outside(r))issues.push('越界 '+s)
 }
 for(const s of ['.mast>div','.mast .tabs button','.kpi','.panes>div','.stack>.tile','.transport>div','.assistant>.box']){
  const a=all(s).filter(e=>e.offsetWidth)
  a.forEach((e,i)=>{
   const r=rect(e)
   if(outside(r))issues.push('越界 '+s+i)
   for(const other of a.slice(i+1)){
    const b=rect(other)
    if(Math.min(r.right,b.right)-Math.max(r.left,b.left)>2&&Math.min(r.bottom,b.bottom)-Math.max(r.top,b.top)>2)issues.push('重叠 '+s+i)
   }
  })
 }
 for(const e of all('#atlas button, #atlas select, #atlas input, #atlas textarea')){
  if(!e.offsetWidth||e.disabled||getComputedStyle(e).visibility==='hidden')continue
  const r=rect(e),x=r.x+r.width/2,y=r.y+r.height/2
  let scroll=false
  for(let p=e.parentElement;p&&p.id!=='atlas';p=p.parentElement){
   const b=rect(p)
   if(/auto|scroll/.test(getComputedStyle(p).overflowY)&&(y<b.top||y>b.bottom))scroll=true
  }
  if(scroll)continue
  if(!e.contains(document.elementFromPoint(x,y)))issues.push('中心不可点击 '+label(e))
  controls.push(label(e))
 }
 for(const e of all('.mast,.kpi,.tile,.sectionTitle,.footNote,.stamp,.live-clock,.compose,.query-tabs,.baseBar,.rankLegend,.verifyGrid,.mapMode,.live-controls,.legend,.prompts,.system,button')){
  if(!e.clientWidth)continue
  const s=getComputedStyle(e)
  const dx=e.scrollWidth-e.clientWidth,dy=e.scrollHeight-e.clientHeight
  if((dx>2&&!/auto|scroll/.test(s.overflowX))||(dy>2&&!/auto|scroll/.test(s.overflowY)))clipping.push([e.className||label(e),dx,dy,s.overflow])
 }
 return {width:innerWidth,height:innerHeight,stamp:q('.system .stamp')?.innerText,mode:q('.tabs .active')?.innerText,
  source:q('.system .status')?.innerText,metrics:all('.kpi').map(e=>e.innerText),boxes,controls,issues,clipping,
  mapLabels:all('.center button').map(label),live:q('.live-state')?.innerText}
}
const report={started:new Date().toISOString(),git:execFileSync('git',['rev-parse','HEAD'],{encoding:'utf8'}).trim(),runs:[]}
function save(){writeFileSync(out+'/checks.json',JSON.stringify(report,null,2))}
async function snap(name){
 await js('document.fonts.ready.then(()=>true)')
 await pause(480)
 const data=await js('('+layout.toString()+')()')
 const png=Buffer.from((await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:false})).data,'base64')
 const file=current.port+'-'+current.w+'x'+current.h+'-'+name+'.png'
 writeFileSync(out+'/'+file,png)
 if(png.readUInt32BE(16)!==current.w||png.readUInt32BE(20)!==current.h||data.width!==current.w||data.height!==current.h)throw Error('截图尺寸不符')
 current.pages[name]={...data,file,sha256:createHash('sha256').update(png).digest('hex')}
 console.log(file,data.stamp,JSON.stringify(data.issues.slice(0,5)),JSON.stringify(data.clipping.slice(0,6)))
 save()
}
const tab=i=>click('.mast .tabs button:nth-child('+i+')')
async function check(port,w,h){
 current={port,w,h,pages:{},requests:[],errors:[],actions:[]}
 report.runs.push(current)
 const {targetId}=await send('Target.createTarget',{url:'about:blank'},null)
 sessionId=(await send('Target.attachToTarget',{targetId,flatten:true},null)).sessionId
 try{
  await send('Page.enable');await send('Runtime.enable');await send('Network.enable')
  await send('Emulation.setDeviceMetricsOverride',{width:w,height:h,mobile:false,deviceScaleFactor:1})
  const url='http://127.0.0.1:'+port+'/?live=1&day=2026-06-15&start=48&speed=0.5'+(port===8877?'&source=kafka_flink':'')+'#atlas'
  await send('Page.navigate',{url})
  await wait("document.querySelector('.panes .center canvas') && !document.querySelector('.blank')",60000)
  await snap('live')
  await tab(4)
  await wait("document.querySelector('.query-tabs button:nth-child(2)')")
  if(!await js("document.querySelector('.live-main')"+'!==null'))await click('.query-tabs button:nth-child(2)')
  await wait("document.querySelector('.live-main')?.innerText.includes('锁定')")
  await click('.live-main')
  await wait("document.querySelector('.live-main')?.innerText.includes('继续')")
  const clock=await js("document.querySelector('.live-clock').innerText")
  await snap('ask')
  await pause(1400)
  if(clock!==await js("document.querySelector('.live-clock').innerText"))throw Error('锁定时间变化')
  await click('.compose textarea')
  await send('Input.insertText',{text:'当前时段有多少次落雷？'})
  await wait("document.querySelector('.compose textarea').value.includes('落雷') && !document.querySelector('.compose .primary').disabled")
  await click('.compose form button[type=button]')
  await wait("document.querySelector('.compose textarea').value===''")
  await click('.live-main')
  await wait("document.querySelector('.live-state')?.innerText.includes('跟随') && document.querySelector('.live-clock')?.innerText!=="+JSON.stringify(clock),50000)
  current.actions.push('跟随、锁帧、输入与清空、续播推进')
  await tab(2)
  await wait("document.querySelector('.mapMode') && document.querySelector('.polarity')")
  const old=await js("document.querySelector('.system .stamp').innerText")
  await click('button[title="下一帧"]')
  await wait("document.querySelector('.system .stamp').innerText!=="+JSON.stringify(old))
  await click('button[title="上一帧"]')
  await wait("document.querySelector('.system .stamp').innerText==="+JSON.stringify(old))
  await click('.mapMode button:nth-child(2)')
  await wait("document.querySelector('.mapMode button:nth-child(2)').classList.contains('on')")
  await click('.mapMode button:first-child')
  current.actions.push('历史前后帧、极性筛选与恢复')
  await snap('history')
  await tab(3)
  await wait("document.querySelector('.verifyGrid') && document.querySelector('.ranking button')",45000)
  await snap('forecast')
  await click('.mapMode button:nth-child(2)')
  await wait("document.querySelector('.mapMode button:nth-child(2)').classList.contains('on')")
  await click('.comparison .more')
  await wait("document.querySelector('.dialog .evalTable')")
  await click('.dialog button[title="关闭"]')
  await wait("!document.querySelector('.dialog')")
  current.actions.push('概率切换次数、打开和关闭模型评估')
 }catch(e){
  current.errors.push(String(e));console.log(String(e).slice(0,390))
  console.log(await js("document.body.innerText.slice(0,450)").catch(()=>''));await snap('error').catch(()=>{})
 }finally{
  await send('Target.closeTarget',{targetId},null);sessionId=undefined;save()
 }
}
try{
 report.browser=(await send('Browser.getVersion')).product
 console.log(report.browser)
 for(const port of [8877,8876])for(const [w,h] of [[1366,768],[1920,1080],[2560,1440]]){
  await check(port,w,h)
  if(!current.pages.live)throw Error('请检查 '+out+'/checks.json')
 }
 report.finished=new Date().toISOString();save()
}finally{await send('Browser.close',{},null).catch(()=>{})}
