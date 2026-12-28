# 雷电风险大屏

## 打开大屏

本机已构建时，双击项目根目录的 [start-dashboard.cmd](../start-dashboard.cmd)，保持服务窗口打开。启动后自动打开雷迹首页，重复双击会复用正在运行的同版服务。服务仅监听本机，按 Ctrl+C 停止。

| 入口 | 内容 |
| --- | --- |
| [经典网格核验](http://127.0.0.1:8876/?classic=1&view=forecast) | 预测概率、线路风险、格点详情、同窗校验和起报时间轴 |
| [雷迹 · 历史回放](http://127.0.0.1:8876/#atlas) | 按 15 分钟聚合入格次数、极性、电流、明细和趋势 |
| [观测流回放](http://127.0.0.1:8876/?live=1#atlas) | 通过 SSE 按事件时间回放历史观测。停止或断线后清空观测 |
| [风险预测](http://127.0.0.1:8876/?view=forecast#atlas) | 切换概率、条件次数和条件峰值电流，查看分级、评估和敏感性分析 |
| [智能问答](http://127.0.0.1:8876/#ask) | 进入雷迹的智能研判页，模型模式以本机配置为准 |

默认入口为[雷迹完整大屏](http://127.0.0.1:8876/)，首屏优先选择 6 月 23 日 18:15。日期选择器可查看整月。上海底图仅作示意，脱敏格点与上海实测位置无对应关系。请在 2D 或 3D 视图核对原始格点。

## 构建与运行

使用项目 Python 虚拟环境和 Node.js 22.22.2+ 或 24.15+。在仓库根目录用 PowerShell 执行。已有虚拟环境和依赖时可跳过安装步骤。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm --prefix dashboard ci
npm --prefix dashboard test
npm --prefix dashboard run build
.\.venv\Scripts\python.exe -m scripts.serve_dashboard --port 8876
~~~

前端源码变更后要重新构建。开发时可在服务运行期间另开终端，执行下面的命令。开发服务器将整个 /api 转发到同一网关。

~~~powershell
$env:REPLAY_PORT = '8876'
npm --prefix dashboard run dev -- --host 127.0.0.1
~~~

## 数据来源和边界

- 启动脚本选择 local 模式。默认从 02_原始数据 读取 lightning_points_202606.csv、lines.csv 和 towers.csv，按 csv_v2_sha256.json 校验。每格 2 km，西南为原点，线路按杆塔序号连接。多基杆塔可落在同一格。当前没有授权在线供应商、真实 GIS 线路或单塔定位数据。
- 全月回算在 [results/forecast_history/june-2026](../results/forecast_history/june-2026/)。默认启动时优先选用该目录的 month.json、3 个 .f32 和 3 个 .sha256 文件。6 月 1 日 06:00 到 30 日 23:45 每 15 分钟起报一次，2,856 个时刻 × 34 个预测头，共 97,104 组。训练段回算不能作为独立测试成绩。
- 月初前 6 小时缺少输入。95,490 组预测有完整观测，余下 1,614 组跨入 7 月，校验指标不可用。原始观测和预测分开读取，缺失不计为零。
- 全月目录缺失时，启动程序沿用 results/forecast_history/2026-06-23 的 3,264 组预测。另保留 results/forecast_exports 的 68 组。两套原始导出供全月重建时核对，勿删除。LIGHTNING_FORECAST_DIR 和 LIGHTNING_DATA_DIR 可显式指定预测和观测目录。
- 本分支的超大文件采用 [Git LFS 分块](../june_artifacts/manifest.json)，克隆后从仓库根目录运行 py -3.12 scripts/june_artifacts.py 完整恢复。备份时一并保留 02_原始数据、results/forecast_history、results/forecast_exports、model_training/local_outputs 和模型冻结清单。全月重建脚本为 [scripts/export_june_forecasts.py](../scripts/export_june_forecasts.py)，需要原训练环境与权重，已有发布目录时拒绝覆盖。仅需运行大屏时无需重建。
- /api/dashboard/catalog 返回可选时次、线路及实测帧总数。/api/forecast 检查冻结版本和所选帧摘要。/api/forecast/verification 按所选预测有效窗读取同一版 CSV，核对事件、格点和分级。

- /api/dashboard/day 和 /api/observations/replay 使用同一观测源。事件按北京时间左闭右开统计。正负号区分极性，强度取绝对值，网格指标只统计入格记录。观察日与预测起报可选范围互相独立。
- 热力色阶、透明度、平滑和热点显示阈值只影响显示。模型检出阈值按预测头冻结，塔格暴露阈值为 35%。线路风险分含电压和历史故障修正。敏感性分析是单独的情景复算，主排行取自已核验风险表。
- 6 月 23 日 18:15 至 18:30 应有 203 次入格落雷，其中正闪 115 次、负闪 88 次，峰值 183.7 kA。相同起报的 1h×24 第 1 头有效窗至 19:15，应有 424 次入格落雷、218 个活跃格，TP 101、FP 360、FN 117。这些数值只用于手工复核。
