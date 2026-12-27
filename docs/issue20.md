# M6 三线预测与线路风险接入

## 当前范围

这是供 #11 和 #16 联调的消费端约定，依据任务书 §1.4、§4.2、§5.2、§7.2、§7.6 和扩展要求第 1、2 条。沿用共享 Schema 1.0.0，增加独立索引和同版风险表。已按 [#10 冻结清单](../model_training/experiments/issue10/frozen/manifest.json) 和 [#33 导出约定](../model_training/results/line_risk_brief.md) 接入。训练阶段的单起报首头预览仅供开发。

规则规划器在本机读取预测。保留原七个工具、主子图、模拟联调和 #17 历史观测。模型训练、校准、正式导出和制表归 #10、#11。正式报告、历史 SSE 和大屏页面分别跟进 #22、#21 和 #16。未核对冻结产物前不能宣称真实业务终验通过。

## 本地运行

在 VS Code 打开仓库根目录。沿用 #17 的 `LIGHTNING_DATA_DIR` 指向校验通过的教学包。把导出放在已忽略的 `results/forecast_exports/`，按 F5 选择“课设｜Issue 20 本地预测与线路风险”。打开 [联调页](http://127.0.0.1:8765/)，先点“查看可用数据”。页面按实际导出提供每条可用产品的首个排行示例。无导出时可继续查询历史观测。

命令行方式在仓库根目录执行。仅向回环地址提供本地数据，终端输出请留在本机。

~~~powershell
$env:LIGHTNING_DATA_SOURCE = "local"
$env:LIGHTNING_AGENT_PLANNER = "rule"
$env:LIGHTNING_FORECAST_DIR = "results/forecast_exports"
.\.venv\Scripts\python.exe -m scripts.lightning_agent --interactive
.\.venv\Scripts\python.exe -m scripts.verify_issue20
.\.venv\Scripts\python.exe -m scripts.verify_issue20 --require-frozen
~~~

普通核验选择三条产品线各一个同头、同版、相邻 15 分钟的两帧样本，检查全域统计、两角及峰值格点、全量线路与排行。严格核验使用 `--require-frozen`，逐项检查导出区间全部起报的 24 + 8 + 2 个头。#33 默认两个起报共 68 份。缺帧、缺头、未覆盖同一连续区间、版本或文件摘要不一致都会返回非零退出码。脚本核对消费端数据，模型推理复现及正式浏览器验收需另行完成。

- 逐头比对 #10 的版本、校准参数摘要、阈值扫描来源及按 float32 发布的阈值。核对清单本身的摘要、起报所在验证段及预测头有效窗。仅将预览改标为 `frozen` 无法通过。
- 比对 #11 汇总与 #10 的验证段指标。对每个起报的每个头，核验格点、条件次数及强度、全量线路、风险表和同窗实况。只在事后对照时校验事件与标签，常规预测不依赖 `verification.json`。
- 如需在本机复算真实导出，请从模型负责人处按课程规定取得完整导出目录，或按 [#11 复现说明](../model_training/results/line_risk_brief.md) 在具备模型权重与校准参数的环境运行导出脚本。GitHub 上的冻结清单和汇总文件不包含逐帧预测。

## 给导出端的约定

下列命令直接输出 Pydantic 约束生成的 JSON Schema，不依赖本地数据。

~~~powershell
.\.venv\Scripts\python.exe -m scripts.verify_issue20 --schema index
.\.venv\Scripts\python.exe -m scripts.verify_issue20 --schema sidecar
~~~

| 文件 | 内容 |
| --- | --- |
| `index.json` | `schema_version` 为 `m6-index-1`，`entries` 的每项含唯一 `stem`、`identity` 和 `sidecar_sha256` |
| `<stem>.frame.json` | 使用 `model_training.lei_dian_contract.make_frame`，符合 `model_training/schemas/probability_frame.schema.json`，`is_mock=false`，存储未平滑原始概率 |
| `<stem>.sidecar.json` | `identity` 和 `risks` 必填，冻结验收要求同窗 `conditional_count`、`conditional_peak_ka` |
| `<stem>.verification.json` | #33 的同窗实况、分级和指标文件。文件名后缀包含风险表和校验文件的摘要前缀 |
| `validation-<索引 SHA-256>.json` | 导出起报区间、冻结版本与完整验证段逐头汇总 |

1. 每个起报、产品和头一项。每次只发布一个版本，禁止同键歧义。文件名与版本标识使用字母、数字、点、下划线或短横线，以字母或数字开头。SHA-256 按文件原始字节计算，使用小写十六进制。先写帧与配套文件，最后替换索引。
2. 索引和配套文件的 `identity` 完全相同。包括 `frame_time`、`product`、`head`、`valid_start`、`valid_end`、`model_version`、`calibration_version`、`calibration_source`、`threshold`、`threshold_source`、`stage`、`data_version` 和 `frame_sha256`。时间用带时区 ISO 8601，模型版本与帧一致。来源使用可回查的验证集配置标识，未校准预览应明确标记。阶段为 `validation` 或 `frozen`，本地台账版本为 `csv-v2-202606`。
3. 头编号从 1 开始。逐段产品 `1h_24` 第 k 头对应起报后 [k−1, k) 小时，`3h_8` 对应 [3(k−1), 3k) 小时。累计产品 `1h_3h` 第 1、2 头分别对应 [0, 1)、[0, 3) 小时。AQ1 的 3.5 小时无对应头，保留线路、时刻并追问，等待课程口径确认。
4. `risks` 每条线路一行。包含 `line_id`、`tower_count`、`tower_prob_mean`、`exposed_towers`、`risk_score`、`risk_level`。先检查全量台账和杆塔格点，再按全部杆塔概率均值 × (电压 / 10) × (1 + min(历史故障数, 5) × 0.04) 复核。分数和均值允许 1e-7 绝对误差，分级须完全一致。红、橙、黄下限为 0.50、0.35、0.20，其余蓝。暴露按概率 ≥ 0.35 逐塔计数。按未取整分数降序，同分按编号升序。等级分布覆盖所有线路。
5. 可选次数、强度均为西南原点 65×71 的非负有限数矩阵。沿用训练预览的条件预测语义，有落雷条件下的次数（次）及最大绝对电流（kA），已还原物理单位。格点工具给出范围内格均值与最大值。缺失返回 null 和不可用提示。禁用未来实况、概率换算或观测标签代填。条件次数不能直接当作无条件落雷总数，条件峰值不含极性。

模拟模式保留 #4 的能力核对与拒答。切到本地模式后，AQ1 改为保留查询条件、等待确认有效预测头。两种模式均不自行缩短时长。

## 接口与对账

- `GET /api/capabilities` 的 `data.time` 表示历史范围。预测查看 `forecast_ranges`、`available_heads`、`forecast_errors`。按起报时刻左闭右开，缺帧、版本变化或字段可用性变化会断开区间。能力查询逐项检查导出，建议先使用小批联调切片。单帧查询只加载选中的帧与风险表。
- `GET /api/forecast?time=2026-06-21%2021:30&product=1h_3h&head=2` 为参数示例，实际时间从可用范围选择。返回 `meta`、`frame`、`rank`、两个可选预测场、单位和来源。将 `frame` 交给 #16 的 `adapt`，用 `rank` 展示正式四级风险。帧内旧版 `line_risks` 与非同窗 `lightning_points` 留空，实况另取。对比时使用相同 `sidecar_sha256` 和 `cell_id = row * 71 + col`。失败应清空旧图层。
- `POST /api/chat` 发送 `message`，多轮按原样回传上轮 `context`。先问“有哪些预测头”，再按实际起报、产品和头查询全域概率、单格概率、线路风险、重点值守排行或联合研判。工具使用 `forecast={"product":"3h_8","head":2}`。起报向下对齐到 15 分钟，保留原请求时间。走廊按格点去重。格点工具的 `query_threshold` 可调整，原模型 `threshold`、概率和线路风险保持不变。
- 联合研判沿用 AQ4 的实况、线路、格点顺序。预测版本或窗口变化会停止后续取证，仅展示已核验部分。2 km 结果不能用于单塔定位、带电作业判断或生产决策。
- 合成复测用 `python -m pytest -q tests/test_local_forecasts.py`，临时目录中构造 34 个头、两个连续起报和虚构台账，测试结束不提交文件。禁止提交教学包、预测文件、真实对账值、模型权重、密钥与本地运行轨迹。

## 大屏同窗对照

前端按同一产品、起报时间和预测头请求两次。先从 `GET /api/forecast` 取得预测与 `meta.sidecar_sha256`，再把该摘要作为 `sidecar_sha256` 传给 `GET /api/forecast/verification`。摘要可选，建议始终携带，防止渲染时混用两次导出。两个接口只读本地数据，均禁用成功响应缓存。校验接口独立于智能体七工具，不参与预测取证。

~~~powershell
$api = "http://127.0.0.1:8765/api/forecast"
$query = "time=2026-06-21%2021:30&product=1h_3h&head=2"
$prediction = Invoke-RestMethod -Uri "${api}?${query}"
$check = Invoke-RestMethod -Uri "${api}/verification?${query}&sidecar_sha256=$($prediction.meta.sidecar_sha256)"
~~~

上例使用 #33 默认起报时刻。其他导出请先查看可用起报范围。校验响应包含 `source_kind=post_event_verification`、`meta`、`units`、`sources` 及下列字段。

| 字段 | 用途 |
| --- | --- |
| `lightning_points` | 左闭右开窗口内的入格事件，逐条核对时间、位置与带符号电流，同格重复事件保留 |
| `actual_count`、`actual_peak_ka` | 同窗实况次数和最大绝对电流矩阵，分别为次、kA |
| `grades`、`grade_lower_bounds` | 概率、条件次数、条件峰值分别按 0.20/0.35/0.50、2/5/10、10/30/60 划分四档。等于边界计入更高一档 |
| `metrics` | 以冻结阈值判断概率，以同窗次数大于零作为实际标签，返回 tp、fp、fn、tn、POD、FAR、CSI，零分母返回 null |

切换产品、起报或预测头时先清空旧图层，丢弃已过期的异步响应。校验文件缺失或不一致时清空实况与指标，保留可核对的当前预测。预测本身缺失时全部清空并显示中文提示。平滑、透明度和显示阈值只改变绘图。请在正式大屏通过三线各两个起报的浏览器复核后再关闭 #20。

聊天联调时，每次追问都原样回传上轮的 `context`，并检查工具调用轨迹。

- 先问“2026-06-21 21:30 双头未来 3 小时全域落雷次数和强度”，再问“那 2026-06-21 21:45 的落雷次数和强度呢？”。两轮都应只查预测场。换起报时刻时保留产品、预测头和范围，重算有效窗。缺帧时提示不可用，禁止用实况补齐。
- 问“预测全域落雷总数”或“预报的落雷频次”时，先说明条件次数的含义，确认是否改查对应产品和预测头的条件次数。
- 使用“结合前一小时实况研判线路风险”时走 AQ4 联合研判流程。追问“那前一小时实况落雷次数呢？”时沿用已核对的实况窗口。若另指定“2026-06-21 22:00 前一小时”，应只查北京时间 21:00 至 22:00 的实况，左闭右开。
- “前一小时”缺少截止时刻时，返回的 `context.pending_previous_hour` 为 `true`。补齐时刻后按该时刻向前取一小时并清除标记。显式给出完整起止时间时以该时段为准。
