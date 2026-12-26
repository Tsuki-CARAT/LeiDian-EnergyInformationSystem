# Issue 34 · 历史雷电观测链路

## 当前实现

`realtime/observations.py` 从 `LIGHTNING_DATA_DIR/lightning_points_202606.csv` 读取事件，按 15 分钟事件时间聚合，保留事件时间、格点、`current_ka`、`stroke_type` 和 `in_grid`。它与 `agent/data_provider.py` 的预测概率帧分开，不给观测事件补造预测值。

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

每个 `frame` 事件包含 `mode=observation_replay`、事件时间 `frame_time`、本机推送时间 `replay_ts` 和独立的 `observation` 对象。观测对象中的 `forecast` 为 `null`。结束事件为 `end`，停止或断流时由客户端清空当前观测帧。

## 重要边界

- 当前 CSV 是本机历史教学数据。接口不把它称作在线实况。
- `current_ka` 和回击类型按原字段保留，CSV 没有正负极性字段，因此正闪和负闪保持空值。
- `in_grid=0` 的事件保留在原始观测流中，但不强行塞入 65×71 的网格范围。
- 真实地图瓦片、生产线路身份、供应商流和授权 GIS 尚未配置。它们应作为新的适配器接入，不能从脱敏坐标或 `FDR-*` 编号推断。
- 原始 CSV、真实线路台账、密钥和派生帧不得提交到公开仓库。

## 验收

- `tests/test_observations.py` 使用临时 CSV 验证字段保留、15 分钟窗口和 SSE 与预测帧分离。
- 在完整开发环境中运行 `pytest -q tests/test_observations.py tests/test_replay.py`。
- 接入生产源时增加供应商连接、断线重连、事件去重、延迟、时间窗对账和坐标系审计记录。
