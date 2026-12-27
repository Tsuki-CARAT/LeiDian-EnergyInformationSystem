# Issue #11 本地验收记录

本记录用于本机 Issue #20 / #21 联调。预测帧、风险表、原始事件、权重和衍生数据留在本地，不应复制到公共仓库、公开网盘或聊天附件。

## 本地导出目录

- `results/forecast_exports/`：68 个冻结预测，三条产品线各取 2026-06-21 21:30 和 21:45 两个连续起报。目录含 `index.json`、68 份 frame、68 份 sidecar（含全线路风险与条件次数 / 强度）、68 份同窗 verification，以及逐头验证摘要。
- `results/forecast_history/2026-06-23/`：3,264 个冻结预测，三条产品线各 96 个连续起报。目录含 `index.json`、3,264 份 frame、3,264 份 sidecar、3,264 份同窗 verification，以及完整逐头验证摘要。目录约 1.10 GB。

## 复核记录

- `model_training/scripts/verify_issue11.py` 检查样例目录通过，68 份预测与事件级实况逐帧一致。
- `model_training/scripts/verify_issue11.py` 指向 `forecast_history/2026-06-23` 后全量检查通过，3,264 份预测的模型冻结版本、摘要、风险表、分级、逐点事件与指标均通过。
- PR #30 的 `verify_issue20.py --require-frozen` 检查通过。三线各两帧，格点统计、边角与最大值、全线路排行及智能体读取结果对齐。
- PR #16 保存的前端适配器 / 热力平滑函数与 PR #30 API 快照联调通过，68 份样例均通过。此检查验证前端数据适配及显示参数隔离，不等同浏览器人工验收。
- `scripts.verify_history` 检查 6 月 23 日 96 窗的实际落雷、预测时间和结束帧通过。三条产品线首头均覆盖帧 0–95。
- `model_training/scripts/line_hits.py` 已重算真实验证段红橙线路命中诊断。三条产品线共 113,560 个起报 / 预测头 / 线路候选中红橙告警均为 0，因此命中率为 `null`，显示“无告警，无法计算”，不能解释为 0% 或线路安全。
- `model_training/tests/test_line_hits.py` 增加合成验收用例，覆盖红 / 橙命中、未命中、无告警、重复杆塔格去重和窗口右端排除。与既有 Issue #11 测试合计 14 项通过。
- 三条冻结训练配方的重复训练权重哈希、选中轮次和验证曲线均与冻结记录完全一致。训练复验记录在本机 `model_training/local_outputs/issue10_final_v1/repeat_audit.json`。

## 可复现命令

从仓库根目录执行。以下环境变量只对当前 PowerShell 会话有效。

```powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH='model_training/local_outputs/issue12_repro_deps;model_training/local_outputs/issue8_cuda;model_training/local_outputs/issue6_deps;model_training/scripts'
$env:LIGHTNING_DATA_SOURCE='local'
$env:LIGHTNING_AGENT_PLANNER='rule'
$env:LIGHTNING_DATA_DIR=(Resolve-Path '02_原始数据').Path
$env:LIGHTNING_FORECAST_DIR=(Resolve-Path 'results/forecast_exports').Path
.\.venv\Scripts\python.exe model_training/scripts/verify_issue11.py
.\.venv\Scripts\python.exe model_training/scripts/verify_issue11.py --clients model_training/local_outputs/issue11_clients
.\.venv\Scripts\python.exe model_training/local_outputs/issue11_clients/pr30/scripts/verify_issue20.py --require-frozen
.\.venv\Scripts\python.exe -m scripts.verify_history
.\.venv\Scripts\python.exe model_training/scripts/line_hits.py
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q tests model_training/tests
```

## 尚未完成的验收边界

PR #16 适配器快照通过自动联调，但当前工作区没有正式 `dashboard/` 页面，GitHub 的大屏分支仍是独立且未合并的页面工作。没有完成正式页面在浏览器中按产品 / 起报 / 预测头切换、断帧清空及 1920×1080 截图的人工验收。因此本地数据包已可供负责 Agent 的同学联调，Issue #11 的正式大屏浏览器验收仍需页面接入后补做。Kafka / Flink 不属于此替代链路，当前已验证范围是本地历史事件 → SSE → 数据消费者。
