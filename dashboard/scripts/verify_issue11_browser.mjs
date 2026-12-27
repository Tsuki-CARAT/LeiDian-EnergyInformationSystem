import {mkdir,writeFile} from 'node:fs/promises'
import {dirname,resolve} from 'node:path'

const origin=process.argv[2]||'http://127.0.0.1:5173/'
const screenshot=resolve(process.argv[3]||'../results/issue11-dashboard-acceptance.png')
const target=await fetch('http://127.0.0.1:9222/json/new?'+encodeURIComponent(origin),{method:'PUT'}).then(r=>r.json())
const ws=new WebSocket(target.webSocketDebuggerUrl)
let nextId=0
const pending=new Map()
let interceptMode=null
ws.onmessage=event=>{
 const message=JSON.parse(event.data)
 if(message.id&&pending.has(message.id)){
  const {resolve,reject}=pending.get(message.id);pending.delete(message.id)
  message.error?reject(Error(message.error.message)):resolve(message.result)
 }else if(message.method==='Fetch.requestPaused'){
  const requestId=message.params.requestId
  if(interceptMode==='unavailable'){
   send('Fetch.fulfillRequest',{requestId,responseCode:503,responseHeaders:[{name:'Content-Type',value:'application/json'}],body:Buffer.from(JSON.stringify({detail:'同窗校验服务暂不可用'})).toString('base64')}).catch(()=>{})
  }else send('Fetch.continueRequest',{requestId}).catch(()=>{})
 }
}
await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject})
function send(method,params={}){const id=++nextId;return new Promise((resolve,reject)=>{pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}))})}
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms))
async function evaluate(expression){const result=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(result.exceptionDetails)throw Error(result.exceptionDetails.exception?.description||result.exceptionDetails.text);return result.result.value}
const checks=[]
const capabilities=await fetch('http://127.0.0.1:8765/api/capabilities').then(r=>r.json())
function beijingIso(value){const ms=typeof value==='number'?value:Date.parse(value);return new Date(ms+8*60*60*1000).toISOString().slice(0,19)+'+08:00'}
try{
 await send('Page.enable');await send('Runtime.enable');await pause(900)
 await evaluate(`(()=>{const b=[...document.querySelectorAll('nav button')].find(x=>x.textContent.includes('冻结预测'));if(!b)throw Error('页面没有冻结预测入口');b.click()})()`)
 await pause(5000)
 for(const product of ['1h_24','3h_8','1h_3h']){
  await evaluate(`(()=>{const p=document.querySelector('[aria-label="产品线"]');if(!p)throw Error('冻结产品控件未显示：'+document.body.innerText.slice(0,350));p.value=${JSON.stringify(product)};p.dispatchEvent(new Event('change',{bubbles:true}))})()`)
  await pause(500)
  const heads=await evaluate(`(()=>[...document.querySelector('[aria-label="预测头"]').options].map(x=>x.value))()`)
  const selectedHeads=[...new Set([heads[0],heads.at(-1)])]
  for(const head of selectedHeads){
   await evaluate(`(()=>{const h=document.querySelector('[aria-label="预测头"]');h.value=${JSON.stringify(head)};h.dispatchEvent(new Event('change',{bubbles:true}))})()`)
   await pause(700)
   const times=await evaluate(`(()=>[...document.querySelector('[aria-label="冻结起报时间"]').options].map(x=>x.textContent.trim()))()`)
   if(times.length<2)throw Error(`${product} head ${head} does not expose two consecutive starts`)
   for(let ti=0;ti<2;ti++){
    await evaluate(`(()=>{const t=document.querySelector('[aria-label="冻结起报时间"]');t.value=${JSON.stringify(String(ti))};t.dispatchEvent(new Event('change',{bubbles:true}))})()`)
    await pause(750)
    const range=capabilities.data.forecast_ranges.find(r=>r.product===product&&r.head===Number(head))
    const frameTime=beijingIso(Date.parse(range.start)+ti*15*60*1000)
    const data=await evaluate(`(async()=>{
     const product=${JSON.stringify(product)},head=${JSON.stringify(Number(head))},time=${JSON.stringify(frameTime)};
     const q=new URLSearchParams({time,product,head:String(head)});
     const response=await fetch('/api/forecast?'+q);const raw=await response.text();let forecast;try{forecast=JSON.parse(raw)}catch{throw Error('forecast response was not JSON '+response.status+' '+raw.slice(0,200)+' URL '+response.url)}if(!response.ok||!forecast.frame)throw Error('frame unavailable '+response.status+' '+JSON.stringify(forecast).slice(0,200));
     const vq=new URLSearchParams({time,product,head:String(head),sidecar_sha256:forecast.meta.sidecar_sha256});
     const vr=await fetch('/api/forecast/verification?'+vq);const vraw=await vr.text();let verification;try{verification=JSON.parse(vraw)}catch{throw Error('verification response was not JSON '+vr.status+' '+vraw.slice(0,200))}if(!vr.ok||verification.source_kind!=='post_event_verification')throw Error('verification unavailable '+vr.status);
     const cellId=2307,row=Math.floor(cellId/71),col=cellId%71;
     const tr=await fetch('/api/tools/query_grid_probability',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({time,forecast:{product,head},cell_id:cellId})});const traw=await tr.text();let tool;try{tool=JSON.parse(traw)}catch{throw Error('agent tool response was not JSON '+tr.status+' '+traw.slice(0,200))}
     if(!tool.ok||tool.data.prob_mean!==forecast.frame.probability_grid[row][col]||tool.data.sidecar_sha256!==forecast.meta.sidecar_sha256)throw Error('agent cell result differs from forecast');
     const label=product==='1h_24'?'1h×24':product==='3h_8'?'3h×8':'1h&3h';
     const page=document.querySelector('.monitor')?.innerText||'';
     if(!page.includes(label)||!page.includes('预测头 '+head)||!page.includes(forecast.meta.model_version)||!page.includes('有效窗')||!page.includes(verification.source_kind))throw Error('page identity/window/source did not update');
     const ranks=[...document.querySelectorAll('.list .risk')].map(x=>x.innerText);if(ranks.length!==forecast.rank.length||!ranks[0]?.includes(forecast.rank[0].line_id))throw Error('visible line rank differs');
     const isZero=verification.actual_count.flat().reduce((a,b)=>a+b,0)===0;
     if(isZero&&!page.includes('同窗实况落雷 0 次'))throw Error('real zero observation is not displayed as zero');
     if(!isZero&&!page.includes('同窗实况落雷 '+verification.actual_count.flat().reduce((a,b)=>a+b,0)+' 次'))throw Error('nonzero observations differ from visible KPI');
     return {product,head,time,validStart:forecast.meta.valid_start,validEnd:forecast.meta.valid_end,model:forecast.meta.model_version,cellId,cellProbability:forecast.frame.probability_grid[row][col],grade:verification.grades.probability[row][col],line:forecast.rank[0].line_id,sidecar:forecast.meta.sidecar_sha256,observationCount:verification.actual_count.flat().reduce((a,b)=>a+b,0),metrics:verification.metrics}
    })()`)
    checks.push(data)
   }
  }
 }
 // Select 3h×8, its last available head and the second start, then click an actual grid cell.
 const cellCheck=await evaluate(`(async()=>{
  const p=document.querySelector('[aria-label="产品线"]');p.value='3h_8';p.dispatchEvent(new Event('change',{bubbles:true}));await new Promise(r=>setTimeout(r,500));
  const h=document.querySelector('[aria-label="预测头"]');h.value=h.options[h.options.length-1].value;h.dispatchEvent(new Event('change',{bubbles:true}));await new Promise(r=>setTimeout(r,650));
  const t=document.querySelector('[aria-label="冻结起报时间"]');t.value='1';t.dispatchEvent(new Event('change',{bubbles:true}));await new Promise(r=>setTimeout(r,700));
  document.querySelectorAll('.map-switch button').forEach(b=>{if(b.textContent.includes('平面核验'))b.click()});await new Promise(r=>setTimeout(r,80));
  const canvas=document.querySelector('.map canvas'),r=canvas.getBoundingClientRect(),x=r.left+(420/840)*r.width,y=r.top+(399/790)*r.height;
  canvas.dispatchEvent(new MouseEvent('click',{bubbles:true,clientX:x,clientY:y}));await new Promise(r=>setTimeout(r,120));
  const detail=document.querySelector('.cell-detail')?.innerText||'';if(!detail.includes('格点 2307')||!detail.includes('预测概率')||!detail.includes('条件次数')||!detail.includes('条件最大绝对电流')||!detail.includes('同窗实况'))throw Error('clicked-cell display is incomplete: '+detail);
  return {cell:detail}
 })()`)
 const displayIsolation=await evaluate(`(()=>{const read=()=>({cell:document.querySelector('.cell-detail')?.innerText||'',lines:[...document.querySelectorAll('.list .risk')].map(x=>x.innerText),metrics:document.querySelector('.metrics')?.innerText||''});const before=read();const inputs=[...document.querySelectorAll('.settings .slider input')];for(const [input,value] of inputs.map((x,i)=>[x,['.95','.2','3'][i]])){input.value=value;input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}))}return new Promise(resolve=>setTimeout(()=>{const after=read();resolve({before,after})},120))})()`)
 if(JSON.stringify(displayIsolation.before)!==JSON.stringify(displayIsolation.after))throw Error('display parameters changed business values')
 const layouts=[]
 for(const [width,height] of [[1920,1080],[1366,768],[2560,1440]]){
  await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});await pause(180)
  const layout=await evaluate(`(()=>{const main=document.querySelector('main'),r=main.getBoundingClientRect();const sides=[...document.querySelectorAll('.monitor aside')].map(a=>({scroll:a.scrollHeight,client:a.clientHeight}));return {width:innerWidth,height:innerHeight,main:[Math.round(r.width),Math.round(r.height)],sides,cell:document.querySelector('.cell-detail')?.innerText||'',metrics:document.querySelector('.metrics')?.innerText||''}})()`)
  if(Math.abs(layout.main[0]-width)>1||Math.abs(layout.main[1]-height)>1||layout.sides.some(x=>x.scroll>x.client+1)||!layout.cell.includes('预测概率')||!layout.metrics.includes('TP'))throw Error('responsive layout clips required content at '+width+'×'+height+': '+JSON.stringify(layout))
  layouts.push({width,height,sidebarsFit:layout.sides.every(x=>x.scroll<=x.client+1),cellDetails:true,metrics:true})
 }
 await send('Emulation.setDeviceMetricsOverride',{width:1920,height:1080,deviceScaleFactor:1,mobile:false});await pause(150)
 // Prove the page clears observation values on 503 while retaining the forecast, then recovers.
 interceptMode='unavailable';await send('Fetch.enable',{patterns:[{urlPattern:'*api/forecast/verification*',requestStage:'Request'}]})
 await evaluate(`(()=>{const t=document.querySelector('[aria-label="冻结起报时间"]');t.dispatchEvent(new Event('change',{bubbles:true}))})()`);await pause(900)
 const unavailable=await evaluate(`(()=>({text:document.querySelector('.monitor')?.innerText||'',stats:document.querySelector('.stats')?.innerText||''}))()`)
 if(!unavailable.text.includes('实况与校验指标不可用')||!unavailable.stats.includes('不可用')||unavailable.stats.includes('同窗实况落雷 0 次'))throw Error('503 must retain prediction and mark observations unavailable')
 interceptMode=null;await send('Fetch.disable');await evaluate(`(()=>{const t=document.querySelector('[aria-label="冻结起报时间"]');t.dispatchEvent(new Event('change',{bubbles:true}))})()`);await pause(900)
 const recovered=await evaluate(`(()=>document.querySelector('.monitor')?.innerText||'')()`)
 if(!recovered.includes('同窗校验'))throw Error('verification did not recover after 503')
 const missing=await evaluate(`(async()=>{const r=await fetch('/api/forecast?time=2026-06-21T21%3A15%3A00%2B08%3A00&product=1h_24&head=1');return {status:r.status,text:await r.text()}})()`)
 if(missing.status<400||missing.text.includes('probability_grid'))throw Error('unexported forecast did not return a clean error')
 const nav=await evaluate(`(()=>{const b=[...document.querySelectorAll('nav button')].find(x=>x.textContent.includes('动态演示'));b.click();return new Promise(resolve=>setTimeout(()=>resolve({pressed:b.getAttribute('aria-pressed'),badge:document.querySelector('.badge').textContent,timeline:!!document.querySelector('.timeline'),label:document.querySelector('.tools')?.innerText||''}),100))})()`)
 if(nav.pressed!=='true'||!nav.badge.includes('MOCK')||!nav.timeline||nav.label.includes('冻结模型'))throw Error('dynamic-demo navigation failed to restore its own state '+JSON.stringify(nav))
 const navCycle=await evaluate(`(async()=>{const buttons=[...document.querySelectorAll('nav button')],sample=buttons.find(x=>x.textContent.includes('团队样例')),ask=buttons.find(x=>x.textContent.includes('智能问答')),demo=buttons.find(x=>x.textContent.includes('动态演示'));sample.click();await new Promise(r=>setTimeout(r,100));const sampleOk=sample.getAttribute('aria-pressed')==='true';ask.click();await new Promise(r=>setTimeout(r,100));const askOk=ask.getAttribute('aria-pressed')==='true';demo.click();await new Promise(r=>setTimeout(r,100));return {sampleOk,askOk,demoOk:demo.getAttribute('aria-pressed')==='true'}})()`)
 if(!navCycle.sampleOk||!navCycle.askOk||!navCycle.demoOk)throw Error('navigation cycle failed '+JSON.stringify(navCycle))
 const shot=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:true});await mkdir(dirname(screenshot),{recursive:true});await writeFile(screenshot,Buffer.from(shot.data,'base64'))
 console.log(JSON.stringify({browser:'Chrome headless CDP',framesChecked:checks.length,checks,clickedCell:cellCheck.cell,displayParameterIsolation:true,verification503:'retained prediction and cleared observations',verificationRecovery:true,missingFrameStatus:missing.status,modeSwitch:nav,navigationCycle:navCycle,layouts,screenshot},null,2))
}finally{ws.close();await fetch('http://127.0.0.1:9222/json/close/'+target.id).catch(()=>{})}
