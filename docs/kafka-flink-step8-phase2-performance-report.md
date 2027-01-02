# Kafka/Flink 第八步第二阶段性能报告

## 结论

本阶段使用真实观测数据完成了一次隔离的 Kafka/Flink 回放、checkpoint 恢复和结果校验。最终报告的 `all_checks_passed` 和 `protection_checks_passed` 均为 `true`。本次只重启隔离的 `lightning-flink-tm`，没有操作 `cpw-*` 容器、前端、Agent、8876 或既有 topic。

现场原始报告保存在 `results/realtime_step8_phase2_flink_performance_rerun.json`，输出证据保存在 `results/realtime_step8_phase2_flink_performance_rerun_output.jsonl`。可审阅的汇总数据保存在 `results/realtime_step8_phase2_performance_summary.json`。

## 现场运行

| 项目 | 实测结果 |
| --- | --- |
| Flink Job ID | `027680248351f7fbc050c299d3dbc46f` |
| 数据版本 | `csv-v2-202606` |
| Flink | `1.20.2` |
| Kafka connector | `3.3.0-1.20` |
| 现场墙钟时长 | `86.568868 s` |
| 输入真实观测 | `12,168` 条 |
| 接收入格 | `12,076` 条 |
| 输出窗口 | `4,848` 条逻辑记录 |
| 非空窗口 | `92` 个 |
| Kafka 最终 lag | `0` |
| 最终作业状态 | `CANCELED`，由脚本在验证完成后主动取消 |

输入数据的 source SHA-256 是 `f30fc2737ed2c76e0e7600b1fc3cd17d0b34528b9a92abdbcbeab63b9f36cee6`。结果对照共比较 `443,040` 个网格单元，`count_differences=0`，`peak_differences=0`。

## 吞吐

以下吞吐是用现场墙钟时长计算的端到端值，包含回放和恢复过程，不代表单算子极限吞吐。

| 指标 | 结果 |
| --- | ---: |
| 回放输入端到端吞吐 | `140.609 records/s` |
| 入格记录端到端吞吐 | `139.545 records/s` |
| 逻辑窗口输出端到端吞吐 | `55.992 records/s` |

## checkpoint 与恢复

- checkpoint 间隔为 `2,000 ms`
- 重启前 checkpoint 6 完成耗时 `17 ms`，状态大小 `292,141 bytes`
- 重启后最终 checkpoint 18 完成耗时 `34 ms`，状态大小 `1,615,901 bytes`
- 实际从 checkpoint 8 恢复，恢复耗时 `8.984 s`
- 恢复前 Kafka offset 为 `1975`
- 最终 Kafka offset 和 log-end-offset 均为 `12175`，lag 为 `0`

本次脚本只保留了两个 checkpoint 耗时样本，因此没有把它们伪装成有统计意义的 P50/P95。后续需要趋势型性能结论时，应在独立授权的阶段采集更多 checkpoint 样本，并调用 Flink 指标 API 采集背压和资源占用。

## 数据质量与审计

Flink 审计记录为：`BEGIN_ACK=1`、`DUPLICATE_EVENT=2`、`CONFLICT_EVENT=1`、`BARRIER_ACK=1`、`LATE_EVENT=1`、`END_ACK=1`。唯一记录数为 `12,169`，接收 `12,076` 条，窗口外 `92` 条，重复 `2` 条，冲突 `1` 条，迟到 `1` 条。结果证据文件 SHA-256 为 `20cdb6dd4a4d67e286e0e1efa9fc0de99c2590a93f18517e23be2f6797fdc237`。

## 保护范围检查

- `protection_checks_passed=true`
- `cpw-*` 容器状态和重启计数未变化
- 前端代码和数据未修改
- Agent 代码和数据未修改
- 8876 进程未修改
- 没有向既有 topic 写入数据，使用的是本次运行生成的隔离 topic

## 已知边界

本阶段只完成实时链路性能证据。现场脚本未采集 Flink 指标 API 的 CPU、内存、网络、算子忙碌率和背压比例，因此汇总报告明确标记 `resource_usage_collected=false` 和 `backpressure_metrics_collected=false`。这两项需要后续单独授权的性能采集阶段，不能从当前数据推断。
