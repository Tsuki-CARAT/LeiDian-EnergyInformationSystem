# Kafka/Flink 第八步第一阶段

## 目标

把冻结模型导出的真实预测帧与对应时间段的真实观测统一到一个可复现回放时钟中。该阶段使用独立 topic，未修改前端、Agent、8876 服务或既有 Kafka topic。

## 真实数据来源

- 观测源 `02_原始数据/lightning_points_202606.csv`
- 观测源 SHA-256 `f30fc2737ed2c76e0e7600b1fc3cd17d0b34528b9a92abdbcbeab63b9f36cee6`
- 预测索引 `results/forecast_exports/index.json`
- 预测索引 SHA-256 `9a77f054edb93ae4085120099ed77ab92e6ef15c83e1ccbec0a140c8b098d539`
- 冻结校验 ID `00ba739b0e51ef756f8010eb85082fa6dfe7f3f9105c09941d524d2a80212acc`

导出索引包含 68 个帧，其中 `1h_24` 48 帧、`3h_8` 16 帧、`1h_3h` 4 帧。两组起报时刻是 2026-06-21 21:30 和 21:45，回放默认覆盖 2026-06-21 21:30 至 2026-06-22 21:45。该区间内有 191 条真实观测记录。

## 消息契约

- 观测 topic 复用 `lightning-event.schema.json`，保留 `event_time`，并在实际发送时写入 `replay_ts`。
- 预测 topic 使用 `risk-prediction-replay.schema.json`。它保留产品、head、有效起止时间、三组 65×71 网格、模型版本、校准版本、阈值、导出 stem、sidecar hash 和 `is_mock=false`。
- 控制 topic 使用 `replay-control.schema.json`，发送 `BEGIN` 和 `END`，携带运行 ID、数据 hash、预测索引 hash、产品清单和记录计数。
- 观测与预测按 `event_time` 共用同一调度序列。预测在同一时刻优先发送，所有数据消息的 `replay_ts` 是实际发送时刻。

## 使用方式

只读前置校验

```powershell
python realtime/kafka_replay_producer.py `
  --run-id step8-preflight-<id> `
  --topic-prefix <unique-suffix> `
  --speed 100000
```

写入隔离 topic

```powershell
python realtime/kafka_replay_producer.py `
  --run-id step8-replay-<id> `
  --topic-prefix <unique-suffix> `
  --speed 100000 `
  --publish
```

生成的 topic 名称分别是 `lightning-events-replay-step8-*`、`risk-predictions-replay-step8-*` 和 `replay-control-step8-*`。脚本不会写入 `lightning-events`、`risk-predictions` 或 `lightning-windows`。

## 阶段验收

- `tests/test_kafka_replay_producer.py` 与既有 Producer 回归测试共 9 项通过。
- 全量只读 preflight 通过，确认观测 191 条、预测 68 条。
- 预测 sidecar 文件逐个按 `index.json` 的 SHA-256 校验，identity 与 sidecar 一致。
- 本阶段尚未接入前端，也未改变现有网关消费的 topic。性能报告和前端接入属于后续阶段，需要单独授权。
