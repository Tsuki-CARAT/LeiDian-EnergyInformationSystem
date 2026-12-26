# M6 三线预测与线路风险接入

## 当前范围

这是供 #11 和 #16 联调的消费端约定，依据任务书 §1.4、§4.2、§5.2、§7.2、§7.6 和扩展要求第 1、2 条。沿用共享 Schema 1.0.0，增加独立索引和同版风险表。正式导出格式仍需 #11 确认。现有训练脚本的单起报首头预览缺少同版风险表和完整三线多帧索引，不能当作冻结产物。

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

普通核验选择三条产品线各一个同头、同版、相邻 15 分钟的两帧样本，检查全域统计、两角及峰值格点、全量线路与排行。严格核验另要求所选区间标记为 `frozen` 且包含次数、强度。无符合条件的产物时退出码非零。脚本校对本机取数接口，不能替代核对 #10 冻结清单、导出算法与大屏实际渲染。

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
| `<stem>.sidecar.json` | `identity` 和 `risks` 必填，可另含同窗 `conditional_count`、`conditional_peak_ka` |

1. 每个起报、产品和头一项。每次只发布一个版本，禁止同键歧义。文件名与版本标识使用字母、数字、点、下划线或短横线，以字母或数字开头。SHA-256 按文件原始字节计算，使用小写十六进制。先写帧与配套文件，最后替换索引。
2. 索引和配套文件的 `identity` 完全相同。包括 `frame_time`、`product`、`head`、`valid_start`、`valid_end`、`model_version`、`calibration_version`、`calibration_source`、`threshold`、`threshold_source`、`stage`、`data_version` 和 `frame_sha256`。时间用带时区 ISO 8601，模型版本与帧一致。来源使用可回查的验证集配置标识，未校准预览应明确标记。阶段为 `validation` 或 `frozen`，本地台账版本为 `csv-v2-202606`。
3. 头编号从 1 开始。逐段产品 `1h_24` 第 k 头对应起报后 [k−1, k) 小时，`3h_8` 对应 [3(k−1), 3k) 小时。累计产品 `1h_3h` 第 1、2 头分别对应 [0, 1)、[0, 3) 小时。AQ1 的 3.5 小时无对应头，保留线路、时刻并追问，等待课程口径确认。
4. `risks` 每条线路一行。包含 `line_id`、`tower_count`、`tower_prob_mean`、`exposed_towers`、`risk_score`、`risk_level`。先检查全量台账和杆塔格点，再按全部杆塔概率均值 × (电压 / 10) × (1 + min(历史故障数, 5) × 0.04) 复核。分数和均值允许 1e-7 绝对误差，分级须完全一致。红、橙、黄下限为 0.50、0.35、0.20，其余蓝。暴露按概率 ≥ 0.35 逐塔计数。按未取整分数降序，同分按编号升序。等级分布覆盖所有线路。
5. 可选次数、强度均为西南原点 65×71 的非负有限数矩阵。沿用训练预览的条件预测语义，有落雷条件下的次数（次）及最大绝对电流（kA），已还原物理单位。格点工具给出范围内格均值与最大值。缺失返回 null 和不可用提示。禁用未来实况、概率换算或观测标签代填。分级标准需随 #11 最终输出确认。

模拟模式保留 #4 的能力核对与拒答。切到本地模式后，AQ1 改为保留查询条件、等待确认有效预测头。两种模式均不自行缩短时长。

## 接口与对账

- `GET /api/capabilities` 的 `data.time` 表示历史范围。预测查看 `forecast_ranges`、`available_heads`、`forecast_errors`。按起报时刻左闭右开，缺帧、版本变化或字段可用性变化会断开区间。能力查询逐项检查导出，建议先使用小批联调切片。单帧查询只加载选中的帧与风险表。
- `GET /api/forecast?time=2026-06-15%2012:45&product=1h_3h&head=2` 为参数示例，实际时间从可用范围选择。返回 `meta`、`frame`、`rank`、两个可选预测场、单位和来源。将 `frame` 交给 #16 的 `adapt`，用 `rank` 展示正式四级风险。帧内旧版 `line_risks` 与非同窗 `lightning_points` 留空，实况另取。对比时使用相同 `sidecar_sha256` 和 `cell_id = row * 71 + col`。失败应清空旧图层。
- `POST /api/chat` 发送 `message`，多轮按原样回传上轮 `context`。先问“有哪些预测头”，再按实际起报、产品和头查询全域概率、单格概率、线路风险、重点值守排行或联合研判。工具使用 `forecast={"product":"3h_8","head":2}`。起报向下对齐到 15 分钟，保留原请求时间。走廊按格点去重。格点工具的 `query_threshold` 可调整，原模型 `threshold`、概率和线路风险保持不变。
- 联合研判沿用 AQ4 的实况、线路、格点顺序。预测版本或窗口变化会停止后续取证，仅展示已核验部分。2 km 结果不能用于单塔定位、带电作业判断或生产决策。
- 合成复测用 `python -m pytest -q tests/test_local_forecasts.py`，临时目录中构造三线各两帧和虚构台账，测试结束不提交文件。禁止提交教学包、预测文件、真实对账值、模型权重、密钥与本地运行轨迹。
