# Issue 34 · 历史雷电观测链路

## 当前实现

`realtime/observations.py` 使用 `agent.data_provider.data_dir()` 的共享路径配置，读取 `LIGHTNING_DATA_DIR/lightning_points_202606.csv`，按 15 分钟事件时间聚合。配置优先读取进程环境变量，再读取仓库根目录 `.env`，相对路径相对于仓库根目录。`.env.example` 示例为 `02_原始数据`。

观测事件保留事件时间、格点、带符号的 `current_ka`、`stroke_type` 和 `in_grid`，与预测概率帧分开，不给观测补造预测值。`current_ka > 0` 计正闪，`current_ka < 0` 计负闪，零电流只计总数。

建连时在线程池中按 `model_training/csv_v2_sha256.json` 校验落雷文件的规范化 SHA-256，版本号为 `csv-v2-202606`。并发冷启动共享一次解析。缓存键包含文件路径、大小、修改时间、文件标识和摘要。

播放期间每帧检查两个文件的元数据和清单中的摘要，避免每帧扫描整月 CSV。文件改动、缺失或清单失效时，发出 `end`，包含 `status=source_changed`、`clear_observation=true` 和 `observation=null`，随即终止。客户端应关闭 EventSource、清空旧值，重连通过完整校验后才能恢复。若原地修改 CSV 并保留全部文件元数据，完整内容差异将在下次建连时发现。循环从同日第 95 帧返回第 0 帧。

```powershell
$env:LIGHTNING_DATA_DIR = '02_原始数据'
.\.venv\Scripts\python.exe -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765
```

查看来源能力：

```text
GET /api/observations/capabilities
```

开始某一天的历史观测 SSE：

```text
GET /api/observations/replay?day=2026-06-01&start=0&speed=1&loop=0
```

每个 `frame` 事件包含 `mode=observation_replay`、事件时间 `frame_time`、本机推送时间 `replay_ts` 和独立的 `observation` 对象。观测帧 schema 为 `observation.frame.v2`，其中 `forecast` 为 `null`。结束事件为 `end`，停止或断流时由客户端清空当前观测帧。日期格式错误或超出来源日期范围时，路由在建立 SSE 连接前返回 HTTP 422 和中文错误。

## 统计口径

- `event_count`、`all_positive_count`、`all_negative_count`、`all_zero_current_count` 和 `all_max_abs_current_ka` 统计该时间窗内全部事件，包括 `in_grid=0`。
- `in_grid_count`、`out_of_grid_count`、`positive_count`、`negative_count`、`zero_current_count` 和 `max_abs_current_ka` 明确区分入格范围。正负闪和入格峰值只统计 `in_grid=1`，与 #17 的历史查询一致。
- 大屏地图使用 `in_grid_count`、`positive_count`、`negative_count` 和 `max_abs_current_ka`。全量事件保留给来源核对，不能替代地图指标。
- `polarity_available` 表示源中存在可用的带符号电流。事件缺少电流值时仍计入事件总数，不参与正负或电流峰值统计。

## 重要边界

- 当前 CSV 是本机历史教学数据。接口不把它称作在线实况。
- `in_grid=0` 的事件保留在原始观测流中，但不强行塞入 65×71 的网格范围。
- 真实地图瓦片、生产线路身份、供应商流和授权 GIS 尚未配置。它们应作为新的适配器接入，不能从脱敏坐标或 `FDR-*` 编号推断。
- 原始 CSV、真实线路台账、密钥和派生帧不得提交到公开仓库。

## 验收

- `tests/test_observations.py` 和 `tests/test_observation_regressions.py` 验证字段保留、正负极性、全量与入格峰值、日期拒绝、版本校验和缓存失效。
- `test_every_full_month_window_reconciles_with_csv` 通过独立 CSV 计算逐窗统计，覆盖全月 2,880 个 15 分钟窗口。
- `tests/test_active_observations.py` 复验播放中变更或删除文件、同日循环、断开和并发冷加载。完整验证运行 `python -m pytest -p no:cacheprovider -q -rs tests model_training/tests`。
- 接入生产源时增加供应商连接、断线重连、事件去重、延迟、时间窗对账和坐标系审计记录。
