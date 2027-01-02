# 第十步预测索引诊断报告

## 结论

预测文件和索引实际存在，路径为 `results/forecast_exports/index.json`。此前 Agent 多场景回归返回空预测范围的原因是项目 `.env` 未配置 `LIGHTNING_FORECAST_DIR`。

临时设置以下环境变量后，Agent 能够读取真实冻结预测数据。

```text
LIGHTNING_DATA_SOURCE=local
LIGHTNING_FORECAST_DIR=results/forecast_exports
```

## 诊断结果

| 检查项 | 结果 |
| --- | --- |
| `index.json` | 存在 |
| 默认环境 coverage 范围 | 0 个 |
| 临时配置后 coverage 范围 | 34 个 |
| 产品 | `1h_24`、`3h_8`、`1h_3h` |
| 阶段 | 全部为 `frozen` |
| 数据版本 | `csv-v2-202606` |
| 预测索引错误 | 0 |
| `verify_issue22.py` | 9 个场景执行完成 |
| RulePlanner 回归 | 26 个场景通过 |

## 保护范围

本步骤只读检查和临时设置进程环境变量，没有修改 `.env`，没有修改预测文件，没有修改 Agent 源码，没有修改前端或 8876。

## 当前配置状态

已在 `.env` 增加以下配置，并通过当前 8876 API 验证到 34 个冻结预测范围。

```text
LIGHTNING_FORECAST_DIR=results/forecast_exports
```

## 后续决定

已获批准修改 `scripts/serve_dashboard.py`，让新启动进程在没有外部环境变量时读取 `.env` 中的 `LIGHTNING_FORECAST_DIR`。临时端口 `8877` 启动验证返回 34 个冻结预测范围、无预测错误、`is_mock=false`。随后全量 Python 测试 `808 passed`。

```text
LIGHTNING_FORECAST_DIR=results/forecast_exports
```

该配置变更会影响命令行 Agent 的预测目录解析，执行前应重新运行全量 Python 回归和 Agent 多场景验收。

机器可读结果保存在 `results/realtime_step10_forecast_index_diagnosis.json`。
