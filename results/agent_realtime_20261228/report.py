from pathlib import Path
import json,html,zipfile,re
p=Path(__file__).resolve().parent
def text(f):return (p/f).read_text(encoding='utf-8-sig')
def data(f):return json.loads(text(f))
def write(f,s):(p/f).write_text(s,encoding='utf8')
e=html.escape
checks=data('checks.json')
ae=data('ae_compare.json')
browser=data('browser.json')
assert len(checks)==37 and all(c[4]=='通过' for c in checks) and sum(c[5] for c in checks)==213
assert len(ae)==130 and all(v['same'] for v in ae.values()) and sum(v['turns'] for v in ae.values())==260
assert '652 passed' in text('default.log') and '68 passed' in text('ui.log')
assert 'BROWSER PASS' in text('browser.log') and not browser['errors']
assert '8876 deepseek local' in text('service.log')
pictures=['锁定 12:45 的第 52 帧','热点排名及全部格点对账','逐点落雷时间、格点与极性','转到 13:00 后查看 12:45 的下一页','新提问读取发送时的有效帧','停止后不返回旧值','首帧后断流，等待重连','重连并收到末帧结束通知','预测页切回问答，复核逐小时产品']
pics=sorted(p.glob('0?-*.png'))
assert len(pics)==len(pictures)
intro="""# 实时查询优化与回归测试报告

2026 年 12 月 28 日　·　雷电智能问答　·　本地教学数据

**37 项实时查询场景通过，213 个检查点与预期一致。** 后端 652 项通过，前端 68 项通过，构建成功。隔离的 Edge 浏览器验证了跟随回放、锁定、翻页、停播、断流、重连、末帧和切回预测。各组有重复覆盖，不能简单相加作为独立场景总量。

[交互式报告](index.html)　[逐项 CSV](逐项复测.csv)　[浏览器交互记录](browser.json)　[独立对账代码](check_data.py)

## 直接使用

从实时监测播放中进入智能研判，问答继续沿用原连接。也可以在智能研判左栏选择“实时查询”，设置回放起点并开始。收到有效帧后，页面显示北京时间和当日进度。每帧对应 15 分钟，取发送时已接收的观测，不在答复生成过程中变更时间。

- 问“当前帧落雷最多的5个格点是哪些？”查看热点。只看正闪或负闪时，问“当前帧正闪最多的3个格点是哪些？”。
- 点“锁定本帧”后可连续提问。点击“继续回放”会从锁定帧重新接收数据。明细分页始终沿用原查询时段。
- 问“当前帧最新3条负闪落雷明细”查看每条时间、格点、行列、极性和带符号电流。明细默认每页 10 条，可指定 1 至 20 条。分页按钮在回答下方，也可输入“下一页”。
- 逐点明细每次覆盖不超过 15 分钟、一个全域或走廊范围，长时段仍可做汇总。极性明细过滤只影响明细表，顶部保留全帧统计。单独查询某一极性的热点时，汇总也按该极性过滤。

## 真实观测对账

| 范围 | 北京时间 | 入格落雷 | 活跃格 | 结果 |
|---|---|---:|---:|---|
| 全域 | 6 月 15 日 12:45 至 13:00 | 2,319 | 571 | 正闪 1,045，负闪 1,274。绝对峰值分别为 148.2 和 109.0 kA，平均绝对电流 8.8 kA |
| FDR-05 | 同一帧 | 2 | 2 | 格点 1962 和 2032 各 1 次，均为负闪。查询正闪明细返回 0 条 |
| 全域 | 6 月 15 日 13:00 至 13:15 | 1,764 | 519 | 第一位变为格点 2809，共 50 次 |
| FDR-05 | 6 月 15 日 00:00 至 00:15 | 0 | 0 | 空时段不虚构落雷点或峰值 |

12:45 全域前五格分别为 2806（92 次）、2878（88 次）、2807（72 次）、2877（70 次）、2805（61 次）。共 383 次，剩余 566 格共 1,936 次。正闪单独统计的第一位为格点 2878（34 次），负闪第一位为格点 2806（65 次）。

对账程序独立读取 lightning_points_202606.csv 和 towers.csv，按北京时间左闭右开筛入格事件，对杆塔所在格去重。复算计数、极性、平均和峰值电流、格点排行，逐条比对抽测明细的时间、格点、行列、带符号电流和极性。未用智能体自身的聚合函数生成预期值。

## 发现与处置

| 发现 | 修改与回归 |
|---|---|
| 格点数量被当成编号 | 区分热点排行、实际落雷点和单格概率，支持中文数字、名次和单一最高格点。补测数量越界及单格预测。 |
| 切页就关闭连接 | 改为沿用已校验的 SSE 流，允许锁定、继续、停止和重新连接。旧测试要求切页即断开，首轮 67 过 1 失败。替换为跟随、锁定及断流清空断言。 |
| 逐点查询缺失 | 新增按时间、最新、绝对电流排序和极性筛选。修复页码未生效、正负闪热点混算、给定条数解析。 |
| 空明细字段引发渲染错误 | 开发期前端 11 项失败，修复历史会话无明细时的读取。并发负载下浏览器曾等首帧超时，延长测试等待上限后重跑，仍要求真实有效帧。 |
| 流式过程记录不稳定 | 一次全量回归中 650 过 1 失败。重现最后一条核验记录早于完整答复发出的竞争，调整发送顺序并增加实时流一致性测试。 |
| 断流、结束或无帧 | 主动关闭首帧后的测试传输，另一次重连至末帧，均确认问答不再回填旧观测。断流模拟只在隔离服务中执行。 |

## 范围与证据

- [后端日志](default.log)　[界面日志](ui.log)　[构建日志](build.log)　[浏览器日志](browser.log)　[本机服务](service.log)
- [既有 A–E 回归对照](ae_compare.json)按原 65 项离线重跑两轮，共 260 个问答回合，与上一版本的返回状态、工具名和调用参数一致。这不代表原设计里的全部验收项已通过。旧设计的口径差异、待补证项仍保留。
- 37 个专项中含预期追问、拒答和错误提示，按预期阻止错误取数也计通过。下表中的“结果”可查看原始返回状态。浏览器在本地规则模式下验证，SSE 帧来自六月历史事件时间回放。未测试生产实时源、Kafka/Flink、长时间压力及本轮 DeepSeek 在线生成。保留原本机 DeepSeek 配置，重载检查未发起模型调用。
- 任务书 M5 允许本地历史事件回放。格点为 2 km 教学网格，行列从 0 开始，点位明细只能说明该事件所在格，不能据此定位杆塔或用于生产处置。

## 逐项记录

编号可打开对应请求、答复、工具参数及各项检查结果。

| 编号 | 实际提问 | 返回状态 | 对账与提示 | 判定 |
|---|---|---|---|---|
"""
md=[];cards=[]
translate={'answered':'已回答','clarify':'需补充','error':'参数错误','refused':'已拒答'}
for k,q,outcome,desc,result,n,note in checks:
 f=f'realtime/{k}.json';obj=data(f);r=obj['response'];req=obj['request']
 desc=desc.replace('上次明细窗口','上次查询窗口')
 md.append(f'| [{k}]({f}) | {q} | {outcome} | {desc} | {result} |')
 cards.append(f"""<details data-outcome="{outcome}"><summary><strong>{k}</strong><b>{e(q)}</b><span>{translate[outcome]} · {result}</span></summary>
 <section><p>{e(desc)}</p><small>当前帧　{e(str(req['current_frame'] or '无'))}　／　共 {n} 个检查点　／　<a href="{f}">原始 JSON</a></small>
 <pre>{e(r['answer'])}</pre><small>核对内容　{e('、'.join(obj['checks']))}</small></section></details>""")
write('复测报告.md',intro+'\n'.join(md)+'\n\n## 浏览器截图\n\n'+'\n\n'.join(f'[{label}]({img.name})' for img,label in zip(pics,pictures))+'\n')
htmlpage="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>雷迹 · 实时查询复测</title>
<style>*{box-sizing:border-box}body{margin:0;background:#f1f6f8;color:#15334b;font:16px/1.65 'Microsoft YaHei',sans-serif}main,header>div{max-width:1110px;margin:auto;padding:30px 22px}header{background:#0a2237;color:#efffff;border-bottom:4px solid #13ae9c}header small{color:#8fe1da;letter-spacing:2px}h1{font-size:32px;margin:6px 0}p{margin:10px 0}h2{font-size:21px;margin:24px 0 10px}a{color:#087575}nav a{margin-right:20px}nav{margin-bottom:20px}.stats,.pictures{display:grid;gap:12px;grid-template-columns:repeat(4,1fr)}.stats div,article,details,figure{border:1px solid #d9e4e9;background:white;border-radius:12px;padding:15px}.stats b{display:block;color:#086e69;font-size:27px;line-height:1.5}.stats div{font-size:14px}.pictures{grid-template-columns:repeat(3,1fr)}figure{padding:8px;margin:0}figure img{display:block;width:100%;border-radius:8px}figcaption{padding:6px;font-size:14px}article{margin:16px 0;padding:14px 24px}details{padding:0;margin-bottom:8px}summary{display:grid;grid-template-columns:66px 1fr auto;gap:8px;padding:14px;cursor:pointer}summary:hover{background:#f4fcfb}summary span{color:#08756b;font-size:14px}section{border-top:1px solid #dde8ed;padding:0 20px 14px}pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:14px;background:#eff5f8;font:15px/1.8 'Microsoft YaHei',sans-serif}.filter{position:sticky;top:0;display:flex;align-items:center;gap:10px;background:#f1f6f8;padding:12px 0}.filter>*{min-width:0;font:inherit}.filter input,.filter select{padding:9px 12px;border:1px solid #bbcfd6;border-radius:8px}.filter input{flex:1}@media(max-width:690px){.stats,.pictures{grid-template-columns:1fr 1fr}main{padding:15px}summary{grid-template-columns:1fr auto}summary b{grid-column:1/-1;grid-row:2}.filter{position:static;flex-wrap:wrap}h1{font-size:25px}}</style>
<header><div><small>雷迹　／　2026.12.28　／　历史事件回放</small><h1>实时查询 · 修复与复测</h1><p>发送时取帧，锁定后可连续追问。翻页始终沿用原时段。</p></div></header>
<main><nav><a href="复测报告.md">完整报告</a><a href="逐项复测.csv">逐项 CSV</a><a href="browser.json">浏览器证据</a><a href="default.log">后端日志</a><a href="ui.log">前端日志</a></nav>
<div class="stats"><div><b>37 / 37</b>实时专项场景</div><div><b>213</b>对账及行为检查点</div><div><b>652 / 652</b>后端自动化测试</div><div><b>68 / 68</b>前端自动化测试</div></div>
<article><b>复核 2026 年 6 月 15 日的两次查询</b>
<p>12:45 帧入格 2,319 次，正闪 1,045 次，负闪 1,274 次。全域最活跃格点 2806 有 92 次。FDR-05 走廊有 2 次，均为负闪。</p>
<p>继续到 13:00，新提问查询到 1,764 次。点击“下一页”仍从 12:45 原时段取第 6 至 10 条明细。数据已按事件时间和走廊杆塔格点独立复算。</p>
<p>逐点明细限 15 分钟内的单一范围，每页 1 至 20 条。明细筛选保留全部极性汇总。终止连接、无帧、越界等用例按预期提示计通过。</p></article>
<h2>浏览器实测　·　点击放大</h2><div class="pictures">"""+''.join(f'<figure><a href="{img.name}"><img alt="{label}" src="{img.name}"></a><figcaption>{label}</figcaption></figure>' for img,label in zip(pics,pictures))+"""</div>
<h2>逐项核对　·　展开查看实际答复</h2>
<div class="filter"><input id="q" placeholder="搜索问句、编号或结果"><select id="s"><option value="">全部状态</option><option value="answered">已回答</option><option value="clarify">需补充</option><option value="refused">已拒答</option><option value="error">参数错误</option></select><span id="n">37 项</span></div>"""+''.join(cards)+"""
<article><b>验证范围</b><p>仅使用本地规则和六月历史教学观测，未执行本轮在线模型、Kafka/Flink 或生产实时源验收。原 A–E 的两轮 260 回合只比较状态、工具与参数，未改变原验收结论。</p>
<p>开发期记录保留了旧快照断言冲突、分页控件空字段、隔离浏览器首帧超时和流式过程记录不一致。最终回归通过，具体处理见完整报告。</p></article></main>
<script>const q=document.getElementById('q'),s=document.getElementById('s');function filter(){let n=0;for(const d of document.querySelectorAll('details')){d.hidden=!!(s.value&&s.value!==d.dataset.outcome)||!d.textContent.toLowerCase().includes(q.value.toLowerCase().trim());if(!d.hidden)n++}document.getElementById('n').textContent=n+' 项'}s.onchange=q.oninput=filter</script></html>"""
write('index.html',htmlpage)
for f in re.findall(r'(?:href|src)="([^"]+)"',htmlpage):assert (p/f).is_file(),f
with zipfile.ZipFile(p/'实时查询复测证据.zip','w',compression=zipfile.ZIP_DEFLATED) as z:
 for f in sorted(p.rglob('*')):
  if f.is_file() and f.suffix in ('.log','.json','.png','.csv','.md','.html','.py','.cjs','.ps1') and 'before' not in f.relative_to(p).parts:
   z.write(f,f.relative_to(p))
with zipfile.ZipFile(p/'实时查询复测证据.zip') as z:assert z.testzip() is None;print(len(z.namelist()),'files verified')
