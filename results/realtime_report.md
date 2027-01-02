# M5 雷电历史回放与 Kafka/Flink 实时链路验收

**六月 30 天的历史观测已通过 Kafka/Flink 处理并接入 8877。** 本机实测 2,880 个 15 分钟窗口，覆盖 13,291,200 个时空格。6 月 15 日独立故障测试在恢复后与 DuckDB 离线结果逐格一致。8876 保留本地 SSE。两种方式都播放课程历史数据，屏幕时刻使用北京时间。

## 演示入口与数据流

| 入口 | 观测来源 | 演示方法 |
| --- | --- | --- |
| [8877 Kafka/Flink 版](http://127.0.0.1:8877/?source=kafka_flink&live=1&day=2026-06-15&start=48#atlas) | Kafka 读回、校验后的分日事件和 Flink 窗口 | 双击 [start-kafka.cmd](../start-kafka.cmd)，选择观测日期、倍速和循环 |
| [8876 本地版](http://127.0.0.1:8876/?live=1&day=2026-06-15&start=48#atlas) | 原始 CSV，经本地网关推送 | 双击 [start-local.cmd](../start-local.cmd)，用相同日期和帧序号对比 |
| [28877 诊断页](http://127.0.0.1:28877/dashboard) | 6 月 15 日窗口与一帧冻结预测 | 查看窗口完整性、来源和预测校验状态 |

```mermaid
flowchart LR
 A[六月落雷 CSV] --> B[隔离 Kafka 事件主题] --> C[Flink 事件时间窗口]
 C --> D[Kafka 窗口主题]
 B --> E[分日读回与逐格核对]
 D --> E
 E --> F[28877 网关] --> G[8877 Atlas 回放]
 A --> H[8876 本地 SSE]
 I[三条冻结预测产品] --> G
 I --> H
 G --> J[当前帧与智能研判]
 H --> J
```

启动器检查容器归属、主题位点、源文件与缓存摘要。有效批次直接复用，缺失、过期或损坏时生成新隔离批次，经全月对账才切换索引。Flink 完成检查点后结束该批作业。播放时网关按日读取已核验缓存，Kafka 离线后已有缓存仍可能播放。启动校验与播放时的断流检测各自独立。[启动与恢复](../docs/kafka-atlas-start.md) · [月度作业](../realtime/kafka_month.py) · [网关](../realtime/kafka_gateway.py) · [Atlas 适配](../realtime/atlas_kafka.py)

## 时间、消息与窗口

- [可调速生产器](../realtime/kafka_replay_producer.py)按事件时间共用调度序列，同刻先发预测。独立[联合回放记录](realtime_step8_phase1_live_verification.json)覆盖 6 月 21 日 21:30 和 21:45 两个起报点，含 68 组冻结预测和 191 条观测。该样本与下文 6 月 15 日故障批次分别验收。
- 全月批处理一次性发布 378,741 条观测及每天一对 BEGIN、END。事件时间保留原值，SSE 的 replay_ts 另记实际发送时刻。按日 96 帧，从 0 开始编号。界面以帧序号和历史时间显示进度，推送间隔目标为 0.8 秒除以 speed。有限回放结束清空观测，循环从当天零点重播。
- [Flink SQL](../realtime/flink_sql/15m_window.sql)验证事件时间 TUMBLE。[DataStream 作业](../realtime/flink_job/src/main/java/local/lightning/LightningWindowJob.java)实现幂等、迟到审计、故障恢复和逐日结束。按北京时间左闭右开分窗，水位线采用已见最大事件时间减 15 分钟再减 1 毫秒。日末 END 推进至次日零点，窗口按格点计算次数和最大绝对电流。
- 采用至少一次交付、稳定 event_id、窗口键去重和覆盖。必须收到完整标记并核验摘要后才把缺失格点填为次数 0、峰值 null。网关错误或观测校验失败会停止推送并清除旧帧。检查点保护 Flink 状态，端到端仍按至少一次描述。

## 逐窗对账

| 验收范围 | 样本及基准 | 核对结果 |
| --- | --- | --- |
| [6 月 15 日 SQL](realtime_flink_step5.json) | 12,168 条原始事件，12,076 入格，92 域外，566 个非空分钟批次 | 92 个非空窗口，4,751 个非空窗口格点，DuckDB 与 Parquet 对账次数、峰值均无差异 |
| [6 月 15 日完整帧](realtime_step6_final_checks.json) | 96 个完整标记，含 4 个空窗，另有 1 个批次完成标记 | 443,040 格逐格比较，两项差异均为 0 |
| [全月复核](atlas_june/june-acceptance.md) | 372,914 入格，5,827 域外，独立对照本地 CSV 观测及逐格计数、峰值 | 106,210 个非空窗口格点，加 2,880 个窗口标记及 30 个日完成标记，合计 109,120 条窗口主题记录 |
| [8877 逐日接口](atlas_june/atlas-june-95c1e43917f842bb8d7fa2732bf11be7/http-check.json) | 30 日各 96 帧，检查起止时间、序号、来源、日合计和正常结束 | 6 月 30 日末帧续播通过，7 月 1 日越界请求清空旧帧 |

全月基准为 csv-v2-202606。[发布批次](atlas_june/atlas-june-95c1e43917f842bb8d7fa2732bf11be7/published.json)为 `atlas-june-95c1e43917f842bb8d7fa2732bf11be7`，作业 `beb4a7fb15a698a47fe32f984c3e1708`，完成检查点 7。本轮重新核实原始 CSV 的 SHA-256、60 个缓存文件的摘要、30 天的 HTTP 记录和统计合计。源摘要为 `f30fc2737ed2c76e0e7600b1fc3cd17d0b34528b9a92abdbcbeab63b9f36cee6`。

## 故障、吞吐、积压与背压

性能样本来自 6 月 15 日单日数据的隔离实验。Flink 1.20.2，Kafka Connector 3.3.0-1.20，单分区、并行度 1，检查点间隔 2 秒。下表的吞吐用整轮墙钟时间计算，包含回放、重启及校验。三次均从检查点 8 恢复。恢复计时从发起 TaskManager 重启到 REST 确认恢复运行。

| 实验 | 总耗时 | 原始输入 / 入格 / 逻辑输出（条/秒） | 恢复耗时 | 最终 lag |
| --- | ---: | --- | ---: | ---: |
| [首次故障验收](../docs/kafka-flink-step6-report.md) | — | — | 9.141 秒 | 0 |
| [性能复跑](realtime_step8_phase2_performance_summary.json) | 86.569 秒 | 140.609 / 139.545 / 55.992 | 8.984 秒 | 0 |
| [REST 监测批次](realtime_step8_phase3_performance_summary.json) | 84.362 秒 | 144.236 / 143.146 / 57.467 | 9.110 秒 | 0 |

[故障注入记录](realtime_step6_report.json)包含一对乱序真实事件、两条重复、一条同 ID 冲突和一条已关窗迟到测试事件。乱序事件正常接收，重复未增计，冲突、迟到各自进入审计输出。恢复后先发重复和迟到记录再发新事件。测试注入不计入 12,168 条原始观测。[合成边界测试](realtime_step6_boundaries.json)独立保存。

[REST 监测](realtime_step8_phase3_metrics_monitor.json)采样 29 次。Kafka lag 峰值 8,653 条，结束时消费位点和末位点均为 12,175。累计背压时间采样最大值 558 ms，背压比例峰值 5.282%。TaskManager 堆内存平均 46.69 MiB，峰值 56.99 MiB。11 个检查点样本中 P50 为 37 ms、P95 为 109 ms。验收结束后脚本主动取消作业，终态 CANCELED。

## 用户等待时间与联动

本轮通过本机 HTTP 客户端按同一条件各发三次请求，读取首个完整观测事件后关闭连接。日期为 6 月 15 日，start=48、speed=100、loop=0。下表为本地请求至首个有效帧的毫秒数，包含网关读取和校验。[原始计时](realtime_http_timing.json)

| 端口 | 成功次数 | 各次耗时（ms） | 中位数（ms） |
| --- | ---: | --- | ---: |
| 8876 | 3/3 | 5419.0, 122.8, 138.8 | 138.8 |
| 8877 | 3/3 | 5786.1, 672.1, 686.5 | 686.5 |

这组小样本不含浏览器绘制和批次生成时间。现有记录无法计算单条 Kafka 消息从写入到浏览器绘制的 P95。水位线延迟是事件时间策略，检查点耗时、恢复耗时和首帧耗时分别衡量不同阶段。

[8876](agent_acceptance_june/8876.json) 与 [8877](agent_acceptance_june/8877.json) 的第 49 帧对应北京时间 12:00 至 12:15。两端均为入格 584 次、域外 11 次、正闪 343 次、负闪 241 次、绝对峰值 57.2 kA。智能研判接收 current_frame 并从本地工具核验，跟随、锁帧及续播见[三档尺寸实测](dashboard_resolution_acceptance.md)和[问答验收](agent_acceptance_june/report.md)。

![8877 实时监测回放](atlas_resolution/20261230024018/8877-1366x768-live.png)

## 预测来源与验收边界

[网关单帧实测](realtime_step7_live_check.json)核对 6 月 15 日 12:00 的冻结概率。全月 Kafka 预测主题只保留一帧链路校验样本。Atlas 按起报时间从本地冻结目录加载对应预测，实况通过 SSE 推进。六月三条产品共有 34 个预测头、2,856 个起报点，合计 97,104 组，已通过[完整模型复算](torch_acceptance/report.md)。首个起报点为 6 月 1 日 06:00，之前 24 个观测窗用于历史输入。预测有效期内的校验要覆盖完整目标时段。

[早期本地 SSE 报告](realtime_report_local_sse_legacy.md)和[阶段 9 回归](../docs/kafka-flink-step9-regression-report.md)保留当时的预测目录范围。[阶段 10 诊断](../docs/kafka-flink-step10-forecast-index-report.md)定位了样例索引配置问题。当前两端使用全月预测目录。8876 单独运行时只验证本地回放。8877 证明了分批处理后网关、大屏与问答的衔接。验收范围不含生产多分区高可用、现场在线接入或持续逐窗发布全部预测。
