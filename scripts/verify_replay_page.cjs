// Optional local browser acceptance. Outputs stay in the ignored results directory.
const {chromium} = require("playwright-core");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const http = require("node:http");
const {once} = require("node:events");

async function check(browser) {
  const port = Number(process.env.REPLAY_PORT || 8765);
  const apiPort = Number(process.env.REPLAY_PROXY_PORT || port);
  // Offline emulation may leave an established SSE socket open. Break the real
  // TCP connection using a temporary loopback relay, independent of the gateway.
  let active;
  const relay = http.createServer((req,res) => {
    const up = http.request({host:"127.0.0.1",port:req.url.startsWith("/api/")?apiPort:port,path:req.url,method:req.method,
      headers:req.headers},response=>{
      res.writeHead(response.statusCode,response.headers);
      response.pipe(res);
      response.on("error",()=>res.destroy());
      if (req.url.startsWith("/api/replay?")) active=res;
    });
    res.on("close",()=>up.destroy());
    up.on("error",()=>res.destroy());
    req.pipe(up);
  });
  relay.listen(0,"127.0.0.1");
  await once(relay,"listening");
  relay.unref();
  browser.once("disconnected",()=>{relay.close(); relay.closeAllConnections();});
  const root = "http://127.0.0.1:" + relay.address().port;
  const out = "results/issue21-browser";
  await fs.mkdir(out, {recursive:true});
  const session = await browser.newContext({viewport:{width:1440,height:1000}});
  const page = await session.newPage();
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.setDefaultTimeout(60000);
  const status = pattern => page.locator("#status").filter({hasText:pattern}).waitFor();
  const shot = name => page.screenshot({path:out+"/"+name+".png",fullPage:true});
  async function cleared() {
    assert.equal(await page.locator("#time").innerText(),"--:--");
    assert.equal(await page.locator("#count").innerText(),"—");
    assert.equal(await page.locator("#forecast").innerText(),"无当前预测");
    assert.ok(await page.locator("#timeline").isEnabled());
  }
  const ask = async message => {
    const response = page.waitForResponse(r=>r.url().endsWith("/api/chat"));
    await page.locator("#q").fill(message);
    await page.locator("#send").click();
    return (await response).json();
  };
  await page.goto(root+"/?live=1&speed=1&start=0&loop=1");
  await status(/历史回放/);
  assert.ok(await page.locator("#timeline").isDisabled());
  const first=await page.locator("#index").innerText();
  await page.waitForFunction(s=>document.querySelector("#index").textContent!==s,first);
  await page.goto(root+"/?live=1&speed=0.5&start=47&loop=1&day=2026-06-15");
  await status(/历史回放/);
  const initial = await ask("当前帧全域实况落雷");
  assert.equal(initial.outcome,"answered");
  await shot("playing");
  const received = await page.locator("#time").innerText();
  await page.waitForFunction(s=>document.querySelector("#time").textContent!==s,received);
  const follow = await ask("那 FDR-05 呢？");
  assert.equal(follow.context.start_time,initial.context.start_time);
  assert.equal(follow.context.end_time,initial.context.end_time);
  assert.equal(follow.context.line_id,"FDR-05");
  const current = await ask("当前帧呢？");
  assert.notEqual(current.context.start_time,initial.context.start_time);
  assert.equal(current.context.line_id,"FDR-05");
  await page.locator("#product").selectOption("3h_8");
  await status(/历史回放/);
  assert.equal(await page.locator("#head").inputValue(),"1");
  active.destroy();
  await status(/断流|超时/);
  await cleared();
  await shot("offline");
  assert.equal((await ask("当前帧落雷")).outcome,"clarify");
  await page.locator("#play").click();
  await status(/历史回放/);
  await page.locator("#play").click();
  await cleared();
  await page.goto(root+"/?live=1&speed=4&start=94&loop=0");
  await status(/已结束/);
  await cleared();
  assert.equal((await ask("当前帧落雷")).outcome,"clarify");
  await shot("ended");
  assert.deepEqual(errors,[]);
  const log = new Date().toISOString()+" · "+browser.version()+" · API 端口 "+apiPort+
    " · 本地历史联调页通过自动播放、滑块禁用、逐帧刷新、当前帧与跨帧追问、产品切换、断流清空、重连、停止和结束核验。\n";
  await fs.appendFile(out+"/browser.log",log);
  console.log(log);
}

(async () => {
  const browser=await chromium.launch({channel:process.env.REPLAY_BROWSER || "msedge",headless:true});
  try {await check(browser);} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
