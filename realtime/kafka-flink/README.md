# 独立 Kafka/Flink 环境（第 3 至 6 步）

这是与主界面/agent 解耦的容器基础设施。Kafka/Flink 使用独立 Compose project。第 4 步 Producer、第 5 步 SQL 基线和第 6 步去重、迟到、检查点恢复均已完成本机验收，不接管 8876。

## 版本和范围

- Kafka 3.9.1，KRaft 单 broker，仅本机演示。
- Flink 1.20.2，JobManager + 一个 TaskManager、2 slots。
- SQL Kafka connector 3.3.0-1.20，挂载为只读。
- 宿主机监听仅有 `127.0.0.1:29092` 和 `127.0.0.1:28081`。
- Docker project `lightning-stream`，网络 `lightning-stream-network`，数据卷 `lightning-stream-kafka-data` 与 `lightning-stream-flink-checkpoints`。

## 启动

从项目根目录执行

```powershell
docker compose -p lightning-stream -f realtime/kafka-flink/compose.yaml config
docker compose -p lightning-stream -f realtime/kafka-flink/compose.yaml up -d
docker compose -p lightning-stream -f realtime/kafka-flink/compose.yaml ps
```

Flink REST 健康状态

```powershell
Invoke-RestMethod http://127.0.0.1:28081/overview
```

Flink REST 只证明基础服务健康。Producer 数据可由 Kafka consumer 和 offsets 独立核验，第 5、6 步验收作业已运行完毕并停止，基础设施仍保留。

## Topic 和已验收数据

已创建三个 topic，单分区、单副本，保留 1 天。

- `lightning-events` 保存 CSV 观测事件。
- `risk-predictions` 保存冻结模型格点帧。
- `lightning-windows` 保存第 5 步的 4,751 条稀疏窗口格点记录。第 6 步使用独立 `*-step6-*` topic，未向既有 topic 注入故障。

`realtime/kafka_producer.py` 调用本 Compose 容器自带的 Kafka console producer，不增加项目 Python 依赖。执行前会校验 `source_audit.json` 中原始 CSV SHA-256、总行数、样例日期记录数和入格数，并校验 frozen manifest 自摘要、产品/head、预测逐帧摘要和数组值域。检查失败时不会连接 Kafka。

已发布的验收批次为 2026-06-15。观测共 12,168 条，其中入格 12,076 条、域外 92 条。域外记录保留源坐标并带 `in_grid=false`，不能送进网格聚合。另有 `1h_3h` 冻结模型 head 1 在 2026-06-15 12:00 起报的一帧，包含 4,615 格概率、条件次数和条件峰值数组，`is_mock=false`。预测消息使用稳定 key，回放修订会向 Kafka 追加一条同 key 的版本，消费端应按 key 取最新记录。

复现时请先检查 topic。重复运行会追加 12,168 条 Kafka 记录，即使事件 ID 稳定。后续 Flink 阶段需依据 `(data_version,event_id)` 去重。

```powershell
python realtime/kafka_producer.py --date 2026-06-15 --run-id <unique-run-id> --publish
```

消息契约见 `schemas/lightning-event.schema.json` 和 `schemas/risk-prediction-frame.schema.json`。单元测试在项目根目录运行

```powershell
python -m pytest -q tests/test_kafka_producer.py
```

## 停止和清理

优雅停止仅限本项目

```powershell
docker compose -p lightning-stream -f realtime/kafka-flink/compose.yaml down
```

恢复此步骤新建的服务时使用前述 `up -d`。禁止加入 `--volumes`，checkpoint 与 Kafka data 应保留。清空数据卷属于破坏性操作，需先另行授权。不得运行另一个课设的 Compose 文件或停止其容器。

## 当前限制

Flink connector 当前通过只读挂载放入 JM/TM。已检查 REST 中 TaskManager/slots 和容器类路径存在 connector jar。若后续 Table/SQL API 暴露 dependency classloader 不可见或兼容问题，应停止在设计复核，不修改现有课设 connector 或共享 Flink runtime。

## 第六步实施结果

详细结果见 `../../docs/kafka-flink-step6-report.md`，实现和复现说明见 `../flink_job/README.md`。正式窗口及水位线延迟均为 15 分钟，整条链路采用至少一次交付语义。新建测试 topic 使用 LogAppendTime 避免历史事件时间触发保留删除。该配置不改写消息中的 event_time。网关和 SSE 属于第七步，尚未接入。

## 第七步网关

第七步新增独立 `../kafka_gateway.py`，只消费 step6 完整窗口与 `risk-predictions`，提供 JSON/SSE，默认端口 28877。它校验 96 个完成标记、源摘要、窗口哈希、冻结模型 hash 和 `is_mock=false`。断流、offset 前移或契约错误会清空旧帧并返回 unavailable。详细报告见 `../../docs/kafka-flink-step7-report.md`。
