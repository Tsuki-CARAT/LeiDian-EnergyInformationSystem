# 主子智能体与多轮研判（#18）

在 VS Code 选择“课设｜启动智能体与 SSE 联调页”，按 F5 后访问 [本机联调页](http://127.0.0.1:8765/)。使用默认 mock 模式，点击“新对话”，依次点击“连续研判”下的四个按钮。展开每轮记录可对照计划、子图、耗时、证据和原始答复。

| 轮次 | 输入 | 应看到的行为 |
| --- | --- | --- |
| 1 | MOCK-LINE-001 风险怎么样？ | AQ9 追问起报时刻，无工具调用 |
| 2 | 2026-06-01 08:00，双头产品未来 3 小时，结合前一小时实况。 | AQ4 查走廊实况、评估线路风险、查走廊概率，第四轮汇总。实况 07:00 至 08:00，预测有效期 08:00 至 11:00 |
| 3 | 那 MOCK-LINE-002 呢？ | 时间与预测头保持不变，三个工具重新执行，产生新的调用 ID |
| 4 | 生成同一时刻的预警报告。 | 核对能力后调用 `build_report`，报告列出全域概况、重点线路和关注线路，沿用起报时刻和预测窗口 |

再开一个窗口单独问“那 MOCK-LINE-002 呢？”，应追问起报时刻。点击“停止”或回放结束后问“当前落雷”，应要求恢复回放或指定时刻。历史回放与真实在线监测有区别。

## 计划与证据

主图按 `decompose → agent → tools → review → agent` 运行。主图保存待执行步骤、已完成步骤和本轮已核验证据。每次派发一个受限的 LangGraph 子图，子图按角色检查工具权限，执行后校验输出和请求条件，再回填同一调用 ID 的 ToolMessage。

| 子图 | 允许的入口 |
| --- | --- |
| 实况与历史 | `query_lightning` |
| 格点预测 | `query_grid_probability` |
| 线路研判 | `assess_line_risk`、`rank_risk_lines` |
| 措施与报告 | `search_measures`、`build_report` |
| 能力核查 | `get_data_capabilities` |

报告由工具内部确定性聚合，其引用在 `data.evidence`。主图按规划器调用次数计数，含最终汇总，子图切换不重置计数。默认六轮，设为三轮时 AQ4 可以完成三步取证，但不能再汇总，返回 `max_iterations`。

`POST /api/chat` 继续接收 `message`、上一轮返回的 `context`、可选的 `current_frame` 与 `max_iterations`。每个窗口独立持有上下文。新会话省略上下文或传空对象。服务端仅缓存编译好的图，每次请求新建消息、计划、计数和证据，禁止将工具结果塞回上下文。

- `time` 为用户指定时刻或历史查询起点，`start_time/end_time` 为实况窗口，`line_id/cell_id` 标识范围。当前帧按事件时间校验。只切换线路时重新取证。联合研判后单查实况会复用前一小时的起止时间，起报时刻单独保留。新指定的时间或当前帧优先，原窗口有歧义时先追问。
- `product/head` 为产品和从 1 开始的预测头。北京时间向下对齐到 15 分钟帧，重新计算左闭右开的 `valid_start/valid_end`，忽略客户端自填的有效窗口。换产品不继承旧预测头。仅给产品时追问预测头。先给预测头时保留意图、时间和范围，补齐产品后再检查头编号并计算有效窗口。
- `plan` 显示每步参数与 completed、failed 或 skipped，`completed_steps` 列出完成序号。`evidence` 用调用 ID 关联 `trace` 中的完整观测。每次执行可查看 `subgraph`、`tool`、`args`、`result`、`elapsed_ms`、`decision` 和 `reason`。
- `status` 表示图的终止状态，业务方需同时检查 `ok` 和 `outcome`。只有 answered 为完整业务结果。clarify 要补参，refused 表示能力边界，partial 仅可引用已核实部分，error 和 limit 不作完整结论。最终回复为 `answer`。工具返回的起止时间须与请求相符，缺少时长或结束时刻时先追问。预测结果须匹配数据模式、版本和有效窗口。报告须能从正文引用查回对应的实况、格点、排行和指定线路证据。

## 数据边界与复测

离线 RulePlanner 不访问外部模型。省略预测条件沿用原共享模拟帧，无指定头。显式条件示例为 `"forecast": {"product": "1h_3h", "head": 2}`。仅 mock 模式用独立、可复现的合成测试场 `synthetic:forecast-v1`，由产品、起报帧、预测头和格点编号生成，供格点、线路和报告共用。能力接口将 `synthetic_heads` 与共享帧的 `registered_products` 分开。测试场没有预测效能，不能据此安排作业。

| 产品 | 时窗定义 |
| --- | --- |
| 1h_24 | 第 n 头从起报后 n−1 小时至 n 小时 |
| 3h_8 | 第 n 头从起报后 3(n−1) 小时至 3n 小时 |
| 1h_3h（双头） | 从起报开始累计 1 或 3 小时 |

按 [#17 说明](issue17.md) 切换到本地历史模式后，连续研判示例会换为本地线路。缺预测时仅保留已查到的实况和缺项说明，取消依赖预测的后续步骤。报告不可用时在能力核查后停止。外部规划器、真实预测、历史推送和正式报告分别见 #19 至 #22。

在项目根目录的 PowerShell 中可执行下列命令。专项用例包含合成历史数据、缺预测文件、返回条件错配、多窗口并发与能力变化，测试无需外部服务。

```powershell
$env:LIGHTNING_DATA_SOURCE = "mock"
.\.venv\Scripts\python.exe -m pytest -q tests/test_multi_agent.py tests/test_local_observations.py
.\.venv\Scripts\python.exe -m scripts.lightning_agent --interactive
.\.venv\Scripts\python.exe -m pytest -q tests model_training/tests
```

命令行带 `--save` 可在本地保存最近一轮的完整轨迹。请勿上传教学数据、报告或本机运行输出。
