const $ = id => document.getElementById(id);
const text = (id, value) => { $(id).textContent = value ?? "—"; };
const params = new URLSearchParams(location.search);
const heads = {"1h_3h":2, "1h_24":24, "3h_8":8};
const canvas = $("map"), ctx = canvas.getContext("2d");
const clock = new Intl.DateTimeFormat("zh-CN", {timeZone:"Asia/Shanghai", hour:"2-digit", minute:"2-digit", hourCycle:"h23"});
const hm = stamp => clock.format(new Date(stamp));
let stream = null, frame = null, context = {}, pending = null, watchdog;
let pointer = null;

function renderGrid(data) {
  ctx.clearRect(0, 0, 710, 650);
  const grid = data?.forecast?.frame.probability_grid;
  if (grid) {
    const colors = ["#0d2032","#12638a","#1bb196","#efd455","#f07349"];
    for (let row=0; row<65; row++) for (let col=0; col<71; col++) {
      const p = grid[row][col];
      ctx.fillStyle = colors[Math.min(4, Math.floor(p*5))];
      ctx.fillRect(col*10, (64-row)*10, 10, 10);
    }
  }
  ctx.strokeStyle = "#54718955";
  ctx.beginPath();
  for (let x=0; x<=710; x+=50) {ctx.moveTo(x,0); ctx.lineTo(x,650);}
  for (let y=0; y<=650; y+=50) {ctx.moveTo(0,y); ctx.lineTo(710,y);}
  ctx.stroke();
  for (const e of data?.observation.events ?? []) {
    if (!e.in_grid) continue;
    const x=e.col*10+5, y=(64-e.row)*10+5;
    ctx.beginPath();
    if (e.current_ka>0) {
      ctx.moveTo(x-5,y); ctx.lineTo(x+5,y); ctx.moveTo(x,y-5); ctx.lineTo(x,y+5);
      ctx.strokeStyle="#ffaf62"; ctx.lineWidth=2; ctx.stroke(); ctx.lineWidth=1;
    } else if (e.current_ka<0) {
      ctx.arc(x,y,4,0,2*Math.PI); ctx.fillStyle="#63ceff"; ctx.fill();
    } else if (e.current_ka===0) {
      ctx.arc(x,y,4,0,2*Math.PI); ctx.strokeStyle="#fff"; ctx.stroke();
    }
  }
  inspect();
}

function inspect() {
  if (!pointer || !frame) {
    text("cell","移动鼠标可查看单格次数、峰值和原始概率。");
    return;
  }
  const [r,c] = pointer, g = frame.observation.grids;
  const p = frame.forecast?.frame.probability_grid[r][c];
  text("cell","格点 "+(r*71+c)+" · "+g.count[r][c]+" 次 · 峰值 "+(g.max_abs_current_ka[r][c]??"—")+
    " kA · 概率 "+(p==null?"不可用":(p*100).toFixed(2)+"%"));
}
canvas.onpointermove = e => {
  const rect=canvas.getBoundingClientRect();
  const col=Math.floor((e.clientX-rect.left)*71/rect.width);
  const row=64-Math.floor((e.clientY-rect.top)*65/rect.height);
  pointer = row>=0 && row<65 && col>=0 && col<71 ? [row,col] : null;
  inspect();
};
canvas.onpointerleave = () => {pointer=null; inspect();};

function resetChat() {
  pending?.abort();
  pending=null;
  context={};
  $("send").disabled=false;
}
function stop(label) {
  clearTimeout(watchdog);
  stream?.close();
  stream=null;
  frame=null;
  resetChat();
  renderGrid(null);
  for (const id of ["count","pos","neg","peak"]) text(id,null);
  text("time","--:--");
  text("forecast","无当前预测");
  text("status",label);
  text("play","开始回放");
  $("timeline").disabled=false;
}

function showStart() {
  const n=Number($("timeline").value);
  text("index","起始帧 "+(n+1)+" / 96 · "+String(Math.floor(n/4)).padStart(2,"0")+":"+String(n%4*15).padStart(2,"0"));
}
function render(data) {
  const o=data.observation, f=data.forecast, m=f?.meta;
  if (data.mode!=="historical_replay" || data.is_mock!==false || data.status!=="playing" ||
      o.frame_time!==data.frame_time || data.selection.product!==$("product").value ||
      data.selection.head!==Number($("head").value) ||
      (f && (m.is_mock!==false || Date.parse(m.frame_time)!==Date.parse(data.frame_time) ||
       m.product!==data.selection.product || m.head!==data.selection.head))) throw Error();
  frame=data;
  const s=o.summary;
  text("count",s.in_grid_count); text("pos",s.positive_count);
  text("neg",s.negative_count); text("peak",s.max_abs_current_ka);
  text("time",hm(o.window_start)+" – "+hm(o.window_end));
  text("status","历史回放 · "+Math.round(data.progress*100)+"%");
  text("index","第 "+(data.frame_index+1)+" / 96 帧");
  $("timeline").value=data.frame_index;
  text("forecast",m ?
    (m.stage==="frozen"?"冻结预测":"验证预览")+" · "+m.product+" 第 "+m.head+" 头 · "+m.model_version+
    " · "+m.valid_start.slice(5,10)+" "+hm(m.valid_start)+" 至 "+m.valid_end.slice(5,10)+" "+hm(m.valid_end)
    : data.forecast_error || "本帧无可用预测");
  renderGrid(data);
}

function play() {
  stop("正在校验历史数据…");
  if (!["day","speed","head","product"].every(id => $(id).value && $(id).checkValidity())) {
    stop("请检查日期、产品、预测头和倍速"); return;
  }
  const opt=new URLSearchParams({day:$("day").value, start:$("timeline").value, speed:$("speed").value,
    loop:$("loop").checked?"1":"0", product:$("product").value, head:$("head").value});
  const source=new EventSource("/api/replay?"+opt);
  stream=source;
  text("play","停止回放");
  $("timeline").disabled=true;
  function timeout(ms) {
    clearTimeout(watchdog);
    watchdog=setTimeout(() => {if (source===stream) stop("等待超时 · 请重新连接");}, ms);
  }
  timeout(60000);
  source.addEventListener("frame", e => {
    if (source!==stream) return;
    try {
      render(JSON.parse(e.data));
      timeout(5000+2400/Number(opt.get("speed")));
    } catch {stop("帧数据异常 · 已清空");}
  });
  source.addEventListener("end", e => {
    if (source!==stream) return;
    try {
      const data=JSON.parse(e.data);
      stop(data.status==="ended"?"回放已结束":data.error||"数据源已中断");
      if (data.status==="ended") $("timeline").value=0;
      showStart();
    } catch {stop("结束事件异常 · 已清空");}
  });
  source.onerror=() => {if (source===stream) stop("已断流 · 请检查数据源、参数并重新连接");};
}

async function ask(message) {
  if (pending || !message.trim()) return;
  const snapshot=frame, line=$("line").value.trim().toUpperCase();
  const request={message,context,current_frame:snapshot?.frame_time??null};
  if (snapshot) request.replay={...snapshot.selection,line_id:line||null,
    sidecar_sha256:snapshot.forecast?.meta.sidecar_sha256??null};
  const control=new AbortController();
  pending=control;
  $("send").disabled=true;
  $("q").value="";
  const item=document.createElement("div"), question=document.createElement("b"), answer=document.createElement("p");
  question.textContent=(snapshot?"发送时 "+hm(snapshot.frame_time)+" · ":"")+message;
  answer.textContent="正在查询…";
  item.append(question,answer);
  $("messages").prepend(item);
  try {
    const res=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(request),signal:control.signal});
    const result=await res.json();
    if (control!==pending) return;
    if (!res.ok || result.is_mock!==false) {
      answer.textContent=result.error||"请检查本地历史数据模式。"; return;
    }
    context=result.context;
    answer.textContent=result.answer;
    if (result.trace.length) {
      const details=document.createElement("details"), title=document.createElement("summary");
      title.textContent="核对工具及参数 · "+result.trace.length+" 步";
      details.append(title,document.createTextNode(result.trace.map(t=>t.tool+" "+JSON.stringify(t.args)).join("\n")));
      item.append(details);
    }
  } catch {answer.textContent=control.signal.aborted?"回放或会话已切换，本次查询已取消。":"问答连接失败。";}
  finally {if (pending===control) {pending=null; $("send").disabled=false;}}
}

function updateHeads() {
  const n=heads[$("product").value]||0;
  $("head").replaceChildren(...Array.from({length:n},(_,i)=>new Option("第 "+(i+1)+" 头",i+1)));
}
$("day").value=params.get("day")??"2026-06-15";
$("speed").value=params.get("speed")??"1";
$("loop").checked=params.get("loop")==="1";
$("product").value=params.get("product")??"1h_3h";
updateHeads();
$("head").value=params.get("head")??($("product").value==="1h_3h"?"2":"1");
const start=params.get("start")??"0";
$("timeline").value=start;
$("timeline").oninput=showStart;
showStart();
renderGrid(null);
$("play").onclick=() => stream?stop("已停止"):play();
for (const id of ["product","head","day","speed","loop"]) $(id).onchange=()=>{
  if (id==="product") updateHeads();
  if (stream) play();
};
$("clear").onclick=()=>{resetChat(); $("messages").replaceChildren();};
$("ask").onsubmit=e=>{e.preventDefault(); ask($("q").value);};
document.querySelectorAll("[data-q]").forEach(b=>b.onclick=()=>ask(b.dataset.q));
window.addEventListener("pagehide",()=>stop("已停止"));
if (params.get("live")==="1") {
  if (!/^\d+$/.test(start) || Number(start)>95 || !["0","1"].includes(params.get("loop")??"0") ||
      params.has("product")!==params.has("head")) stop("请检查起点、循环和产品参数");
  else play();
}
