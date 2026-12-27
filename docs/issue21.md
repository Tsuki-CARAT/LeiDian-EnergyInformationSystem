# 历史回放与当前帧问答

对应任务书 §6、§7.2、§7.5、第八节及扩展要求第 1、2 条。仅验证历史数据回放与显示链路。这里的“当前”指浏览器收到的历史窗口，不能用于在线监测或生产决策。

## 本地运行

在仓库根目录用 VS Code 打开“课设｜Issue 21 历史回放与当前帧问答”。沿用本机 .env 中的 LIGHTNING_DATA_DIR，指向校验通过的教学包。命令行等价启动方式如下。

~~~powershell
$env:LIGHTNING_DATA_SOURCE = "local"
$env:LIGHTNING_AGENT_PLANNER = "rule"
$env:LIGHTNING_FORECAST_DIR = "results/forecast_history/2026-06-23"
.\.venv\Scripts\python.exe -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765
~~~

- [6 月 15 日整日循环](http://127.0.0.1:8765/?live=1&speed=1&start=0&loop=1) 使用任务书日期，按北京时间分窗。选择[手动起点](http://127.0.0.1:8765/history)可先拖动滑块，连接后滑块由服务端推进。
- [6 月 23 日同帧预测](http://127.0.0.1:8765/?live=1&day=2026-06-23&product=1h_3h&head=2&speed=1&start=0&loop=0) 需按 [#12 交付说明](../model_training/results/delivery.md) 在本机准备当日导出。若只取得 [#11 双起报样例](issue20.md)，改用其目录并从 6 月 21 日第 86 号起点（21:30）播放，不能代替整日验收。
- 依次询问“当前帧全域实况落雷”“那 FDR-05 呢？”“那当前帧呢？”。第二问沿用原窗口，第三问使用发送时窗口。输入线路后可选择线路风险和联合研判。没有同版预测时，实况查询仍可用，联合研判只保留核验通过的证据。
- 断流、停止、结束或换播放条件时，客户端关闭旧连接、作废未完成的回复、清空当前观测与预测、问答上下文。已显示的对话保留为记录。重新点击开始回放可重连。服务端无共享的全局当前帧。

## 与大屏的接口约定

#36 的 `/api/observations/replay` 仍只返回历史观测。`/api/replay` 在 mock 模式保留原模拟契约，指定历史日或预测参数会报错。在 local 模式使用下列约定。

~~~text
GET /api/replay?day=2026-06-15&product=1h_3h&head=2&start=0&speed=1&loop=0
~~~

| 参数 | 约定 |
| --- | --- |
| day | 北京时间日期，默认 2026-06-15，须在观测覆盖日期内 |
| product、head | 成对给出。默认双头第 2 头。1h_24、3h_8、1h_3h 分别从 1 计至 24、8、2 |
| start、speed、loop | 起点 0–95，倍速 0.1–100。每帧等待 0.8 / speed 秒。第 96 帧也保留一个间隔，然后 loop=1 回到同一天的第 1 帧，loop=0 发 end 后结束 |

- `frame` 事件的 `mode=historical_replay`，`is_mock=false`。`frame_time` 为窗口起点及预测起报，`replay_ts` 为实际推送时间，`frame_index` 从 0 开始。时间含时区，前端用北京时间展示。`observation.events[].event_time` 保留事件时间。窗口左闭右开，时长 15 分钟。
- `observation.summary` 分列全量和入格，地图与工具只计入格。`grids.count` 和 `grids.max_abs_current_ka` 位于 observation 下，65 行 × 71 列，西南原点，绘图纵坐标为 64 − row。正值为正闪，负值为负闪，零值只计次数。空格峰值为 null。
- `selection` 表示所选产品与头。顶层 `forecast` 与同参 `/api/forecast` 一致，包含预测原场、版本、阈值、有效窗及排行。按起报对齐，不把本帧 15 分钟落雷当成整个有效窗的标签。事后对照另查 `/api/forecast/verification`。观测内部的 forecast 保持 null。
- `forecast_status=unavailable` 时顶层 forecast 为 null，`clear_forecast=true`，显示 `forecast_error` 并清空旧预测。观测文件或清单失效会发 `end`，状态为 `source_changed`。正常结束状态为 `ended`。收到 end 或连接异常后清空两层并调用 EventSource.close()，不要使用 end 中的最后时刻提问。
- 正常播放到末帧时，由网关控制显示间隔。客户端收到 end 立即清空。连接异常、用户停止或切换播放条件时也应立即清空，无需等满一个间隔。#36 纯观测接口和 mock 流维持原结束时序。
- 当前分支提供 FastAPI 历史联调页。#16 的 Vue 开发代理可以转发上述两个接口。其模拟页面检查 data.frame 和 is_mock，正式接入时需按 mode 分支解析、切换图层并接收本地问答。代理连通不代表正式 Vue 页面已完成历史图层验收。

## 当前帧与多轮问答

1. 调用 `POST /api/chat` 时，`current_frame` 取发送时的 `frame_time`。`replay` 传同一帧的 product、head、所选 line_id 以及 `forecast.meta.sidecar_sha256`。页面上没有预测时明确传 `sidecar_sha256: null`。旧客户端可以省略 replay 或摘要，但无法证明首次查询与页面同版。
2. 问“当前帧线路风险”时，即使首轮需要追问线路，响应的 `context.replay_binding` 也会保留北京时间起报、产品、头和摘要。每轮原样回传 context，勿用新播放帧覆盖其中字段。补线路或换线沿用该绑定。明确提问“当前帧”时改用发送时的选择。问句给出的其他起报、产品、头或线路优先，切换预测场后按新查到的证据绑定。
3. 同一预测场的版本已变、文件撤回或原先缺帧后补发时，接口返回 HTTP 503 和中文刷新提示，不返回错版答案、工具轨迹或证据。此时保留原 context，刷新回放后重新询问当前帧。若预测仍缺失，联合研判保留已核验的实况。单独查实况不依赖预测版本。

## 可复现验收

以下命令在相同 local 环境执行。报告和截图含本机教学信息，只保存在被忽略的 results 目录，勿推送。

~~~powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_history.py tests/test_history_timing.py tests/test_active_observations.py tests/test_observation_regressions.py
.\.venv\Scripts\python.exe -m scripts.verify_issue21 --day 2026-06-15
.\.venv\Scripts\python.exe -m scripts.verify_issue21 --day 2026-06-23 --product 1h_3h --head 2 --require-frozen
~~~

普通核验用 DuckDB 直接扫描 CSV，逐窗对账每个格点的次数、峰值，比较 SSE 与问答的正负闪、总数、峰值和两端时间。成功后更新 `results/realtime_report.md` 与按日期、产品、预测头命名的 JSON 日志。严格模式另要求同一选择覆盖整日 96 个冻结起报。它不代替 #20 的全产品发布核验。测试中的整日冻结格式样例完全合成，只检查协议。

在已启动服务的本机，另开终端运行可选的 Edge 无头浏览器验证。脚本使用临时回环转发器切断活动连接，确认断流后清空、重连和无帧追问。使用 #16 Vite 代理复验时，先让 Vite 的 REPLAY_PORT 指向网关，再给测试终端设置 REPLAY_PROXY_PORT 为 Vite 监听端口。页面仍来自网关。

~~~powershell
npm.cmd install --prefix results/issue21-browser --ignore-scripts --no-fund --no-audit playwright-core@1.55.0
$env:NODE_PATH = (Resolve-Path results/issue21-browser/node_modules).Path
$env:REPLAY_PORT = "8765"
node scripts/verify_replay_page.cjs
~~~

浏览器脚本从编号 94 和 95 分别以 0.5 倍速启动，记录 23:45–00:00 窗口的显示时长和动画帧采样数，预期约 1.6 秒。另在末帧主动停止和切断连接，检查时间、指标、预测与问答状态清空。浏览器版本、运行记录和截图位于 `results/issue21-browser/`。本地 SSE 不覆盖 Kafka、Flink、水位线、迟到处理、checkpoint、分区或背压。
