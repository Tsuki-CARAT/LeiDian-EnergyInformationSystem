# Kafka Gateway

`kafka_gateway.py` 是第七步新增的独立网关。它消费指定的第六步完整窗口 topic 和冻结预测 topic，校验来源后提供 JSON/SSE。它不会修改现有 8876 大屏或 Agent。

```powershell
.\.venv\Scripts\python.exe realtime/kafka_gateway.py `
  --window-topic lightning-windows-step6-20261229175029 `
  --prediction-topic risk-predictions `
  --port 28877
```

接口包括 `/health`、`/snapshot`、`/frame/{window_index}`、`/prediction` 和 `/sse`。没有 96 个完成标记、预测 hash 或完整 Kafka 证据时，状态会是 `unavailable`，旧 frame 会被清空。

独立展示页位于 `/dashboard`。它只读取本网关的快照、窗口帧、预测状态和 SSE，不改变 8876 默认大屏。

Atlas 可选 Kafka/Flink 模式使用 `scripts/serve_dashboard.py --data-source kafka_flink` 启动。该模式仍加载 Atlas 和 AskDesk，不替换页面。只有实时监测模式及其智能问答重新连接动作读取网关的 observation SSE，历史回放、风险预测和 Agent 工具继续使用本地数据源。

输出契约见 `realtime/kafka-flink/schemas/lightning-gateway-frame.schema.json`。详细验收见 `docs/kafka-flink-step7-report.md`。
