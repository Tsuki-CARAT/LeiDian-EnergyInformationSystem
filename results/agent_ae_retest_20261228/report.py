from pathlib import Path
import json, csv, html, collections, zipfile, re, hashlib
p=Path(__file__).resolve().parent
def txt(path):return path.read_text(encoding='utf-8-sig')
def read(name):return json.loads(txt(p/(name+'.json')))
def put(name,s): (p/name).write_text(s,encoding='utf8')
def esc(s):return html.escape(str(s))
old={k:(state,note) for k,state,g,note in [s.split(' ',3) for s in txt(p.parent/'agent_ae_20261228'/'findings.txt').splitlines()]}
notes=dict(s.split(' ',1) for s in txt(p/'复核说明.txt').splitlines())
audit=read('audit');supp=read('supplement')
assert set(old)==set(notes)==set(audit['cases']) and len(old)==65
conflicts=set('A12 B01 B02 B04 B06 C04 C07'.split())
pending={'D01','D03','D14'}
def state(k):
 return '口径差异' if k in conflicts else '待补证' if k in pending else '通过'
names=['M1','M2','M3','R1','R2']
def rec(k,n):return read('traces/'+k+'_'+n)
assert not supp['failed'] and all(c['stable'] and c['rule_identical'] for c in audit['cases'].values())
assert len(audit['mismatches'])==115 and len(list((p/'traces').glob('*.json')))==325
assert '637 passed' in txt(p/'default.log') and '68 passed' in txt(p/'ui.log')
browser={i['id']:i['text'] for i in read('browser') if 'text' in i}
for key,needle in [('E01-ask','2319'),('E04-play','584次'),('E10-ask','0.5469'),('E14-offline','连接中断'),('E14-chat','连接中断'),('E15-end','回放结束'),('E15-chat','已结束')]:
 assert needle in browser[key]
counts=collections.Counter()
headers=['编号','优先级','上轮','本轮','原始场景','预期路由','关键断言','复核结论','上轮详情','R1 实际问句（分轮）','R1 实际结果','R1 工具链','M1 工具调用子图','R1 工具调用子图','三轮模型请求数',*names]
rows=[];cards=[];mdrows=[]
for k in old:
 r=rec(k,'R1');pri,q,route,assertion=r['design'];st=state(k)
 counts[pri,st]+=1;counts[old[k][0],st]+=1
 turns=r['turns'];info=audit['cases'][k]
 def chain(t,key):return ' → '.join(x[key] for x in t['response']['trace']) or '无工具'
 def packed(seq):return ' ／ '.join(seq)
 paths=[f'traces/{k}_{n}.json' for n in names]
 rows.append([k,pri,old[k][0],st,q,route,assertion,notes[k],old[k][1],packed(t['request']['message'] for t in turns),packed(info['R1']['outcomes']),packed(chain(t,'tool') for t in turns),packed(chain(t,'agent') for t in rec(k,'M1')['turns']),packed(chain(t,'agent') for t in turns),sum(info[n]['attempts'] for n in names[:3]),*paths])
 mdrows.append(f"| [{k}]({paths[3]}) | {pri} | {old[k][0]} | {st} | {notes[k]} |")
 links=' '.join(f'<a href="{path}">{n} · {info[n]["turns"]} 回合</a>' for n,path in zip(names,paths))
 extra=p/(k+'-extra.json')
 if extra.is_file():links+=f'<a href="{extra.name}">离线补问</a>'
 conv=''.join(f'<div class="turn"><b>{i+1}　{esc(t["request"]["message"])}</b><small>{esc(t["response"]["outcome"])}　{esc(chain(t,"tool"))}</small><pre>{esc(t["response"]["answer"])}</pre></div>' for i,t in enumerate(turns))
 cards.append(f'''<details data-status="{st}" data-pri="{pri}" data-old="{old[k][0]}"><summary><b>{k}　{pri}</b><span>{esc(q)}</span><em>{st}</em></summary><section>
 <strong>{esc(notes[k])}</strong><p>原断言　{esc(assertion)}</p><p>原路由　{esc(route)}</p><p>上轮{old[k][0]}　{esc(old[k][1])}</p>
 <div class="links">{links}</div><h3>本地规则第一轮的实际输入与回复</h3>{conv}</section></details>''')
with (p/'逐项对照.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(headers);w.writerows(rows)
summary=f"""# 雷电智能问答 A–E 修复复测报告

2026 年 12 月 28 日　·　本地六月观测与冻结预测　·　[逐项查看实际会话](index.html)　[下载对照表](逐项对照.csv)

**65 项中，55 项按关键断言通过，7 项与现行要求不同，3 项待补证。未满足原设计的 P0 全通过门槛。**

| 范围 | 通过 | 口径差异 | 待补证 |
|---|---:|---:|---:|
""" + '\n'.join('| '+g+' | '+' | '.join(str(counts[g,s]) for s in ['通过','口径差异','待补证'])+' |' for g in ['P0','P1','失败','通过']).replace('| 失败 |','| 上轮失败的 43 项 |').replace('| 通过 |','| 上轮通过的 22 项 |')+"""

上轮失败的 43 项里，34 项通过，7 项保留现行口径，2 项仍缺最终模型路由证据。上轮通过的 D14 这次按更严格的证据要求单列。原设计汇总写 P0 为 43、P1 为 22，按明细实际是 44 和 21。通过按各项关键业务断言判断，缺少日期、预测产品和回看时段时先追问，补齐后验证数据。部分测试从空上下文重发完整问句，详见下文。不能把本表理解为 55 个原句均可直接出数。

## 仍有差异的十项

- A12、B01 保留 12:47，并提供 12:45 和 13:00 选择。未经确认不调整起报时刻。
- B02、B04、B06 不默认一小时，不提前统计实况，不限制为 24 小时。历史多日请求仍需在观测范围内。
- C04、C07 切换产品不沿用旧预测头，未指定产品或时段时继续询问。
- D01、D03 业务数值通过五轮复核。模型三轮之后又把实时回放与预测校验移入独立子图。最终子图仅重跑两轮规则、浏览器和后端回归，没有超出三轮授权再收费。相关大屏和口径问答的子图名称也随之变化。两阶段的核心工具数据一致。
- D14 连续 22 轮保留关键字段，当前为有界记忆，未观察到独立摘要压缩事件。

## 用户原例复测

| 操作 | 本地真实数据与实际调用 |
|---|---|
| [6 月 23 日 18:15 起改变时长](用户时长-extra.json) | 1、2、3、5 小时全域分别为 424、473、498、539 次，FDR-01 分别为 1、2、2、2 次。 |
| [仅改 FDR-01 截止时间](用户改截止-extra.json) | 全域仍为 498 次。走廊起点仍为 6 月 1 日 00:00，终点从 6 月 6 日 00:00 改到 6 月 5 日 08:00，120 小时变为 104 小时。删去的 16 小时没有入格走廊落雷，两次实际都是 385 次。 |
| [到 6 月 5 号 24:00](用户跨日-extra.json) | FDR-05 从 6 月 1 日 00:00 到 6 月 6 日 00:00，不含终点，共 248 次。 |
| [追问哪个时间没说清](用户反问-extra.json) | 反问后保留全域时段及 FDR-05 截止点。补开始时刻 00:00 后全域为 498 次，走廊为 248 次。 |

## 执行与证据

每轮 65 项、130 个问答回合、123 次顶层工具调用。M1 至 M3 为 DeepSeek，每轮实际请求和收到响应各 211 次，合计 633 次。模型只参与受约束的工具规划，本地负责解析、取数、核验和固定事实呈现。追问和部分拒答未调用模型。R1、R2 为最终版本的本地规则。共 325 份五轮记录、650 个问答回合，开发期另跑的规则和专项测试不计入这 650 个回合。

- [原测试设计](design.md)　[执行脚本](suite.py)　[模型日志](deepseek.log)　[规则日志](rule.log)　[用户实例](extra.py)
- [后端 637 项](default.log)　[前端 68 项](ui.log)　[构建结果](build.log)　[浏览器请求和页面文本](browser.json)　[本机重载检查](service.log)
- [旧审计结果](audit.json)　[原始事件复算](windows.json)　[三产品复算](crosscheck.json)　[补充核验](supplement.json)　[补充核验程序](verify_retest.py)

五轮结果对比了答复状态、工具名、参数、成功标志和核心业务数据，排除报告标识、嵌套证据和引用，未要求各模式文本逐字一致。两轮规则文本一致。独立读取事件、线路、杆塔和措施 CSV，用对应帧原始概率格网复算风险与分档。三份固定 SSE 快照和校验接口样本沿用上一轮，已比对当前发布的预测文件指纹、帧指纹及完整概率格网。浏览器另连隔离的本机服务，真实播放、切换、首帧后主动断流、末帧结束。E14、E15 请求显式带上新版界面发出的连接状态。未接入 Kafka/Flink，E3 的迟到事件、流式窗口未验。

## 旧审计脚本的 115 条差异

下表包含全部原始差异，不计作 115 个独立用例。补充程序共执行 2,466 次字段或行为检查，未发现不一致。数值与证据复核不替代上面的口径或路由判定。

| 项目 | 条数 | 处理 |
|---|---:|---|
| A05 | 5 | 旧脚本期待均值和两位小数最大值。复核单格原始概率与编号公式。 |
| B07 | 5 | 旧脚本期待空峰值打印为 None kA。复核空区间无电流峰值和零次数。 |
| C01、D13、D14 | 65 | 旧脚本要求每次暴露追问重复完整风险段落。改核线路、暴露数、杆塔总数及对应完整工具数据。 |
| C03 | 5 | 旧脚本固定用 12:45 的网格。按 13:00 的网格、线路和杆塔表重算为 0.2186。 |
| D08 | 10 | 双线路对比以表格呈现。复核各行次数、等级、暴露与风险及措施引用。 |
| A11、C08、D06、D08 | 25 | 聊天和 Markdown 底稿逐字不同。分别核对五节、证据编号、实况、概率、风险和措施。 |

## 覆盖边界

用例含组合场景和补参对照。suite.py 中 None 表示清空上下文后重发完整问题，不能视为同一对话的自动补全。A04 至 A08、A11、B01、B03 至 B06、D02、D04、D06、D08、E04 等包含缺参或补参验证，D04 同轮承接。C01 至 C09、D14 等另验连续会话。新增后端回归覆盖日期补全、跨产品切换、空区间、双线路补参、超时、版本不一致、Word 排名行数和报告指纹。Word 进行了文档结构核验，未逐页人工检查排版。

B07 保留直接工具调用的严格校验。D08 下载文件范围为全网，聊天另附所选线路对比。D10 通过只表示达到上限会准确终止，不表示已完成十线报告。前端回放状态以本机快照为准，不接生产实时流。断流与结束由页面状态传入，页面未传帧时不会伪造当前数据。旧浏览器会话中已生成的回答不会被追溯重写。

## 逐项结论

编号链接到最终规则第一轮的原始记录。完整五轮可从 HTML 逐项展开。

| 编号 | 优先级 | 上轮 | 本轮 | 复核说明 |
|---|---|---|---|---|
"""
put('复测报告.md',summary+'\n'.join(mdrows)+'\n')
shots=''.join(f'<a href="{key}.png">{key}</a>' for key in browser)
page="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>雷电智能问答 · 修复复测</title>
<style>body{max-width:1050px;margin:3em auto;background:#f4f7f8;color:#15354a;font:16px/1.7 system-ui;padding:0 16px}h1{line-height:1.3}nav{position:sticky;top:0;background:#f4f7f8;padding:12px 0;display:flex;flex-wrap:wrap;gap:8px}details,article{background:white;border:1px solid #dbe5ea;margin:9px 0;border-radius:10px}summary{padding:16px;display:grid;grid-template-columns:100px 1fr auto;cursor:pointer;gap:8px}section,article{padding:20px}section{border-top:1px solid #dbe5ea}em{font-style:normal;color:#057567}details:not([data-status=通过]) em{color:#a45310}small{display:block;color:#537386}a{color:#006e85;display:inline-block;margin-right:14px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.8 system-ui}.turn{background:#f3f7f8;margin-top:10px;padding:12px}select,input{padding:9px;border:1px solid #c2d6de;border-radius:6px;font:inherit}input{min-width:120px;flex:1}#count{padding:8px}@media(max-width:600px){summary{grid-template-columns:1fr auto}summary span{grid-row:2;grid-column:1/-1}nav{position:static}}</style>
<small>雷迹　／　2026 年 12 月 28 日　／　本地六月数据</small><h1>智能问答修复复测</h1>
<article><strong>65 项　·　55 项通过　·　7 项口径差异　·　3 项待补证</strong>
<p>未满足原设计 P0 全通过门槛。口径差异包括不默认时长、不截断多日、起报对齐及预测头确认。D01、D03 最终子图仅完成离线回归，D14 未证明摘要压缩。上轮失败的 43 项中有 34 项通过。</p>
<p>M1–M3 为三轮 DeepSeek，R1–R2 为最终版两轮规则。合计 650 个问答回合，633 次模型请求。部分场景另起会话补齐参数，展开后可查看实际问句与记录。未测试 Kafka/Flink。</p>
<a href="复测报告.md">完整报告与审计解释</a><a href="逐项对照.csv">逐项对照表</a><a href="supplement.json">数据复算</a><a href="audit.json">原审计 115 条差异</a><a href="default.log">后端测试</a><a href="ui.log">前端测试</a>
<p>浏览器截图</p>""" +shots+"""</article>
<nav><input placeholder="查编号、问题或内容" id="q"><select id="st"><option value="">全部结论</option><option>通过</option><option>口径差异</option><option>待补证</option></select><select id="pr"><option value="">全部优先级</option><option>P0</option><option>P1</option></select><select id="old"><option value="">全部基线</option><option value="失败">上轮失败</option><option value="通过">上轮通过</option></select><span id="count">65 项</span></nav>""" +''.join(cards)+"""
<script>const $=id=>document.getElementById(id)
function filter(){let n=0;for(const d of document.querySelectorAll('details')){d.hidden=!d.textContent.toLowerCase().includes($('q').value.trim().toLowerCase())||[['status','st'],['pri','pr'],['old','old']].some(([k,id])=>$(id).value&&d.dataset[k]!==$(id).value);if(!d.hidden)n++}$('count').textContent=n+' 项'}
document.querySelector('nav').oninput=filter</script></html>"""
put('index.html',page)
for path in re.findall('href="(.*?)"',page):assert (p/path).is_file(),path
print(counts)
files=[x for x in p.iterdir() if x.is_file() and x.suffix in ('.csv','.json','.md','.log','.html','.png','.txt','.py','.cjs','.ps1')]+list((p/'traces').glob('*.json'))
with zipfile.ZipFile(p/'复测证据.zip','w',compression=zipfile.ZIP_DEFLATED) as z:
 for path in files:z.write(path,path.relative_to(p))
with zipfile.ZipFile(p/'复测证据.zip') as z:assert not z.testzip()
print(len(files),len(rows))
