# Issue #4 智能体与 SSE 联调指南

**本机演示用共享模拟帧，规则规划器离线工作。** 已对接团队提交 `19c0556` 中的 JSON Schema 1.0.0。这里验证工具调用、回放和边界处理。真实预测、生产实时链路及外部模型推理尚未验证。

## 一分钟演示

1. VS Code 打开包含 `.venv` 的项目根目录。已有环境直接运行，新机器先按[开发环境说明](开发环境.md)安装 Python 3.11 依赖。无需密钥。
2. 在“运行和调试”中选择“课设｜启动智能体与 SSE 联调页”，按 F5，看到 Uvicorn 启动提示后打开 [本机联调页](http://127.0.0.1:8765/)。仅在本机运行。按 Shift+F5 停止服务。
3. 点“联合研判 · 三轮工具调用”，展开回复下方的轨迹，核对前一小时落雷、线路研判、格点概率的调用顺序、参数、耗时和来源。
4. 点“新对话”，问“MOCK-LINE-001 风险如何？”应先追问。补充“2026-06-01 08:00”，再问“那 MOCK-LINE-002 呢？”。新对话清空上下文。规则规划只覆盖已定义的问法。
5. 点“开始回放”，再点“查询当前回放帧”。核对结果按点击时的事件帧统计。点击停止，再问当前情况，系统应提示没有可用帧。
6. 点“生成模拟报告”和“超范围拒答”。如要核对循环上限，在终端执行下面的上限测试。右上角接口文档使用 FastAPI 自带 Swagger UI，离线环境可直接查看 [工具定义 JSON](http://127.0.0.1:8765/api/tools)。

## PowerShell 命令

从根目录执行。若服务已通过 VS Code 启动，跳过第一条。

```powershell
.\.venv\Scripts\python.exe -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765
```

另开终端，依次验证。

```powershell
# 联合研判，默认上限 6
.\.venv\Scripts\python.exe -m scripts.lightning_agent
# 多轮交互，空行退出
.\.venv\Scripts\python.exe -m scripts.lightning_agent --interactive
# 限制为 3 轮后应明确停止，退出码 1 属预期
.\.venv\Scripts\python.exe -m scripts.lightning_agent --max-iterations 3
# 从倒数第二帧开始，应收到 frame、frame、end
curl.exe -N "http://127.0.0.1:8765/api/replay?start=94&speed=4&loop=0"
# 模型模块和本阶段回归测试
.\.venv\Scripts\python.exe -m pytest -q tests model_training/tests
# 重新生成本地验收记录，不需要提前启动服务
.\.venv\Scripts\python.exe -m scripts.verify_issue4
```

VS Code 命令面板“任务: 运行任务”也可选择“课设｜Issue 4 本地验收与导出报告”。批量验收生成 `results/agent_eval.md`、`agent_trace.json`、`risk_report.md`、`sse_sample.json` 和 `realtime_report.md`。单次命令行的 `--save` 会覆盖最近轨迹，批量验收可重建整组。不要把结果目录和 .env 加入 Git。

## 接口与分工

| 请求 | 使用方式 |
|---|---|
| GET /api/capabilities | 核对注册产品、时段、模拟线路、可用与不可用能力 |
| GET /api/tools | 7 个工具的入参 JSON Schema 和成功 data 的结构定义 |
| GET /api/tools/{name} | 单个工具的字段定义 |
| POST /api/tools/{name} | 提交参数 JSON，直接取得工具结果，空参数用 `{}` |
| POST /api/chat | 提交 message，按需传入上次的 context、当前展示帧 current_frame、max_iterations。返回 answer、status、outcome、context、trace、sources |
| GET /api/replay | SSE 流。参数 speed 为 0.1–100，start 为 0–95，loop 为 0 或 1。默认 1、0、0 |

聊天接口用 `outcome` 判断答复类型。`status=answered` 仅表示 LangGraph 已生成最终回复，错误提示和拒答也会结束本轮对话。可用 `python -m pytest -q tests/test_chat.py` 复核以下行为。

| 问句（均以 `2026-06-01 08:00` 开头） | 预期结果 | 工具轨迹 |
|---|---|---|
| 格点 1.5 概率、格点 abc 概率 | `ok=false`，`outcome=error` | `query_grid_probability` 保留原编号，入参校验失败。读取 `trace[0].result.error`，无概率数据 |
| MOCK-LINE-001 哪座杆塔风险最高 | `ok=true`，`outcome=refused` | 只调用 `get_data_capabilities`，说明 2 km 格点无法定位单塔，建议查询这条线路的走廊风险 |
| 格点编号是 2307，概率是多少？ | `answered` | `query_grid_probability` 只查 2307，模拟概率为 18%。若改为 4615 则返回 `error` |
| MOCK-LINE-001 第3基杆塔风险如何？ | `refused` | 只调用 `get_data_capabilities`。按杆塔编号询问时同样拒答 |
| 至 08:150 的落雷次数、MOCK-LINE-001.5 风险 | `clarify` | 无工具调用，请用户补充完整有效的时间或线路编号 |

落雷追问需原样传回上次的 `context`。其中 `time` 为开始时间，`end_time` 为工具实际采用的结束时间，查询区间左闭右开。例如先问“2026-06-01 08:00 至 08:15 全域落雷”，再问“那 MOCK-LINE-001 呢？”，两次均查同一时段，模拟结果均为 1 次。只换范围时，即使回放已推进也保留原时段。明确说“当前”会改用新帧，明确指定新的开始时间则重新计算结束时间。旧版落雷上下文缺失结束时间时会先追问。

```powershell
$body = @{ message = '2026-06-01 08:00 联合研判 MOCK-LINE-001 风险，回看一小时' } | ConvertTo-Json
Invoke-RestMethod -Uri http://127.0.0.1:8765/api/chat -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

浏览器客户端按对话分别保存 context。服务端不把不同客户端的对话放在全局变量中。遇到停播、结束、断线必须清空 current_frame。前端若独立启动，建议开发服务器将 `/api` 反向代理至本机 8765 并关闭 SSE 缓冲。当前未与组员的大屏连通实测。

```javascript
const stream = new EventSource("/api/replay?start=32&speed=1&loop=0")
let currentFrame = null
stream.addEventListener("frame", event => {
  const payload = JSON.parse(event.data)
  currentFrame = payload.frame_time
  console.log(payload.frame_index, payload.mode, payload.frame.probability_grid)
})
function stop() {
  currentFrame = null
  stream.close()
}
stream.addEventListener("end", stop)
stream.onerror = stop
```

每条 frame 事件的外层字段为 `mode=replay`、`status=playing`、`is_mock=true`、`frame_index`、`frame_count`、`frame_time`、`progress`、`replay_ts` 和 `frame`。progress 表示全天进度。end 事件包含状态 ended 和最后一帧元数据。循环播放到当日末尾后从帧 0 继续。基准播放间隔约 800 ms，受系统时钟精度和传输时间影响。

## 7 个工具

成功结构为 `{ok,tool,query,data,sources,caveats,summary}`，失败结构为 `{ok:false,tool,error}`。入参不接受未定义字段。带问号的为可选参数。

| 名称 | 入参 | 行为 |
|---|---|---|
| query_lightning | start_time、end_time、line_id?、top_n? | 起止必填，左闭右开，限于当前观测源覆盖时段，可跨多日，事件按原始时间过滤，保留零帧，走廊按去重格点计数 |
| query_grid_probability | time、line_id?、cell_id?、top_n?、threshold? | 单格和线路互斥。格点概率统计、阈值计数、热点。默认 0.20 是演示阈值 |
| assess_line_risk | line_id、time | 读取独立合成杆塔映射，按任务书 §5.2 聚合全体杆塔，返回风险分、四级颜色、暴露数和口径 |
| rank_risk_lines | time、top_n? | 以未舍入分数排序，完整分布与截断后的排行分开 |
| search_measures | query?、risk_level?、line_id?、top_k? | 只查本地 10 kV 适用条目，逐条保留原始 citation。只有明确匹配时关联规程编号 |
| get_data_capabilities | 无 | 只注册现有的模拟产品，返回本地知识库状态 |
| build_report | time、lookback_minutes、forecast?、line_id?、top_n? | 从格点、排行、指定回看时长的实况和措施工具生成带证据编号的五段 Markdown。缺库明确降级 |

## 架构与使用边界

- 主图在 agent 与 tools 之间循环，工具子图分为实况与历史、格点预测、线路研判、措施与报告四个执行角色和能力检查节点。规则规划器逐步检查上一步结果，失败即停止，推理层只汇总实际观测。当前没有独立 LLM 子代理，尚未配置外部推理。每条用户消息重置轮次，默认 6 轮，最终整理答复也占一轮。
- `agent/data_provider.py` 校验 [Schema](../model_training/schemas/probability_frame.schema.json) 和[模拟样例](../model_training/mock/probability_frame.mock.json)。将单帧按同一相对时间偏移派生成 96 帧，空间矩阵及事件位置保持不变。模拟日为北京时间 2026-06-01，帧 32 与原样例逐字段相同。UTC 的前一日 16:00Z 即北京时间当天 00:00。查询时刻向下对齐，返回 requested_time 和 frame_time。事件查询用原始区间。
- 共享帧保持 65×71，西南原点，cell_id = row × 71 + col。样例仅覆盖 1h_24，未标注预测头和预测有效窗口。没有 current_ka 时将强度、极性返回 null。不会把缺失信息解释成零，也不会将 3 小时替换成 3.5 小时。
- [合成杆塔映射](../agent/demo_towers.json) 仅供演示。共享样例的 line_risks 原样保留在 SSE 中。M6 的模拟聚合结果独立计算，不能将 risk_probability 直接映射为风险分。正式联调前需与 #2、#3 确认预测头、有效期、电流、校准阈值及 M4 四级风险表的提供方。三方尚未共同验收。
- 本地措施库由 LIGHTNING_DATA_DIR 指定，仅在本机读取。库缺失时演示可继续，报告标出缺项。其余工具只使用模拟数据。不要把真实观测、模型权重、密钥或含本地引用的轨迹上传到公共仓库。
