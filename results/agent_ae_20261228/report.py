from pathlib import Path
import csv,os,json,html,collections,re
os.chdir(Path(__file__).resolve().parent)
def read(n):return json.loads(Path(n+'.json').read_text(encoding='utf8'))
def write(p,s):Path(p).write_text(s,encoding='utf8')
def h(s):return html.escape(str(s))
v={a:(b,c,d) for a,b,c,d in (x.split(' ',3) for x in Path('findings.txt').read_text(encoding='utf-8-sig').splitlines() if x)}
issues={a:(b,c,d) for a,b,c,d in (x.split(' ',3) for x in Path('plans.txt').read_text(encoding='utf-8-sig').splitlines() if x)}
audit=read('audit');cases=audit['cases'];assert len(v)==65 and set(v)==set(cases)
assert all(c['stable'] and c['rule_identical'] for c in cases.values())
assert all(c[n]['attempts']==c[n]['responses'] for c in cases.values() for n in ['M1','M2','M3'])
cross=read('crosscheck')
def trace(k,n='M1'):return read('traces/'+k+'_'+n)
runs=['M1','M2','M3','R1','R2']
def tool(t):return dict(query_lightning='落雷',query_grid_probability='概率',rank_risk_lines='排行',assess_line_risk='风险',search_measures='措施',build_report='报告',get_data_capabilities='能力')[t['tool']]
def desc(r):
 return dict(clarify='追问',refused='拒答',answered='已答',error='错误',limit='达上限',partial='部分回答')[r['outcome']]+' '+' → '.join(map(tool,r['trace']))
cols=['用例','优先级','场景','预期路由','关键断言','单项判定','问题组','类别','实测与影响','复测建议','第一轮输入与结果','三轮模型响应数','规则两轮一致','处理状态','证据文件']
records=[];cards=[]
for k,(status,num,note) in v.items():
 obj=trace(k);pr,q,route,criteria=obj['design'];c=cases[k]
 severity,topic,plan=issues[num]
 calls=[c[n]['responses'] for n in runs[:3]]
 steps=[];logs=[]
 for i,t in enumerate(obj['turns']):
  msg=t['request']['message'];r=t['response']
  steps.append(f"{i+1}. {msg} → {desc(r)}")
  logs.append(f'<details><summary>{i+1}　{h(msg)}　<b>{desc(r)}</b></summary><pre>{h(r["answer"])}</pre></details>')
 paths=[f'traces/{k}_{n}.json' for n in runs]
 extra=k+'-extra.json'
 if Path(extra).exists():paths.append(extra)
 if k[0]=='E':paths+=['browser.json']
 if k in ('B09','E10','E11','A07'):paths+=['crosscheck.json']
 tag='通过' if status=='通过' else '口径待定' if severity=='口径' else '待处理'
 rec=[k,pr,q,route,criteria,status,num,topic,note,plan,'\n'.join(steps),'/'.join(map(str,calls)),'是',tag,' | '.join(paths)]
 records.append(rec)
 links=''.join(f'<a href="{h(p)}">{h(p.split("/")[-1])}</a> ' for p in paths)
 badge='通过' if status=='通过' else '口径' if severity=='口径' else '失败'
 cls='ok' if status=='通过' else 'warn' if severity=='口径' else 'bad'
 cards.append(f"""<details class="card" data-s="{badge}" data-g="{k[0]}" data-p="{pr}" id="{k}">
 <summary><small>{k} · {pr}</small><strong>{h(q)}</strong><span class="{cls}">{status}{' · 口径' if severity=='口径' else ''}</span></summary>
 <section><b>预期　</b>{h(route)}　{h(criteria)}<p><b>实测　</b>{h(note)}</p>
 <p><b>{num}　{topic}</b>　{h(plan)}</p><h4>三轮模型响应数　{rec[11]}　 ·　 首轮对话记录</h4>
 {''.join(logs)}<footer>{links}</footer></section></details>""")
def stats(rs):
 return [len(rs),sum(r[5]=='通过' for r in rs),sum(r[5]=='失败' for r in rs),sum(r[13]=='口径待定' for r in rs)]
total,passed,fail,policy=stats(records)
p0=stats([r for r in records if r[1]=='P0'])
p1=stats([r for r in records if r[1]=='P1'])
def table(header,rows):
 return ['| '+' | '.join(str(i) for i in x)+' |' for x in [header,['---']*len(header),*rows]]
with open('逐项结果.csv','w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(cols);w.writerows(records)
summary=[['A 基础问答','B 时间与边界','C 多轮会话','D 规划执行','E 三屏问答'][i:i+1]+stats([r for r in records if r[0][0]==g]) for i,g in enumerate('ABCDE')]
summary+=[['P0',*p0],['P1',*p1],['合计',*stats(records)]]
zero=[k for k,c in cases.items() if not c['M1']['attempts']]
print(summary)
md=['# 雷电智能问答验收记录 · A–E','',f'**暂不通过验收。** 65 项均已执行，按单项主断言通过 {passed} 项，失败 {fail} 项，阻塞 0 项。P0 有 {p0[2]} 项失败。失败中 {policy} 项涉及产品口径，单列处理。独立缺陷数不能由失败项数推算。','',
'2026-12-28　|　CSV v2 · 北京时间　|　本机项目，业务源码未更改　|　[交互报告](index.html) · [逐项结果](逐项结果.csv) · [用例原文](design.md)','',
*table(['分组','总计','通过','失败','其中需校准口径'],summary),'',
'附件表头自报 P0 43、P1 22。逐行重算 E01–E06 与 E10 均为 P0，按 44 / 21 统计。','',
'## 建议优先处理','',
'1. 先修多轮省略与时间解释。已有线路、日期和产品时，追问暴露杆塔或改时分不应丢掉已确认条件。涉及 C01、C03、B03、E13。','2. 在切页时保存回放状态，问答读取同窗校验结果。E01 与 E10 的浏览器请求中 current_frame 为空。E10 即使手动传完参数也无法回答，前后端均需处理。','3. 打通多线路任务和报告修改。保留真实证据编号并允许展开底稿。超时抛异常时同样要保留已核实的部分结果。','',
'## 复现方式和判分边界','',
'- 通过大屏正常配置加载 DeepSeek。用网关 Question → respond 运行相互隔离的会话，取本机 SSE 实际帧及版本作为可重复的输入。每轮 65 项、130 个问答回合，包括原问句、补参对照和多轮。每一项有 M1/M2/M3 和 R1/R2 五份记录。手动设计的操作场景已具体化为测试步骤，逐条请求保存在 JSON。跨组复用的对照条件并非系统默认值。','- 模型模式三轮共 390 个问答回合、390 次模型请求，390 次收到响应。另有 A01 配置连通性检查 2 次响应，不算验收轮次。每轮 44 项实际调用过模型，21 项由本地规划、追问、拒答或白名单逻辑处理。一次问答可能有多次模型请求。模型只选择本地分配的工具任务，原句解析和业务事实在本机完成。','- 三轮均未调用模型的项目为 '+ '、'.join(zero)+'。不能把这些项目当作模型已理解原句的证据。','- 两轮规则对照共 260 个问答回合，回答正文逐项相同。五轮的状态、工具顺序、参数、主要业务数据一致。未逐字比对模型措辞，排除报告 ID、嵌套证据与引用列表等字段。','- 单项按业务断言判分。P5 要求缺条件追问。原场景缺日期或产品时，允许在显式补齐后评价业务结果，表内标明对照。A04、A06、A07、A08、D02、D04、E04 共七个通过项有此前提，不能解读为原句一次成功。对明确要求自动默认、对齐或直接执行的用例，按附件保留失败。若所有通过项均要求不追加这些条件，仍通过 '+str(passed-7)+' 项。','- P6、P7 等通用门槛单列，不重复扣到每个单项。P6 缺父子字段，P7 当前帧回放标注缺失。角色按功能映射，实时与历史共用子图，措施和报告共用子图。P8 仅涉及本次输出与页面的抽查，未进行独立安全审计。P9 以用户看见的聊天输出为准。','- E1/E2 主测试使用真实本机 SSE 记录和直接网关调用。部分界面操作另用隔离 Edge 和本地规则服务。E3 未检测到可用 Kafka/Flink，未验证迟到事件或流式窗口。E4 用空帧、断流、正常结束验证。未安装流式组件。','',
'## 数据核对','',
'6 月 15 日 11:45 至 12:45 全域四帧 626 + 584 + 630 + 1,261 = 3,101。FDR-05 为 13 次。12:45 至 13:00 的事件共 2,321 次，其中 2 次在格外，所以大屏入格数 2,319 正确。','',
'6 月 15 日 12:45 起报，按三类产品独立重算。风险分使用每基杆塔所在格的未平滑概率，乘电压与历史故障系数。暴露阈值 0.35。实况统计按走廊格点去重。','',
*table(['产品 / 头','有效结束','模型阈值','FDR-05 风险','暴露','命中 / 空报 / 漏报','POD / FAR / CSI'],[[p+' / '+str(x['head']),x['window'][1][11:16],f"{x['threshold']:.2%}",f"{x['risks']['FDR-05']['risk_score']:.4f} "+x['risks']['FDR-05']['risk_level'],str(x['risks']['FDR-05']['exposed_towers'])+'/295',' / '.join(str(x['metrics'][j]) for j in ('tp','fp','fn')),' / '.join(f"{x['metrics'][j]:.4f}" for j in ('POD','FAR','CSI'))] for p,x in cross.items()]),'',
'附件旧 AQ1 值不能作为三类产品通用真值。核对使用原始 CSV、线路和杆塔台账、措施库以及已发布概率网格，未重新训练模型。实况与校验按事件时间左闭右开，逐格复算 4,615 格，核对 30 条产品线路组合。检查覆盖主要数值和引用，未对每句自由文本做完整语义证明。','',
'审计输出中的 20 项差异来自 10 份报告的两项检查。摘要与底稿逐字不同是诊断信息，聊天正文缺 E1–E5 标号是实际差异。底稿有五段与 E1 至 E7，主要数值和措施引用均可追溯。','',
'## 之前反馈的四组补测','',
'- [改截止时间](用户改截止-extra.json) 保留全域 6 月 23 日 18:15 至 21:15 的 498 次。FDR-01 从 6 月 1 日零点到 6 月 5 日 08:00，120 小时变为 104 小时，均为 385 次。删掉的 16 小时该走廊没有新增落雷。','- [跨日](用户跨日-extra.json) 到 6 月 5 日 24:00 归一到 6 月 6 日零点，FDR-05 共 248 次。','- [反问](用户反问-extra.json) 保留全域时段与走廊截止，明确追问走廊起点。补零点后分别为 498 和 248 次。','- [时长](用户时长-extra.json) 6 月 23 日 18:15 起查 1、2、3、5 小时，分别为 424、473、498、539 次。上述四组使用规则入口，未计入附件总数。','',
'## 问题记录与复测条件','']
bugrows=[]
for num,(sev,title,plan) in issues.items():
 if num in ('01','02'):continue
 ids='、'.join(k for k,t in v.items() if t[1]==num)
 md += [f'### AE-{num}　{title} · {sev}', '',ids,'',plan,'']
 bugrows.append([num,title,sev,ids,plan])
md+=['## 单项记录','',*table(['编号','优先级','单项','组','实测','三轮响应数'],[[f'[{r[0]}](traces/{r[0]}_M1.json)',r[1],r[5],r[6],r[8],r[11]] for r in records]),'',
'## 证据与定位','',
'- [问答及工具核对](audit.json) · [各时段独立计算](windows.json) · [预测及校验复算](crosscheck.json) · [界面请求与显示内容](browser.json)。每条用例在 traces 中有五份文件。M 为模型配置，R 为规则配置。追问和拒答可能没有模型请求。','- [历史播放暂停](E04-play.png) · [真实观测帧](E01-frame.png) · [切到问答](E01-ask.png) · [校验大屏](E10-screen.png) · [校验问答](E10-ask.png) · [流中断](E14-offline.png) · [断流后问答](E14-chat.png) · [结束](E15-end.png) · [结束后问答](E15-chat.png)。断流通过隔离服务发送首帧后主动关闭事件流复现。','- 代码定位见 agent/planner.py 的 _plan、parse_line 和排行识别分支，agent/turn_output.py 的报告与追问组装，scripts/lightning_agent.py 的 build_worker 和 review，dashboard/src/atlas/Atlas.vue 的 switchMode 和 stop，realtime/replay_gateway.py 的 Question、respond 与 forecast_audit。','- [项目默认后端](default.log) 626 项通过，[前端](ui.log) 67 项通过。[强制本地环境](backend.log) 579 项通过、47 项失败。此配置覆盖了现有部分测试的模拟数据前提，恢复默认环境后全部通过。两者与本报告的验收统计分开。预探测目录 preflight 中的初筛判分已废弃。','- 复测时在项目目录用 .venv 下的 Python 执行 results/agent_ae_20261228/suite.py rule。脚本跳过已有证据，在独立目录副本中保留 design.md、sse_*.json 及脚本并新建空 traces 目录后再测。deepseek 参数会产生真实费用。frames.py 读取本机 8876 服务，browser.ps1 运行隔离界面验证，extra.py 为规则补测，audit.py 核对数值。report.py 依据本次人工判定生成报告，换版须重新审阅 findings.txt。']
write('验收报告.md','\n'.join(md))
def tab(head,rows):
 return '<table><thead><tr>'+''.join('<th>'+h(x)+'</th>' for x in head)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+h(x)+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table>'
page="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>雷电智能问答 · 验收报告</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f6fa;color:#182d43;font:15px/1.75 "Microsoft YaHei",sans-serif}main{max-width:1120px;margin:auto;padding:32px 20px 80px}header{background:#102c44;color:white;padding:32px;border-radius:16px}h1{margin:6px 0 18px;font-size:clamp(25px,4vw,38px)}header small{color:#97e3d9;letter-spacing:2px}header p{color:#dfebf5}nav{display:flex;gap:10px;flex-wrap:wrap;margin:22px 0}a{color:#096777;text-decoration:underline;text-underline-offset:4px}nav a{padding:6px 10px;background:white;border-radius:6px}article,.card,aside{background:white;padding:20px 24px;border-radius:12px;margin:10px 0}article{overflow:auto}h2{font-size:21px;margin:24px 0 8px}h3{font-size:17px;margin:2px 0 8px}table{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px}td,th{padding:8px 14px;border-bottom:1px solid #e3eaf1;text-align:right}th:first-child,td:first-child{text-align:left}th{background:#e8eff6}tr:last-child{font-weight:700}summary{cursor:pointer}.card>summary{display:grid;grid-template-columns:88px 1fr auto;gap:10px;align-items:center}.card>summary:before{content:none}.card small{font-weight:bold;color:#50647e}.card{padding:15px 20px}section{border-top:1px solid #dfe7ef;padding-top:14px;margin-top:15px}section summary{padding:7px;color:#215b7e}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f7fb;padding:15px;font:14px/1.8 "Microsoft YaHei",sans-serif}footer{padding-top:14px;font-size:13px;word-spacing:8px}span{border-radius:6px;padding:3px 9px;font-weight:bold;font-size:13px}.bad{color:#a32f20;background:#ffeae4}.ok{color:#076450;background:#ddf6ed}.warn{color:#79520a;background:#fff2d0}aside{position:sticky;top:0;display:flex;gap:8px;flex-wrap:wrap;align-items:center;border:1px solid #dbe5ef;padding:12px}input,select{border:1px solid #ccd9e2;padding:9px;border-radius:5px;font:inherit;max-width:100%}input{flex:1;min-width:155px}.metrics{display:flex;gap:30px;flex-wrap:wrap}.metrics b{font-size:28px;color:#a3ecdf;margin-right:6px}.images{display:grid;grid-template-columns:repeat(auto-fit,minmax(224px,1fr));gap:12px}img{width:100%;border-radius:6px;display:block}details[open]>summary{color:#076777}p{overflow-wrap:anywhere}@media(max-width:590px){main{padding:10px}.card>summary{grid-template-columns:1fr auto}.card strong{grid-row:2;grid-column:1/3}.metrics{gap:12px}aside{position:static}}
</style><main><header><small>2026.12.28　 /　 A–E　 /　 本地验收</small><h1>雷电智能问答测试报告</h1>"""
page+=f'<div class="metrics"><div><b>65</b>项已执行</div><div><b>{passed}</b>项通过</div><div><b>{fail}</b>项失败</div><div><b>{policy}</b>项涉及口径</div></div><p>暂不通过验收。44 项 P0 中有 {p0[2]} 项失败。口径项包含在失败数内。全部 65 项均有三轮模型配置和两轮规则记录。</p></header>'
page+='<nav><a href="#list">逐项检索</a><a href="#plan">问题与建议</a><a href="验收报告.md">完整报告</a><a href="逐项结果.csv">下载明细 CSV</a><a href="audit.json">断言记录</a><a href="browser.json">页面请求</a></nav>'
page+='<article><h3>优先处理</h3><p>① 保留上轮日期、线路和预测产品，让“再看 13:00”直接调整时分。② 保存页面切换前的回放状态，让问答能查到大屏已有的指标。③ 支持多线路任务与报告修改，保留可以核验的证据编号。</p>'+tab(['组别','执行','通过','失败','其中口径待定'],summary)+'</article>'
page+='<article><h3>如何读这份结果</h3>'+''.join('<p>'+h(x.lstrip('- '))+'</p>' for x in md[md.index('## 复现方式和判分边界')+2:md.index('## 数据核对')-1])+'</article>'
page+='<article><h3>同一时刻，三种产品的结果</h3><p>2026 年 6 月 15 日 12:45 起报。暴露杆塔阈值为 35%。点击查看<a href="crosscheck.json">独立复算</a>。</p>'+tab(['产品 / 头','结束','FDR-05 风险','暴露杆塔','POD','FAR','CSI'],[[p+' / '+str(x['head']),x['window'][1][11:16],f"{x['risks']['FDR-05']['risk_score']:.4f} "+x['risks']['FDR-05']['risk_level'],str(x['risks']['FDR-05']['exposed_towers'])+'/295',*[f"{x['metrics'][j]:.4f}" for j in ('POD','FAR','CSI')]] for p,x in cross.items()])+'<p>6 月 15 日 11:45 至 12:45 总计 3,101 次。该时段四帧为 626、584、630、1,261 次。FDR-05 走廊占 13 次。<a href="windows.json">查看 17 个独立统计区间与范围组合</a></p></article>'
page+='<article><h3>浏览器复现</h3><div class="images">'+''.join(f'<a href="{p}.png"><img loading="lazy" src="{p}.png" alt="{n}">{n}</a>' for p,n in zip(['E01-frame','E01-ask','E10-screen','E10-ask','E14-offline','E14-chat','E15-end','E15-chat','E04-play'],['回放首帧','切页后缺时段','预测校验','问答未取数','断流清空','断流后问答','正常结束','结束后问答','历史播放与暂停']))+'</div></article>'
page+='<h2 id="plan">问题与建议</h2>'+''.join(f'<article><details><summary><b>AE-{i}　{title}</b>　{sev}</summary><p>{ids}</p>{plan}</details></article>' for i,title,sev,ids,plan in bugrows)
page+='<h2 id="list">逐项记录　·　展开查看实际问答与五轮证据</h2><aside><input id="q" placeholder="用例号、问题或关键词"><select id="g"><option value="">全部分组</option>'+''.join(f'<option>{x}</option>' for x in 'ABCDE')+'</select><select id="p"><option value="">全部优先级</option><option>P0</option><option>P1</option></select><select id="s"><option value="">全部结果</option><option>通过</option><option>失败</option><option>口径</option></select><b id="count">65 项</b></aside>'+''.join(cards)
page+="""</main><script>const get=id=>document.getElementById(id);function filter(){let n=0;document.querySelectorAll('.card').forEach(a=>{a.hidden=!['g','s','p'].every(i=>!get(i).value||a.dataset[i]===get(i).value||(i==='s'&&get(i).value==='失败'&&a.dataset.s==='口径'))||!a.textContent.toLowerCase().includes(get('q').value.trim().toLowerCase());n+=!a.hidden});get('count').textContent=n+' 项'}document.addEventListener('input',filter)</script></html>"""
write('index.html',page)

