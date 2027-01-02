# Kafka/Flink 第八步第三阶段性能指标报告

## 结论

本阶段在已验证的隔离回放场景旁路采集 Flink REST 指标。真实数据校验、checkpoint 恢复、Kafka lag 和保护检查全部通过。现场 Job ID 为 `37d11bda1da53351bac467c14d6c6d44`，采样 `29` 次。

- `all_checks_passed=true`
- `protection_checks_passed=true`
- 最终作业状态为 `CANCELED`，由验收脚本完成校验后主动取消
- `cpw-*` 容器、前端、Agent 和 8876 未被修改

原始采集文件位于 [`realtime_step8_phase3_metrics_monitor.json`](../results/realtime_step8_phase3_metrics_monitor.json)，基线回放文件位于 [`realtime_step8_phase3_metrics_monitor_base.json`](../results/realtime_step8_phase3_metrics_monitor_base.json)。汇总 JSON 位于 [`realtime_step8_phase3_performance_summary.json`](../results/realtime_step8_phase3_performance_summary.json)。

## 真实性校验

| 指标 | 结果 |
| --- | ---: |
| 真实输入 | 12,168 条 |
| 接收入格 | 12,076 条 |
| 窗口外 | 92 条 |
| 输出逻辑记录 | 4,848 条 |
| 非空窗口 | 92 个 |
| 网格单元比较 | 443,040 个 |
| count 差异 | 0 |
| peak 差异 | 0 |
| Kafka lag 最大值 | 8653 |

source SHA-256 为 `f30fc2737ed2c76e0e7600b1fc3cd17d0b34528b9a92abdbcbeab63b9f36cee6`，输出证据 SHA-256 为 `1c0b1ed4bc17bfc6b8ab9fcb973a124d1c18eeb125e604aa7bada808a15cca58`。

## 端到端吞吐

现场墙钟时长为 `84.362 s`。该时长包含真实回放、TaskManager 恢复和校验过程。

| 指标 | 结果 |
| --- | ---: |
| 回放输入 | 144.236 records/s |
| 接收入格 | 143.146 records/s |
| 逻辑窗口输出 | 57.467 records/s |

## 资源和算子指标

| 指标 | 采样结果 |
| --- | ---: |
| TaskManager CPU Load 平均值 | 0.004794 |
| TaskManager CPU Load 最大值 | 0.022720 |
| Heap Used 平均值 | 46.69 MiB |
| Heap Used 最大值 | 56.99 MiB |
| Heap Max | 239.75 MiB |
| NonHeap Used 最大值 | 88.25 MiB |
| 累计 backpressured 最大值 | 558 ms |
| 累计 busy 最大值 | 1172 ms |
| 累计 idle 最大值 | 22792 ms |
| 采样中 backpressure 比例最大值 | 5.282% |

Kafka lag 在回放阶段最高达到 `8,653`，随后回落到 `0`。最终采样的 current offset 和 log-end-offset 都是 `12,175`，说明回放结束后已追平。

## checkpoint 和恢复

- checkpoint 间隔为 `2000 ms`
- 共采集 `11` 个 checkpoint 耗时样本
- checkpoint 耗时 P50 为 `37 ms`
- checkpoint 耗时 P95 为 `109 ms`
- 最大 checkpoint 耗时为 `109 ms`
- 从 checkpoint `8` 恢复耗时 `9.110 s`

## 审计与保护

审计计数为 `BEGIN_ACK=1`、`DUPLICATE_EVENT=2`、`CONFLICT_EVENT=1`、`BARRIER_ACK=1`、`LATE_EVENT=1`、`END_ACK=1`。本次现场仅使用隔离 topic，没有向既有 topic 写入数据。

## 指标边界

本次成功采集了 TaskManager CPU、堆内存、非堆内存、累计 operator busy、idle、backpressured、读写记录和 Kafka lag。Flink REST 在该作业的保留窗口内没有提供可用的 per-second vertex 指标列表，因此报告使用累计 operator 指标计算采样期间的背压占比，未把累计值解释成瞬时吞吐。
