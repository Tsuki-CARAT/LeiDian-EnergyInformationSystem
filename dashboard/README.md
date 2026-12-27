# 雷电风险大屏

## 打开大屏

本机已构建时，双击项目根目录的 [start-dashboard.cmd](../start-dashboard.cmd)，保持服务窗口打开。已在运行时直接访问页面。服务仅监听本机，按 Ctrl+C 停止。

| 入口 | 内容 |
| --- | --- |
| [经典网格核验](http://127.0.0.1:8876/#classic) | 预测概率、线路风险、格点详情、同窗校验和起报时间轴 |
| [雷迹首页 · 历史回放](http://127.0.0.1:8876/) | 按 15 分钟聚合入格次数、极性、电流、明细和趋势 |
| [观测流回放](http://127.0.0.1:8876/?live=1#atlas) | 通过 SSE 按事件时间回放历史观测。停止或断线后清空观测 |
| [风险预测](http://127.0.0.1:8876/?view=forecast#atlas) | 切换概率、条件次数和条件峰值电流，查看分级、评估和敏感性分析 |
| [智能问答](http://127.0.0.1:8876/#ask) | 默认离线规则规划。继承所选起报时间、线路和预测头 |

默认打开雷迹地图工作台，原有 #atlas 链接仍可使用。点击左上角的「雷迹」进入经典网格核验页。上海底图仅作教学示意，脱敏观测不代表上海实测位置。可关闭叠加或切换到 2D 和 3D 核对原始网格。首屏优先打开 2026 年 6 月 23 日 18:15 的高活动时段。若所用导出不含这一时次，首屏显示索引中的首个可选起报。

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
- 默认预测目录为 results/forecast_history/2026-06-23。三个产品分别有 24、8、2 个预测头，每头有 96 个起报，共 3,264 份冻结预测。另一套 results/forecast_exports 包含 6 月 21 日 21:30、21:45 的 68 份冻结预测。每次启动选择一个发布目录，问答与地图使用同一版本。
- 切换目录时，在启动前设置环境变量 LIGHTNING_DATA_DIR 或 LIGHTNING_FORECAST_DIR。预测目录必须直接包含 index.json 及匹配的 frame、sidecar、verification 文件。生成方法见 [预测导出说明](../docs/issue20.md)。本地 main 已合入原导出分支的两套预测。请勿在原目录内覆盖已有受版本控制的导出。
- /api/dashboard/catalog 只提供导航、脱敏线路格点和模型终评摘要。/api/forecast 逐帧核验冻结清单、版本、数据摘要和线路风险表。/api/forecast/verification 按同一风险表摘要核对目标窗实况。缺预测时提示不可用，缺同窗校验时保留预测并隐藏实况和指标。首次使用智能体预测工具还会全量检查发布目录，本机冷启动约 77 秒。
- /api/dashboard/day 和 /api/observations/replay 使用同一观测源。事件按北京时间左闭右开统计。正负号区分极性，强度取绝对值，网格指标只统计入格记录。观察日与预测起报可选范围互相独立。
- 热力色阶、透明度、平滑和热点显示阈值只影响显示。模型检出阈值按预测头冻结，塔格暴露阈值为 35%。线路风险分含电压和历史故障修正。敏感性分析是单独的情景复算，主排行取自已核验风险表。
- 6 月 23 日 18:15 至 18:30 应有 203 次入格落雷，其中正闪 115 次、负闪 88 次，峰值 183.7 kA。相同起报的 1h×24 第 1 头有效窗至 19:15，应有 424 次入格落雷、218 个活跃格，TP 101、FP 360、FN 117。这些数值只用于手工复核。
