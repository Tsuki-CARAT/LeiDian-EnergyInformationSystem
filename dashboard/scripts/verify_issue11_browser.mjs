import {mkdir,writeFile} from 'node:fs/promises'
import {dirname,resolve} from 'node:path'

const origin=process.argv[2]||'http://127.0.0.1:5173/'
const screenshot=resolve(process.argv[3]||'../results/issue11-dashboard.png')
const targets=await fetch('http://127.0.0.1:9222/json/new?'+encodeURIComponent(origin),{method:'PUT'}).then(r=>r.json())
const ws=new WebSocket(targets.webSocketDebuggerUrl)
let nextId=0
const pending=new Map()
ws.onmessage=event=>{
 const message=JSON.parse(event.data)
 if(message.id&&pending.has(message.id)){const {resolve,reject}=pending.get(message.id);pending.delete(message.id);message.error?reject(Error(message.error.message)):resolve(message.result)}
}
await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject})
function send(method,params={}){const id=++nextId;return new Promise((resolve,reject)=>{pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}))})}
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms))
async function evaluate(expression){const result=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(result.exceptionDetails)throw Error(result.exceptionDetails.text);return result.result.value}
try{
 await send('Page.enable');await send('Runtime.enable');await pause(1400)
 const start=await evaluate(`(()=>{const b=[...document.querySelectorAll('nav button')].find(x=>x.textContent.includes('冻结预测'));if(!b)throw Error('页面未显示冻结预测入口');b.click();return true})()`)
 await pause(4000)
 const checks=[]
 for(const product of ['1h_24','3h_8','1h_3h']){
  const result=await evaluate(`(async()=>{
   const p=document.querySelector('[aria-label="产品线"]');if(!p)throw Error('产品选择器未渲染：'+document.body.innerText.slice(0,500));p.value=${JSON.stringify(product)};p.dispatchEvent(new Event('change',{bubbles:true}));await new Promise(r=>setTimeout(r,650));
   const h=document.querySelector('[aria-label="预测头"]');if(!h||!h.options.length)throw Error('产品 '+${JSON.stringify(product)}+' 没有冻结头');h.value=h.options[0].value;h.dispatchEvent(new Event('change',{bubbles:true}));await new Promise(r=>setTimeout(r,650));
   const t=document.querySelector('[aria-label="冻结起报时间"]');if(!t||t.options.length<2)throw Error('产品 '+${JSON.stringify(product)}+' 少于两个连续起报');const first=t.options[0].textContent,second=t.options[1].textContent;
   const expectedUrl=()=>{const u=new URL('/api/forecast',location.href);u.searchParams.set('time',t.value);u.searchParams.set('product',p.value);u.searchParams.set('head',h.value);return u};
   t.value=t.options[1].value;t.dispatchEvent(new Event('change',{bubbles:true}));await new Promise(r=>setTimeout(r,850));
   const frameTime=second.replace(' ','T')+':00+08:00';const url=new URL('/api/forecast',location.href);url.searchParams.set('time',frameTime);url.searchParams.set('product',p.value);url.searchParams.set('head',h.value);const response=await fetch(url);const before=await response.json();if(!response.ok||!before.frame)throw Error('直接读取帧失败 '+response.status+' '+url+' '+JSON.stringify(before).slice(0,300));
   for(const [label,value] of [['显示阈值','0.95'],['热力浓度','0.2'],['图像平滑','3']]){const slider=[...document.querySelectorAll('input[type=range]')].find(x=>x.parentElement.textContent.includes(label));if(slider){slider.value=value;slider.dispatchEvent(new Event('input',{bubbles:true}))}}
   await new Promise(r=>setTimeout(r,200));const after=await fetch(url).then(r=>r.json());
   const stable=JSON.stringify([before.frame.probability_grid,before.rank,before.meta])===JSON.stringify([after.frame.probability_grid,after.rank,after.meta]);
   const text=document.querySelector('.monitor')?.innerText||'';if(!text.includes('冻结模型')||!text.includes('同窗校验')||!stable)throw Error('页面帧或显示参数隔离验收失败 '+${JSON.stringify(product)});
   return {product:${JSON.stringify(product)},head:h.value,first,second,stage:before.meta.stage,model:before.meta.model_version,rank:before.rank.length,stable}
  })()`)
  checks.push(result)
 }
 const missing=await evaluate(`(async()=>{const r=await fetch('/api/forecast?time=2026-06-21T21%3A15%3A00%2B08%3A00&product=1h_24&head=1');return {status:r.status,text:await r.text()}})()`)
 if(missing.status<400||missing.text.includes('probability_grid'))throw Error('未导出时段没有被拒绝或泄漏预测数据')
 const shot=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:true});await mkdir(dirname(screenshot),{recursive:true});await writeFile(screenshot,Buffer.from(shot.data,'base64'))
 console.log(JSON.stringify({browser:'Chrome headless CDP',products:checks,missingFrameStatus:missing.status,screenshot},null,2))
}finally{ws.close();await fetch('http://127.0.0.1:9222/json/close/'+targets.id).catch(()=>{})}
