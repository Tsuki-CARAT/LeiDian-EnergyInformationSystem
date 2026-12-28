const {chromium}=require(process.env.USERPROFILE+'/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/.pnpm/playwright-core@1.61.0/node_modules/playwright-core')
const fs=require('node:fs'),assert=require('node:assert/strict')
const url='http://127.0.0.1:18879/'
async function run(){
 const b=await chromium.launch({channel:'msedge',headless:true})
 const p=await b.newPage({viewport:{width:1600,height:900}})
 p.setDefaultTimeout(90000)
 await p.route('**/*',r=>r.request().url().startsWith(url)?r.continue():r.abort())
 const records=[],errors=[]
 p.on('pageerror',e=>errors.push(e.message))
 const l=s=>p.locator(s)
 const click=async name=>p.getByRole('button',{name,exact:true}).click()
 const shot=async id=>{
  const text=await l('body').innerText()
  console.log(id, text.split('雷电智能问答').at(-1).slice(-160))
  await p.screenshot({path:id+'.png'})
  records.push({id,text})
  fs.writeFileSync('browser.json',JSON.stringify({records,errors},null,1))
 }

 const [one,two,three]=["结合起报前3小时实况落雷与格点概率，研判 FDR-01 线路在 2026-06-23 18:15 起的短临预测未来3小时雷电风险。","短临预测未来3小时中，哪些线路需要重点值守？","我要的是从早上8点开始的"]
 async function send(query){
  await l('form textarea:visible').fill(query)
  await l('.compose .primary').click()
 }
 const turns=[]
 p.on('request',r=>{if(r.url().endsWith('/api/chat'))turns.push(r.postDataJSON())})
 try{
  await p.goto(url+'#ask')
  await l('form textarea:visible').waitFor()
  await send(one)
  await l('.reply').first().waitFor()
  assert.match(await l('.reply').first().innerText(),/0\.0741/)
  await send(two)
  const card=l('.follow-up')
  await card.waitFor()
  assert.match(await card.innerText(),/全网线路风险排行/)
  assert.match(await card.innerText(),/2026-06-23 18:15/)
  assert.match(await card.innerText(),/未来3小时/)
  assert.equal(await l('.reply').count(),1)
  await shot('clarify')
  await card.locator('.write').click()
  await card.locator('textarea').fill(three)
  await card.locator('.send').click()
  await l('.reply').nth(1).waitFor()
  const result=l('.reply').last()
  const table=await result.innerText()
  assert.match(table,/2026-06-23 08:00 – 11:00/)
  assert.match(await result.locator('tbody tr').first().innerText(),/FDR-07.*0\.0510/)
  assert(!turns[2].context.time&&!turns[2].context.line_id)
  assert.equal(turns[2].context.intent,'rank')
  await result.scrollIntoViewIfNeeded()
  await shot('morning')
  await send(two)
  await card.waitFor()
  assert.match(await card.innerText(),/2026-06-23 08:00/)
  await card.locator('.pick').first().click()
  await l('.reply').nth(2).waitFor()
  assert.equal(await l('.reply').last().innerText(),table)
  assert.equal(turns.length,5)
  assert.deepEqual(errors,[])
  console.log('PASS joint -> clarify -> 08:00-11:00 FDR-07 -> clarify -> explicit reuse')
 }catch(e){
  console.log((await l('body').innerText()).slice(-1200),errors)
  await p.screenshot({path:'debug.png'})
  throw e
 }finally{await b.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
