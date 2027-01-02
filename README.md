# 雷电-能源信息系统设计综合实践

## 完整项目分支

本分支 `codex/full-project-complete-20261230` 包含项目源码、任务书、八份课程 CSV、可运行的大屏与实时回放服务、测试和验收资料。冻结预测与训练特征使用 Git LFS 和经过 SHA-256 核验的无损分块归档。请先安装 Git LFS。完整恢复建议预留 20 GB 空间。GitHub 的 ZIP 下载可能只含 LFS 指针。Python 虚拟环境、密钥和本机临时训练目录不纳入仓库，请按下方清单安装依赖。

~~~powershell
git lfs install
git clone --single-branch --branch codex/full-project-complete-20261230 https://github.com/Tsuki-CARAT/LeiDian-EnergyInformationSystem.git
cd LeiDian-EnergyInformationSystem
git lfs pull
py -3.12 scripts/june_artifacts.py
~~~

`.env` 不在仓库中。需要使用 DeepSeek 时，按 [.env.example](.env.example) 在仓库根目录创建 `.env` 并填写自己的密钥。

恢复脚本只用 Python 标准库，按 SHA-256 核对每个块和最终文件，遇到不同版本的本地文件会停止。已有完整文件时可以重复执行。运行 `py -3.12 scripts/june_artifacts.py --verify` 可在不写文件的情况下检查全部分块。原始大小、分块顺序和校验值见 [分块清单](june_artifacts/manifest.json)。

### 本机运行

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m scripts.serve_dashboard --port 8876
~~~

打开 [风险预测](http://127.0.0.1:8876/?view=forecast#atlas)。仅查看大屏时，服务首次启动会自动恢复缺失的预测文件。训练特征需运行上面的完整恢复命令。分支已包含前端构建，修改前端源码后按 [大屏说明](dashboard/README.md) 重新构建。

预测以 15 分钟起报，覆盖 6 月 1 日 06:00 至 6 月 30 日 23:45，共 2,856 个起报、34 个预测头。97,104 组预测中 95,490 组具有完整实况。训练段回算仅供对照。时间、位置均按课程脱敏口径使用。原导出的 6 月 21 日和 23 日预测仍在原目录，供复验使用。历史脚本 `scripts/verify_history.py` 对应旧网关，当前全月接口的检查见 `tests/test_june_hindcasts.py`。

## 真实数据大屏

在已配置好 Python 环境、原始 CSV 和冻结导出的 Windows 项目里，双击 [启动大屏](start-dashboard.cmd)。看到服务启动成功后访问 [雷迹地图](http://127.0.0.1:8876/#atlas) 或 [冻结预测](http://127.0.0.1:8876/?view=forecast#atlas)。[启动步骤、模型目录和验收口径](dashboard/README.md) 中列出了完整配置。下方 M5 / M6 独立联调页仅用于对应模块测试。

## 全月大屏与 DeepSeek 多轮问答

在本机被 Git 忽略的 `.env` 中启用 `LIGHTNING_AGENT_PLANNER=deepseek`，同组填写模型、官方地址、密钥，参考 [.env.example](.env.example)。默认未启用时使用 rule。若通过进程环境提供模型配置，三项必须一起设置。双击 `start-dashboard.cmd` 后，打开 [问答页面](http://127.0.0.1:8876/#ask)。三块大屏和问答共用同一份本地数据与冻结预测。可通过 `python -m scripts.serve_dashboard --port 8876 --planner rule` 使用离线模式。

启动与打开页面不会调用模型。发送问题可能产生多次计费请求。DeepSeek 只接收工具定义、固定目标、任务序号和证据核验标记，原始问句、参数、教学数据、查询结果和正文保留在本机。模型失败会说明原因，不会自动切换数据或规划器。参见[多轮问答与追问确认接口](docs/多轮问答接口.md)。本机重启服务会清除会话和待确认表单。

## 课程验收与复现

[任务对照与复现命令](model_training/results/delivery.md) · [三线模型卡](model_training/results/model_card.md) · [损失实验](model_training/results/loss_extension.md) · [线路命中诊断](model_training/results/line_hits.md) · [离线答辩材料](model_training/results/defense.html)

在仓库根目录按清单依次复核冻结指标、训练记录及导出样例。答辩材料可直接用浏览器离线打开。逐帧数据、权重和巡检简报只在本机生成。

## M5 / M6 本地联调

**历史回放与当前帧问答（#21）** 在 VS Code 选择“课设｜Issue 21 历史回放与当前帧问答”，打开[历史联调页](http://127.0.0.1:8765/?live=1&speed=1&start=0&loop=1)。默认按北京时间回放 6 月 15 日。切到 6 月 23 日可核验同日冻结导出。缺预测时仍显示当帧观测。详见[联调协议与逐窗验收](docs/issue21.md)。

**三线预测与风险核验（#20）** 在 VS Code 选择“课设｜Issue 20 本地预测与线路风险”。[配套索引、接入说明及对账命令](docs/issue20.md) 面向 #11 本地导出。未提供同版预测文件时保留历史查询，禁止以模拟数据补齐。

**五段式报告与总验收（#22）** 在同一 local 环境先运行 `python -m scripts.verify_issue20 --require-frozen`，再运行 `python -m scripts.verify_issue22`。先看原题与差异，再演示明确产品头后的 AQ4、AQ6、当前帧追问和循环上限。3.5 小时无对应预测头，模拟与改用其他起报的结果单列。轨迹与报告留在被忽略的 `results/issue22-review/`。详见 [Issue 22 说明](docs/issue22.md)。

**OpenAI 兼容规划器（#19）** 默认使用离线规则。VS Code 提供独立的模拟任务启动项，可在授权环境中选择兼容接口。配置、证据校验、数据边界与离线复测见 [规划器说明](docs/issue19.md)。

**主子智能体与多轮研判（#18）** 在 VS Code 启动“课设｜启动智能体与 SSE 联调页”，按页面的“连续研判”顺序操作。[演示与验收说明](docs/issue18.md) 包含计划轨迹、模拟预测窗口、并发隔离和缺失数据处理。

**本地历史落雷（#17）** 在 VS Code 的“运行和调试”选择“课设｜Issue 17 本地历史落雷查询”，按 F5 打开 [联调页](http://127.0.0.1:8765/)。数据目录、双范围查询、DuckDB 独立复算及错误处理见 [本地历史查询说明](docs/issue17.md)。

第一阶段使用共享模拟帧和 LangGraph 规则规划器。启动、验收命令和 API 示例见 [智能体与 SSE 回放说明](docs/issue4.md)。本地规则运行无需外部模型密钥。#20 通过独立的本地模式读取 #33 冻结预测，配套的 `/api/forecast/verification` 提供事后同窗对照。

在已配置的项目根目录执行 `python -m scripts.verify_issue4` 可重新生成本机验收结果。使用 `python -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765` 启动后访问 [本地联调页](http://127.0.0.1:8765/)。

### 历史雷电观测链路

`realtime/observations.py` 通过项目共用的 `LIGHTNING_DATA_DIR` 配置读取 `lightning_points_202606.csv`，按 15 分钟事件时间输出独立的历史观测 SSE。配置优先读取环境变量，再读取仓库根目录的 `.env`，相对路径以仓库根目录为准。`.env.example` 已给出 `02_原始数据` 示例。

每帧保留原始事件，并将观测与预测概率帧分开。`current_ka` 的正负号表示极性，正值计正闪，负值计负闪，零值只计总数。全量事件与 `in_grid=1` 的格点统计分开返回。地图应使用 `in_grid_count`、`positive_count`、`negative_count` 和 `max_abs_current_ka`，后者是入格事件的最大绝对电流。全量峰值另由 `all_max_abs_current_ka` 返回。

```powershell
python -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765
```

- `GET /api/observations/capabilities` 查看来源、时间范围、数据版本和字段能力。
- `GET /api/observations/replay?day=2026-06-01&start=0&speed=1&loop=0` 播放某一天的 96 个 15 分钟观测帧。
- 回放日期必须是数据覆盖范围内的 `YYYY-MM-DD`。无效格式或越界日期在 SSE 建连前返回中文 JSON 错误。
- CSV 通过 `model_training/csv_v2_sha256.json` 校验版本。源文件或清单变化会触发重新加载，版本不匹配时拒绝继续提供缓存帧。
- 当前数据为本机历史教学文件，接口不将其称为在线实况。真实供应商、地图服务和授权线路身份需通过独立适配器配置，不能从脱敏坐标或 `FDR-*` 编号推断。
- 详细字段和验收边界见 [Issue 34 说明](docs/issue34.md)。

某地区 10 kV 配电网雷电风险预测与雷电智能体综合项目。
## 项目目标
围绕任务书的 M1–M6 六个模块，完成从数据校验、ETL、风险预测、线路风险、大屏回放到智能体研判的可复现流程。项目统一使用 2 km 抽象网格、15 分钟时间帧和脱敏教学数据。
## 三人并行分工
### 成员 A：数据工程与口径（M1、M2）
- 校验文件、字段、时间范围和数据版本
- 完成落雷点到 15 分钟格点场的聚合与对账
- 完成 EDA、缺测分析和数据审计报告
- 将 CSV 转换为按日期分区的 Parquet
- 建立 DuckDB 视图，使用 DuckDB / Polars 完成查询和性能对比
- 输出 data_check、data_audit、data_quality 和 bigdata_perf 结果
### 成员 B：风险预测与业务大屏（M3、M4）
- 重建 1h×24、3h×8、1h&3h 三条产品线标签
- 按时间顺序划分 train / val / test，完成特征工程和模型训练
- 计算 CSI、POD、FAR、HSS、Brier、ECE 等指标并进行概率校准
- 将格点概率聚合为线路风险等级、风险排行和暴露杆塔数量
- 完成 Plotly 或 ECharts 离线大屏、图层开关、时间轴和预测校验
- 明确 2 km 格点结果不能表述为塔级落雷定位
### 成员 C：实时回放与雷电智能体（M5、M6）
- 优先完成 FastAPI + SSE 本地历史回放
- 有条件时再扩展 Kafka + Flink 15 分钟窗口链路
- 使用 LangGraph 实现 agent ↔ tools 循环和 max_iterations 护栏
- 封装落雷查询、格点概率、线路风险、排行、措施检索、能力边界和报告生成 7 个工具
- 保留工具调用轨迹、来源 citation 和结构化错误
- 完成问句评估、五段式预警报告和实时运行记录
### 共同协作
- 成员 A 先提供统一的时间索引、cell_id、Parquet 表和数据质量结果
- 成员 B、C 共同使用成员 A 的字段定义，不重复修改数据口径
- 成员 B 提供概率帧、线路风险表和大屏数据给成员 C
- 成员 C 的工具只读取已产出的数据，不在大模型中自行计算数值
- 每人使用独立分支，提交信息写清模块和产物，合并前互相检查
- 每周至少完成一次合并测试，统一记录依赖版本、随机种子和运行命令
## 建议目录
- scripts/：可执行脚本和工具模块
- notebooks/：EDA 与模型实验 Notebook
- results/：指标、审计、质量、血缘和运行报告
- figures/：EDA、校准和大屏截图
- dashboard/：离线态势大屏
- realtime/：SSE 回放及可选 Kafka/Flink 配置
- data/：本地数据链接或只读副本
## 技术环境
- Python 3.10+
- numpy、pandas、scipy、scikit-learn、matplotlib
- duckdb、polars、pyarrow
- fastapi、uvicorn、plotly
- langgraph、langchain-core、langchain-openai
- 可选：Java/JVM、Kafka、Flink、Docker
## 运行原则
- 训练、阈值选择和校准严格遵守时间顺序
- 不使用起报时刻之后的数据作为特征
- 所有结果应能追溯到数据文件、脚本、参数和版本
- 无 Kafka/Flink 时明确标注为本地 SSE 历史回放
- 无外部 LLM 时可用规则规划器验证图结构，但不能表述为大模型推理结果
- 不叠加真实地图底图，不还原真实位置、单位或线路名称
## 数据说明
数据文件位于 01_任务书/ 和 02_原始数据/。详细口径以任务书、数据字典.md 和 打包说明.txt 为准。
