# Kafka 与 Flink 本机实施计划

## 当前交付状态

请优先查看[统一实时链路验收报告](../results/realtime_report.md)和[双入口运行说明](kafka-atlas-start.md)。阶段 6 至 10 已有运行或诊断记录，后续完成了 8877 全月历史回放与智能研判联动。8876 为本地 SSE，8877 使用经过核验的 Kafka/Flink 分日缓存，28877 为网关。全量预测按起报时间从本地冻结目录读取。

下文保留原设计约束和当时的阶段进度，所有待办与测试数量只对应记录时点。


## 目标与保护边界

按《能源信息系统设计综合实践》任务书 M2、M5 和扩展要求，在本机实现历史教学数据经 Kafka、Flink、网关和 SSE 输出的可复现链路。本文件记录分步计划和已完成的本机验收。已完成步骤以对应报告为依据，后续步骤仍为计划。

前端和 agent 属于保护范围。实施期间不修改现有 Vue 页面、样式、路由、构建产物、`start-dashboard.cmd`、agent 文件和现有后端 API，不切换 `127.0.0.1:8876` 的数据来源。Kafka/Flink 通过独立 Compose project、网络、容器、topic、checkpoint 卷和独立端口验收。不得停止、重建、重配、加入或向其他课设 cpw-data-platform 容器、网络、topic、checkpoint 写入数据。未来如需让现有大屏显示 Kafka 流，先另列最小改动并取得单独许可。agent 接入同理。

实施启动前重新只读核对内存、端口和容器资源。优先复用本机已缓存的 Kafka 3.9.1、Flink 1.20.2 和 `flink-sql-connector-kafka-3.3.0-1.20.jar`。本机另有独立课设 Kafka/Flink 作业正在运行，本项目不使用其现有资源。

## 数据流

```text
CSV v2 → replay producer → lightning-events ──┐
冻结预测 → replay producer → risk-predictions ├→ 独立 Flink/gateway → SSE/JSON
                                              └→ lightning-windows
```

观测和预测分别保存、传输、校验。Flink 只聚合实测事件，读取冻结预测不重新训练模型，不用实况代替预测，不补造缺失预测。

## Topic 数据契约

### `lightning-events`

Kafka key 为稳定 `event_id`。记录含 `schema_version`、`event_id`、原始 `event_time`、回放时刻 `replay_ts`、`row`、`col`、`cell_id`、带符号的 `current_ka`、`stroke_type`、`in_grid`、`data_version`、源 SHA-256 和 `run_id`。事件 ID 由源摘要和原始行序号稳定派生，不能依赖当前时间。聚合次数按既有 CSV/Parquet 口径，峰值取非空电流绝对值最大值。域外事件不能强塞到 65×71 网格。

### `risk-predictions`

按三个冻结产品发布真实格点帧。key 由 `product/head/frame_time` 规范组成。记录至少带 `valid_start/end`、产品头、窗口类型、数据切分、概率/条件次数/条件峰值 kA 网格、`model_version`、`data_version`、`frame_sha256`、`sidecar_sha256`、冻结 manifest 摘要和 `is_mock=false`。生产端完整校验来源后才发布。大帧须按有上限的 chunks 分块并核对序号、总数和摘要，所有块齐全才标记帧可用。不修剪可疑峰值、不改模型输出。

### `lightning-windows`

按 `run_id/window_start/cell_id/data_version` 作为幂等键，输出 `window_start/end`、格点、次数、最大绝对 kA、数据版本、源摘要、完成状态、晚到数量及 run 完成标记。利用明确的 window-complete marker；未完成窗口不能把缺失格点填成零。断流和错误状态与“零落雷”分开表示。

## 事件时间、水位线、幂等

- `event_time` 是保留的课程虚拟事件时间。`replay_ts` 仅描述发送时间，处理耗时另行记录。
- 按当地午夜锚定 15 分钟 TUMBLE，区间左闭右开。
- 第 5 步有序有界 SQL 基线采用 0 延迟水位线。第 6 步正式作业对齐任务书使用 15 分钟水位线延迟，并独立验证容忍范围内乱序、关窗迟到、side-output 和恢复后的关窗状态。扩成多分区时再验证 idle partition 和 min-watermark 行为，不能静默跳过慢分区。
- Flink keyed state 在固定源摘要与数据版本的 run 内以 event_id 去重，作用域为 `(run_id,data_version,event_id)`，再按窗口和 cell 聚合。传输层 producer idempotence 不替代业务去重。相同 ID 不同 payload 要告警，不能静默接受。
- 采用 at-least-once 语义，窗口输出用 key/upsert 并由 gateway 覆盖去重，不宣称端到端 exactly-once。
- 有限 CSV 重放在最后一个 partition 发布有序 end-of-input control marker。确定之前的输入全部读完后推进终止 watermark，等待末尾窗口与 checkpoint 完成。不发送假落雷，不用 processing-time 假扮事件时间。
- 每轮重放隔离 `run_id` 与 consumer group，避免重复测试污染后续演示。

## checkpoint 与故障恢复

Flink job checkpoint 写入本项目持久化 volume，记录 job id、成功 checkpoint id、状态文件、source offset、作业参数、connector 版本和恢复耗时。恢复测试仅停止/重启本项目 Flink 服务，恢复同一 job 状态，再将全部窗口与独立离线结果对账。报告如实说明 producer、Flink source/state/sink 和 gateway 的各段语义，不作 exactly-once 声称。

## 隔离部署与端口

使用单独 Compose project `lightning-stream`，独立命名 Kafka/Flink/gateway 容器、bridge network、Kafka data、checkpoint 和日志卷。建议 Kafka 容器地址 `lightning-kafka:9092`，宿主机只映射 `127.0.0.1:29092`。JobManager REST 只映射 `127.0.0.1:28081`。taskmanager 不暴露宿主机端口。现有大屏 `8876` 和其他课设 `19092`/`18081` 不动。

宿主检查时有约 32 GB RAM、Docker 约 16 GiB 可见资源。本地其他容器运行时空闲量会变，故建议预估 Kafka 768 MiB–1 GiB，JM 768 MiB–1 GiB，单 TM 1–1.5 GiB、2 slots 起步，数值以部署前检查定案。内存紧张时停止本项目 replay producer 或缩小本项目 JVM heap，不停止其他项目。

## 新适配服务和兼容范围

新增独立 `realtime/kafka_gateway.py` 和独立验收客户端/端口，提供 health、结构化 JSON 与 SSE。只有完整观测窗口发布后才发送 65×71 实况帧，并核验配套预测版本、时次、摘要。断流时标记 unavailable 并清除新客户端旧帧。

现有 dashboard EventSource 还检查当前 catalog 和逐帧事件数。因此不能假设新流能零改动复用现有前端。未经另行审批，现有大屏及 agent 保持本地 CSV/API，不消费新 topic。Kafka/Flink 先用独立 SSE/JSON 客户端完成验收。

## 按步执行、位置与交付

每步启动前先向用户报告要改的文件、命令、风险和预期结果，并取得该步批准。

| 步骤 | 做什么、在哪里做 | 完成结果与门槛 |
|---|---|---|
| 1 已完成 | 只读核对任务书、PPT、扩展要求、数据清单、项目代码、Docker/Java、端口与现有容器 | 确认可用镜像与 connector、保护范围、项目边界；校验 8 个 CSV；不动服务 |
| 2 方案 | `docs/kafka-flink-design.md`，说明本机隔离部署、schema、窗口、watermark、终止、去重、checkpoint、接入与验收 | 本文件本身为实施计划；未声称已跑真实集群 |
| 3 独立基础设施 | `realtime/kafka-flink/compose.yaml` 与 README；再次核查资源/端口后仅创建 `lightning-stream` 服务、网络和 volumes | Kafka/Flink 健康、版本、connector 装载、独立 topic 可创建，另课设资源不变 |
| 4 已完成 | `realtime/kafka_producer.py`、`realtime/kafka-flink/schemas/`、`tests/test_kafka_producer.py`；先校验 CSV SHA 和冻结帧摘要，再发送 6/15 样本及冻结预测帧 | 12,168 条原始事件、12,076 条入格事件、92 条域外事件；稳定 ID；Kafka 回读 12,168 个唯一 event ID 和 1 个 4,615 格预测 key 最新版本；5 项测试通过。566 个非空分钟批次仍待 Flink 阶段对账 |
| 5 已完成 | `realtime/flink_sql/15m_window.sql` 与 `realtime/flink_sql/verify_15m_output.py`；有界读取 Kafka 中已发布的 6/15 事件，按事件时间聚合非空格点并用 `upsert-kafka` 输出 | 作业 `bcc0e9429b02a9c6117b8a9bb145915b` FINISHED；4,751 格点窗口记录覆盖 92 个非空 15 min 窗，12,076 个事件；与 DuckDB/Parquet 逐键 count 和 peak 差异均 0；566 个分钟批次。输出 JSON 为 `results/realtime_flink_step5.json`。尚未补齐空格完整帧 / completion marker，重复与冲突 ID 故障测试、迟到 side output、checkpoint 恢复移至第 6 步 |
| 6 已完成 | `realtime/flink_job/` 与独立 step6 topic；15 分钟水位线，重复、冲突、乱序、迟到侧输出，重启本项目 TaskManager，完整 END 和 96 个完成标记 | 正式作业 `fea34286dfe4a7c86e33d47cd1374bb0`；从检查点 8 恢复，耗时 9.141 秒；443,040 格逐键次数和峰值差异均 0；27 项单元测试、独立边界验收和离线证据复核通过；详见 `docs/kafka-flink-step6-report.md` |
| 7 已完成 | `realtime/kafka_gateway.py`、网关 frame schema 与独立 28877 端口；只消费完整 step6 窗口和冻结预测，提供 JSON/SSE | 真实 topic 返回 ready，96 个窗口、65×71 网格、预测 hash 和版本均通过；断流清空旧帧；35 项测试通过；详见 `docs/kafka-flink-step7-report.md` |
| 8 性能报告 | 自动化测试和 `results/realtime_report.md` | 实测硬件/限额、吞吐、P50/P95/max 延迟、Kafka lag、Flink backpressure、checkpoint/恢复时间、对账摘要 |
| 9 回归与可选集成 | 原大屏/agent/API 回归 | 未另批不改其代码；保持 `8876` 本地模式，agent API 行为不变。UI/agent 未来接流另行审批 |

## 验收检查清单

1. 八个原始 CSV 逐个校验规范化 SHA-256；哈希不匹配时 producer 在发送消息前 fail-closed。
2. 6 月 15 日 CSV 与现存 Parquet 独立读取，确认总事件 12,168、入格 12,076、566 批。
3. 独立 DuckDB/Parquet 基准与 Flink 对比该日 96 × 4,615 格。count 差异数和 peak 差异数必须都是 0。
4. 验证 00:00、00:14:59.999、00:15、23:45、日末窗口，均按 `[start,end)` 不漏算、不重算、不跨日。
5. 重复同 ID 同 payload 不能增加 count。同 ID 不同 payload 必须错误或告警可查。
6. 关窗内迟到事件按允迟配置处理；已关闭窗迟到事件有 side-output/drop 记录，且不偷偷更新完整输出。
7. 未见 completion marker 前不补零。完成后输出完整 4,615 格，明确 count=0 与 intensity=null 口径。
8. end marker 后终止 watermark 结清末窗，不构造落雷填尾。
9. 预测帧 model/product/head/time/version/frame/sidecar hashes 必须与冻结文件一致，分块不齐不发完整帧。
10. Checkpoint 断点恢复最终对账为零差异，记录 offsets/job/checkpoint 证据。
11. Kafka/downstream/SSE 断开时返回 unavailable 并清掉本链路旧帧，不显示为当前观测。
12. 记录线程、内存、parallelism、producer/replay bytes、吞吐、latency、lag、迟到和去重、backpressure、checkpoint、源码 hash 和运行 commit。
13. Compose inspect 证明新容器只属于 `lightning-stream`；既有课设容器/网络/topic/checkpoint 未动。
14. 当前前端、agent 和现有 API 核心文件没有变化，且原有回归测试通过。

## 官方参考

- Flink 1.20 SQL Kafka connector https://nightlies.apache.org/flink/flink-docs-release-1.20/docs/connectors/table/kafka/
- Flink 1.20 DataStream Kafka connector https://nightlies.apache.org/flink/flink-docs-release-1.20/docs/connectors/datastream/kafka/
- Flink 1.20 watermarks https://nightlies.apache.org/flink/flink-docs-release-1.20/docs/dev/datastream/event-time/generating_watermarks/
- Flink 1.20 checkpoints https://nightlies.apache.org/flink/flink-docs-release-1.20/docs/ops/state/checkpoints/
- Kafka 3.9 producer configuration https://kafka.apache.org/39/configuration/producer-configs/

上述 connector/schema 兼容、chunk 大小、结束 watermark 和 checkpoint 恢复均须实测。在对应实施步骤用户批准前，不启动容器、不发消息、不提交作业、不触碰现有前端或 agent。


## 第六步验收后的状态

第六步仅完成单日期有限重放的本机隔离验收。状态与结果见 `docs/kafka-flink-step6-report.md`。完整标记在校验 END 后发出，当前没有逐窗即时 SSE 或跨日连续运行。原前端、Agent 和 8876 仍使用原本数据链路。第七、八、九步须分别取得同意后再开始。

## 第七步验收后的状态

第七步已完成独立 Kafka 网关与 SSE/JSON 验收。网关运行在 28877 时返回真实 step6 窗口和冻结预测，现有 8876 大屏与 Agent 未接入。第八步性能报告、第九步回归与可选集成仍须分别取得同意。
