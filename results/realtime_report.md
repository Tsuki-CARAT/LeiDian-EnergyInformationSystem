# 本地历史回放对账记录

某地区电网 10 kV 线路脱敏样本（2026）。仅验证历史数据回放与显示链路中的后端 SSE 部分。本次实测到 HTTP 客户端为止，未验收大屏、问答、在线观测或 Kafka/Flink 集群。

|日期|产品首头|入格次数|正 / 负 / 零电流|窗口|匹配预测帧号（从 0 开始）|缺预测|
|---|---|---:|---|---:|---|---:|
|2026-06-15|1h_3h|12,076|5875 / 6201 / 0|96|无|96|
|2026-06-21|1h_24|210|124 / 86 / 0|96|86, 87|94|
|2026-06-21|3h_8|210|124 / 86 / 0|96|86, 87|94|
|2026-06-21|1h_3h|210|124 / 86 / 0|96|86, 87|94|
|2026-06-23|1h_24|1,081|572 / 509 / 0|96|0–95|0|
|2026-06-23|3h_8|1,081|572 / 509 / 0|96|0–95|0|
|2026-06-23|1h_3h|1,081|572 / 509 / 0|96|0–95|0|

同一日期的观测不跨产品累加。以虚拟北京时间的左闭右开 15 分钟为窗。HTTP 回放使用 speed=100、start=0、loop=0。逐点核对 CSV v2 的时间、类型、带符号电流和格号，逐格核对 #6 离线场的次数与绝对峰值。每次均收到 96 个窗口及一条清空数据的 end。缺预测时保留实际观测，预测为 null。对不存在的日期、越界头号和起点均返回中文错误。

6 月 15 日在训练段，只回放观测。6 月 21 日使用原两次起报。6 月 23 日是验证段内独立导出的完整一天，导出时核验 34 个头，本表仅通过 SSE 抽查各产品首头。每个观测窗为 15 分钟，不能直接作为整个预报有效时段的实况。

网关在本地数据模式下显式指定 day 才读取真实历史事件。frame_time 为窗口起点，event_time 为原事件时间，replay_ts 为 UTC 推送时刻。observation.cells 仅列非空格，未列格点表示该窗口内无事件。frame 为同一起报的冻结概率，forecast 提供版本、线路排行和条件场。当前窗观察不进入预测。时间戳跨度按 15 分钟推进，演示间隔为 0.8 秒除以 speed，loop=1 到末帧后从 0 开始。

先按[复现清单](../model_training/results/delivery.md)生成两个样例和全日预测。按日期读取 results/forecast_history 下的对应子目录，缺目录则使用 results/forecast_exports。设置 LIGHTNING_FORECAST_DIR 会覆盖这两个默认位置。

~~~powershell
$env:LIGHTNING_DATA_SOURCE='local'
$env:LIGHTNING_DATA_DIR=(Resolve-Path -LiteralPath '02_原始数据').Path
.\.venv\Scripts\python.exe -m scripts.verify_history
.\.venv\Scripts\python.exe -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765
~~~

本机请求示例为 `/api/replay?day=2026-06-23&product=1h_3h&head=1&start=0&speed=1&loop=0`。无 day 沿用原演示接口。记录保存在本地 results/history_log.json，未存储事件和预测明细。窗口水位线与迟到模拟见[批处理报告](../model_training/results/bigdata_perf.md)。本次不涉及集群背压、重启恢复和端到端一致性保证。
