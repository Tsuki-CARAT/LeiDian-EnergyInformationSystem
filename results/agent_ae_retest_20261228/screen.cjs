const {chromium}=require(process.env.USERPROFILE+'/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/.pnpm/playwright-core@1.61.0/node_modules/playwright-core')
const fs=require('node:fs')
const url='http://127.0.0.1:18876/'
async function run(){
 const b=await chromium.launch({channel:'msedge',headless:true})
 const c=await b.newContext({viewport:{width:1600,height:900}})
 const p=await c.newPage()
 p.setDefaultTimeout(65000)
 await p.route('**/*',r=>r.request().url().startsWith(url)?r.continue():r.abort())
 let records=[]
 const snap=async id=>{let text=await p.locator('body').innerText();console.log(id,text.slice(0,140));records.push({id,text});await p.screenshot({path:id+'.png'});fs.writeFileSync('browser.json',JSON.stringify(records,null,1))}
 const l=s=>p.locator(s)
 const ask=async(q,id)=>{
 await l('.tabs button').last().click()
 await l('.chat .minor').first().click()
 await l('form textarea:visible').fill(q)
 let wait=p.waitForRequest(r=>r.url().endsWith('/api/chat'))
 await l('.compose .primary').click()
 let req=await wait; records.push({id,body:req.postDataJSON()})
 await l('.follow-up:visible,.turn .reply:visible').first().waitFor()
 await snap(id)
 }
 try{
 await p.goto(url+'?day=15&start=47&speed=1')
 await l('.play').click();await p.waitForTimeout(1300);await l('[title=暂停]').click();await snap('E04-play')
 await p.goto(url+'?live=1&day=15&start=51&speed=0.1')
 await l('.eventRow').first().waitFor()
 await ask('当前落雷次数','E01-ask')
 await p.goto(url+'?view=forecast&day=15&start=51')
 await l('.verifyGrid').waitFor();await snap('E10-screen')
 await ask('当前帧预测校验 POD/FAR/CSI 是多少？','E10-ask')
 await p.goto(url+'?live=1&day=15&start=95&speed=1')
 await l('.blank').filter({hasText:'历史回放结束'}).waitFor();await snap('E15-end')
 await ask('还在实时吗？','E15-chat')
 await p.goto(url+'?live=1&day=15&start=51&speed=0.1')
 await l('.eventRow').first().waitFor();await snap('E01-frame')
 // Server closes after first frame
 await l('.blank').filter({hasText:'回放连接中断'}).waitFor({timeout:22000})
 await snap('E14-offline');
 await ask('当前落雷次数','E14-chat')
 }catch(e){console.log(e.message);await snap('diagnosis');process.exitCode=1}finally{await b.close()}
}
run()
