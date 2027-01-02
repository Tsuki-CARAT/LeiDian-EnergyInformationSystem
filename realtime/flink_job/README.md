# 第六步 Kafka/Flink 去重、迟到与恢复

本目录扩展第 5 步 SQL 基准作业，采用 Flink DataStream keyed state、事件时间定时器和 Kafka connector。它仅用于单分区、单日期的课程历史重放验收。现有大屏、Agent、8876 服务和其他课设资源保持原状。

## 文件

- `src/main/java/local/lightning/LightningWindowJob.java` 保存状态处理、事件时间窗口和侧输出。
- `step6_scenarios.py` 读取 6 月 15 日真实 CSV，隔离注入重复、冲突、乱序和迟到，重启本项目 TaskManager，再与独立 Parquet 对账。
- `step6_boundaries.py` 使用明确标记的合成边界样例验证午夜、15 分钟分界、日末、空峰值和跨窗乱序。这些样例不属于观测数据。
- `../kafka-flink/schemas/lightning-window-step6.schema.json` 说明新增输出契约。它与第 5 步的稀疏行 schema 分开保存。
- `../../tests/test_flink_step6.py` 验证完整标记、摘要、补零保护和真实数据准备。

## 事件时间与窗口

保留 CSV 原始事件时间，按 Asia/Shanghai 当地午夜锚定 15 分钟左闭右开窗口。默认水位线为已见最大事件时间减 15 分钟再减 1 毫秒，对应任务书 6.3 的 15 分钟水位线要求。窗口结束前且未关窗的乱序事件可接收，窗口关闭后的新事件写入迟到侧输出并排除聚合。已关窗摘要也进入检查点，恢复后先检查该状态，避免重新建立水位线期间接收已关窗事件。域外记录单独计数。

首次调试曾采用 10 秒水位线，记录单独保留。正式验收以 `realtime_step6_report.json` 中的 `watermark_delay_ms=900000` 为准。

每次输入均为一个独立日期的 BEGIN、EVENT、可选 BARRIER、END 序列。BEGIN 指定起止、版本、源 SHA 和 run_id。END 必须与已消费的唯一事件、接收、域外、重复、冲突和迟到计数一致，随后推进终止 watermark。END 不是落雷事件。无限源不会因 END 自动退出，验收程序等待最终检查点后只取消自己的 job。

## 幂等与隔离

每个 run 固定一个数据版本及源摘要，使用稳定 event_id 和业务字段指纹去重。仅排除 `replay_ts`、`run_id`、`fault_injection` 三个非业务字段。相同 ID 与相同业务内容计为重复并丢弃，相同 ID 与不同内容进入冲突侧输出。源 CSV 不修改，预测文件不修改、不重新训练。

新建测试 topic 使用 `message.timestamp.type=LogAppendTime`。Kafka 传输时间戳采用 broker 追加时刻，消息中的原始 `event_time` 保持不变，Flink 仍以该字段执行事件时间窗口。调试中发现 connector 默认将历史事件时刻写入 Kafka record timestamp，触发 1 天保留策略提前删除，已修正新 topic 的配置并单独保存失败记录。验收读取器发现 earliest offset 不为零时会明确失败，不能将已过期消息当成完整数据。

Java 作业强制输入、输出、审计 topic 分别使用 `lightning-events-step6-`、`lightning-windows-step6-`、`lightning-audit-step6-` 前缀。验收脚本先检查 Docker Compose 归属，只重启 `lightning-flink-tm`。对既有三个验收 topic 只读检查 offsets，对 cpw 容器只读检查标识、启动时刻和重启次数。

## 完整窗口与补零

CELL 仅输出非空窗口格点，`window_complete=false`。完整 END 验证后输出全天 96 条 WINDOW_COMPLETE，随后输出 RUN_COMPLETE。完成标记包含非空格点数、事件数、网格尺寸、空格点数和有序格点摘要。

装配器先按 key 去重，再检查 run、源摘要、版本、时间边界、格点数量和摘要。缺少标记、缺行或哈希不符时拒绝装配。通过检查后才能将缺失格点装配为 `count=0, peak=null`。有事件但电流全缺失的格点保留正 count 与 null peak。

摘要按 cell_id 升序拼接 `cell_id,count,peak` 文本行，换行符为 LF，空峰值使用字符串 null。峰值采用 Java Double.toString。Python 对账使用本课程真实电流值验证该表示一致性。扩展到任意精度或指数表示数据前需要统一数值规范化契约。

本步骤在有限重放结束后确认完整帧。逐窗即时发布、连续跨日运行与新 SSE 服务属于后续工作，当前大屏没有接管这条链路。

## 检查点与交付语义

Flink 每 2 秒执行检查点，内部状态采用 EXACTLY_ONCE 模式，Kafka sink 为 AT_LEAST_ONCE。下游必须按稳定 key 去重或覆盖，整条链路采用至少一次交付语义。不能声明端到端 exactly-once。

检查点保存在本项目 `/checkpoints` 持久卷，取消作业后保留最新外部化检查点。自动检查点可能在记录与重启之间继续推进，恢复编号可以大于已记录编号。验收记录实际恢复编号、外部路径、Kafka 消费位点、恢复耗时和最终保留文件，而不要求两个观察时刻的编号相同。

去重状态不设置 TTL，适用范围限定为单日期有限教学重放。持续生产运行还需要状态清理、多分区水位线、空闲分区、跨日生命周期和高可用测试。

## 本地复现

先确认第 3 步的 `lightning-stream` 服务和 connector 已就绪。在项目根目录执行以下命令。执行真实验收会重启本项目 TaskManager，应在第六步授权范围内运行。

```powershell
& 'D:\Maven\apache-maven-3.9.10\bin\mvn.cmd' -B -q -f realtime/flink_job/pom.xml -DskipTests package
.\.venv\Scripts\python.exe -m pytest tests/test_flink_step6.py tests/test_kafka_producer.py -q
.\.venv\Scripts\python.exe realtime/flink_job/step6_scenarios.py
.\.venv\Scripts\python.exe realtime/flink_job/step6_boundaries.py
```

默认输出为 `results/realtime_step6_report.json`、对应 `_output.jsonl`、`results/realtime_step6_boundaries.json` 及 `.jsonl`。本机详细验收说明另存为 `docs/kafka-flink-step6-report.md`。生成结果不表示已提交 Git，也没有推送 GitHub。

## 已保存证据的离线复核

`verify_step6_evidence.py` 不访问 Docker、Kafka 或网络，重新核对源代码、JAR、CSV 和 JSONL 摘要，按 Parquet 逐格复算，验证完整性和 JSON Schema，并检查恢复后的旧事件先于新数据被隔离。运行 `python realtime/flink_job/verify_step6_evidence.py` 即可。
