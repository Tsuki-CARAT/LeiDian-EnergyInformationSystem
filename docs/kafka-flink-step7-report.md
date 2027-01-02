# 第七步 Kafka 网关与 SSE 验收报告

## 结论

第七步已完成本机隔离验收。新增 `realtime/kafka_gateway.py`，提供独立的 JSON 和 SSE 接口，默认测试端口为 `127.0.0.1:28877`。它只读取指定的 step6 窗口 topic 和冻结预测 topic，不修改现有大屏、Agent、8876 服务或既有 topic。

现场验收返回 `ready`，96 个窗口、完整 65×71 实况网格和冻结模型预测均通过校验。SSE 首批事件为 `status`、`frame`、`frame`，网关测试进程随后自动停止。现场摘要保存在 `results/realtime_step7_live_check.json`。

## 实现内容

- `GET /health` 返回网关服务状态和最近刷新时刻。
- `GET /snapshot` 返回数据版本、源摘要、运行 ID、96 个完成窗口的元信息和冻结预测元信息。预测网格本身单独由 `/prediction` 提供，避免 snapshot 无限制膨胀。
- `GET /frame/{window_index}` 返回一个已完成的 65×71 实况次数网格和峰值网格。缺失格点按已验证的完成标记装配为 `count=0, peak=null`。
- `GET /prediction` 返回经过来源、维度、值域、冻结 manifest、frame hash 和 sidecar hash 校验的预测帧。
- `GET /sse?once=true` 返回 status、96 个 frame 和 complete 事件。持续模式会按轮询间隔刷新 topic。

网关使用 Kafka console consumer 读取本项目容器中的单分区 topic，因此没有给主项目 Python 环境增加 Kafka 客户端依赖。读取器先核对 earliest/latest offset。发现 earliest offset 已经前移、JSON 不完整、Kafka key 与 payload 不一致或 topic 分区不符合约定时，网关会清空旧帧并返回 `unavailable`。

## 完整帧规则

窗口 topic 必须包含 96 个 `WINDOW_COMPLETE`、全部稀疏 `CELL` 和一个 `RUN_COMPLETE`。网关核验窗口边界、run_id、数据版本、源 SHA、稳定 key、非空格点数、事件数、cell 摘要和网格尺寸后，才装配 4,615 个格点。

预测 topic 允许同一 Kafka key 的修订消息，网关按该 key 取最后一条，再校验 `is_mock=false`、`csv-v2-202606`、65×71 网格、值域、冻结模型版本、冻结 ID、manifest、frame 和 sidecar 摘要。默认还会调用本地冻结模型校验函数做来源比对。预测帧的实际时间为 `2026-06-15T12:00:00+08:00`，模型版本为 `1h_3h-12d7e1b660fd3700`。

## 断流与错误处理

任何 topic 读取失败、完整标记缺失、哈希错误、预测为 mock、版本不一致或 Kafka 保留导致 earliest offset 前移，都会把状态改为 `unavailable`，并清空 `_assembled` 和可用 frame。单元测试覆盖模拟 Kafka 断流，证明旧帧不会继续冒充当前数据。

## 验收结果

| 检查项 | 结果 |
|---|---|
| 真实窗口 topic | `lightning-windows-step6-20261229175029`，offset 4,848 |
| 真实预测 topic | `risk-predictions`，offset 2，按最后修订取值 |
| 运行 ID | `step6-real-recovery-20261229175029` |
| 源 SHA-256 | `f30fc2737ed2c76e0e7600b1fc3cd17d0b34528b9a92abdbcbeab63b9f36cee6` |
| 完成窗口数 | 96 |
| 返回网格尺寸 | 65×71，4,615 格 |
| 末窗结束时间 | `2026-06-16T00:00:00+08:00` |
| 末窗事件数 | 2 |
| 预测帧 | `is_mock=false`，4,615 格，模型版本已核对 |
| HTTP/SSE 现场验收 | 通过 |
| 网关单元与回归测试 | 35 项通过 |
| 断流清空旧帧 | 通过 |

## 复现

```powershell
# 先确认 lightning-stream 基础服务仍在运行
.\.venv\Scripts\python.exe realtime/kafka_gateway.py `
  --window-topic lightning-windows-step6-20261229175029 `
  --prediction-topic risk-predictions `
  --host 127.0.0.1 --port 28877

# 另一个终端
Invoke-RestMethod http://127.0.0.1:28877/health
Invoke-RestMethod http://127.0.0.1:28877/snapshot
Invoke-RestMethod http://127.0.0.1:28877/frame/95
```

若要在没有 Kafka 的情况下测试契约，`tests/test_kafka_gateway.py` 使用已经保存的 step6 JSONL 和冻结本地模型，不声明为实时链路验收。

## 保护范围和限制

现有大屏没有接入这个网关，8876 仍保持 `data_source=local`。第七步只提供独立接口和 SSE 验收客户端。当前实现限定单 broker、单分区和本项目 Kafka console tools，未验证多分区 idle partition、鉴权、TLS、跨机高可用或生产级吞吐。SSE 会逐帧传送完整 65×71 网格，生产部署还需要压缩、鉴权和客户端背压策略。第八步性能报告尚未开始。
