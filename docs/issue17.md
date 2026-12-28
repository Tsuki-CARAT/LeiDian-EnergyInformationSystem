# 本地历史落雷查询与 AQ3 核验

## 运行

在项目根目录使用项目虚拟环境。按[开发环境说明](开发环境.md)安装依赖。查询使用 Polars，独立复算使用 DuckDB，无需训练模型、配置密钥或联网。数据目录指向本地清洁版 v2，仅读取，不把教学数据或查询结果提交到仓库。

```powershell
$py = ".\.venv\Scripts\python.exe"
$env:LIGHTNING_DATA_DIR = "..\02_原始数据"
$env:LIGHTNING_DATA_SOURCE = "local"
& $py -m scripts.lightning_agent
& $py -m scripts.verify_issue17
& $py -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765
```

也可用 VS Code 的“课设｜Issue 17 本地历史落雷查询”启动服务。在 [联调页](http://127.0.0.1:8765/) 点击“AQ3 · 全域与走廊”，展开轨迹核对调用和来源。先问“2026-06-15 11:45 至 12:45 全域落雷”，再问“那 FDR-05 呢？”，两次应使用相同起止时间。命令行多轮模式可用 `& $py -m scripts.lightning_agent --interactive`。

- `LIGHTNING_DATA_SOURCE` 由服务进程设置，缺省为 `mock`。切换模式需重启服务并新建对话。仅设置数据路径不会启用本地模式。客户端不能选择文件路径。
- `LIGHTNING_DATA_DIR` 先读环境变量，未设置时读项目根目录的本机 `.env`。相对路径以项目根目录为准。三张表须与 #6 的团队清单 `model_training/csv_v2_sha256.json` 一致，兼容 CRLF。此清单用于版本核对，并非课程官方签名。缺文件、版本不符、字段或台账异常均返回中文错误。不要通过改清单绕过错误。
- `local` 仅提供脱敏历史观测、能力查询及资料齐全时的措施检索。尚无真实预测、风险表及完整报告，模拟 SSE 在该模式下停用。预测接入、历史 SSE 和正式报告分别见 #20、#21、#22。保留离线 RulePlanner，未调用外部模型。

## 接口与统计口径

### 聊天查询与补参

- 聊天中的 `2026-06-15 11:45-12:45` 表示北京时间的同日区间。单个带负偏移的时刻请用 `T` 分隔日期和时间，例如 `2026-06-14T22:45:00-05:00`。也可提供两个带时区的完整起止时刻。直接调用工具时用独立的 `start_time` 和 `end_time`，仍按 ISO 8601 解析。
- 问线路、馈线或走廊落雷时，请写完整编号。编号缺失或格式不符时，接口返回 `outcome=clarify` 和空轨迹。补充编号后继续使用已提供的时段。
- 每次追问都原样传回上一轮的 `context`。落雷追问的 `pending_scope` 取值为 `area`、`line` 或 `both`。例如先问“全域实况落雷，并统计 FDR-05 走廊落雷”，再补充时间，接口会在同一时段先查全域、再查走廊。完成后响应不再携带待办范围，单独切换线路只查新线路。

`GET /api/capabilities` 返回实际覆盖时段、线路、数据版本、可用工具和限制。查看 `is_mock` 与 `available_tools`，工具注册清单还包含当前未启用的工具。查询成功时检查 `data`、`sources` 和 `caveats`，工具错误时检查 `ok=false` 和 `error`。聊天接口通过 `outcome` 区分成功、追问、拒答和错误。

```powershell
$api = "http://127.0.0.1:8765/api"
Invoke-RestMethod "$api/capabilities"
$payload = @{start_time="2026-06-15 11:45"; end_time="2026-06-15 12:45"; line_id="FDR-05"} | ConvertTo-Json
Invoke-RestMethod "$api/tools/query_lightning" -Method Post -ContentType "application/json" -Body $payload
```

- 数据源为 `lightning_points_202606.csv`，走廊查询还使用 `lines.csv` 和 `towers.csv`。使用教学包约定的 2026 年 6 月北京时间，带偏移的时间先换算。仅计 `in_grid=1`。落雷按精确事件时间落入左闭右开区间，须明确起止时间或可计算的时长，可跨多天，起止不能越界。帧起点向下对齐至 15 分钟，首尾帧只计指定区间内事件。
- 线路走廊使用杆塔格点集合，同格多塔只筛选一次，同一时刻的多条回击仍分别计数。热点按次数降序、格点编号升序排列。正负闪按电流正负统计，零电流只计总数。全窗 `max_current_ka` 和逐帧 `max_abs_ka` 取绝对值峰值，单位 kA。无落雷时保留零帧，峰值为 null。2 km 格点不能用于单塔定位。
- 回放与报告可共用 `execute_tool("query_lightning", args)`。传入当前帧时按该历史帧查询，追问只换线路时原样回传 `context`。报告按用户确认的分钟数回看，以起报帧为右端点。历史观测不等于在线监测。

## 独立复算与回归

`scripts.verify_issue17` 用 DuckDB 直接从 CSV 计算 AQ3，核对两次查询的总次数、活跃格、正负闪、绝对峰值、热点、逐帧统计和来源，并比较直接工具、FastAPI 工具端点、聊天与追问。结果只在本地终端显示。请勿上传原始数据、含观测的日志或截屏。

```powershell
$env:LIGHTNING_DATA_SOURCE = "mock"
& $py -m pytest -q tests/test_local_observations.py
& $py -m pytest -q tests
```

本单测试使用临时生成的合成表与测试清单。全仓运行 `tests model_training/tests` 还需要模型模块列出的训练依赖（含 PyTorch）。
