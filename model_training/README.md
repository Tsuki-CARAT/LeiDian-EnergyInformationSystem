# 模型训练模块

## 课程验收与复现

[任务对照与复现命令](results/delivery.md) · [三线模型卡](results/model_card.md) · [损失实验](results/loss_extension.md) · [线路命中诊断](results/line_hits.md) · [离线答辩材料](results/defense.html)

在仓库根目录按清单依次复核冻结指标、训练记录及导出样例。答辩材料可直接用浏览器离线打开。逐帧数据、权重和巡检简报只在本机生成。

## #7 · 列式查询、数据审计与微批对账

[数据审计](results/data_audit.md) · [EDA 笔记本](notebooks/01_eda.ipynb) · [性能与压测](results/bigdata_perf.md) · [质量门](results/data_quality.json) · [血缘与 SQL](results/lineage.md)

在仓库根目录使用安装了 requirements.txt 的项目环境，执行 `python model_training/scripts/etl_parquet_duckdb.py`。程序复用 #6 的输入包，独立核验后在 `model_training/local_outputs/issue7` 建立 DuckDB 和八表 Parquet。可用 `--day 2026-06-15` 单独回放指定分区。压力测试数据只在临时库使用，模型权重和真实预测帧不参与。课程官方校验包未提供，当前质量门结果仅适用于 CSV v2 自建清单。

## #11 · 真实预测帧与线路风险

[导出、分级及联调简报](results/line_risk_brief.md) · [线路风险敏感性分析](results/line_risk_sensitivity.md)

使用 #10 的三个冻结模型，运行 `py -3.12 model_training/scripts/04_line_risk.py` 可在本机导出两个连续起报共 68 份预测。入口是根目录下的 `results/forecast_exports/index.json`。使用 `py -3.12 model_training/scripts/verify_issue11.py` 核对导出与同窗实况。真实帧、台账、权重和参数文件只保留在本地。环境设置及两个消费端的可选检查见简报。

## #10 第二阶段 · 固定版本终评

[终评报告与复现命令](results/eval_report.md) · [逐头指标与分箱](results/metrics.json) · [推理版本及阈值清单](experiments/issue10/frozen/manifest.json) · [测试可靠性图](figures/calibration/test.png)

三条线均已在冻结后终评。下文的测试集封存说明描述各阶段当时的状态。后续 #11 应使用清单中每条线的 `version`、`method` 和对应头的阈值，在本机通过 `issue10_freeze.load_lock()` 校验并读取参数。1h×24 和 3h×8 使用 Platt，1h&3h 使用保序回归。不能用测试成绩重新选模型或调整阈值。

## 降低空报的训练复验

[实验报告、逐头对照及复现步骤](experiments/far_reduction/README.md)比较 5 分钟活动变化、长历史和多模型组合。新方案仅作为验证候选，原 #10 第一阶段交接不变。

## #10 第一阶段 · 三条线的验证集校准

[验证报告与复现步骤](experiments/issue10/README.md)汇总 34 个头的原始概率、温度缩放、Platt 和保序回归。阶段索引保存在本地 `local_outputs/issue10_val_v1/validation_index.json`，仅供复核。测试集继续封存，原 #25 交接及 #28 候选保持不变。

模型训练与验证见 [#8 基线报告及复现命令](results/baseline.md)。

Issue #6 已将 CSV 清洁版 v2 接入训练输入流程。先读 [数据校验记录](results/data_check.md)。所有命令从仓库根目录执行。

## PR #27 后续训练与空报复验

| 顺序 | 实验报告与复现命令 | 本地运行目录 |
|---|---|---|
| 1 | [延长训练与分散组批](experiments/precision_followup/README.md) | `pr27_followup` |
| 2 | [历史空间偏置与强雷暴降权](experiments/storm_balance/README.md) | `storm_v1` |
| 3 | [雷暴位移、概率校准与阈值迁移](experiments/validation_motion/README.md) | `motion_probe_v1`、`calibration_validation_v1` |
| 4 | [困难负样本、端到端解码与等权融合](experiments/edge_refinement/README.md) | `edge_v1`、`edge_joint_v1`、`edge_blend_v1`、`edge_review_v1` |

先准备下文 #25 的数据和本地权重。完整复现请在独立工作副本按顺序运行，使用表中目录名。前两份报告中的 `_repeat` 示例适合单阶段复跑，串联各阶段时分别将 `$run` 设为 `pr27_followup` 和 `storm_v1`，下游脚本按这两个名字读取产物。各报告的 `local_outputs/` 路径均相对于 `model_training/`，图表、逐帧预测和权重仅在本地生成。

3h×8 等权融合仅作为探索候选。验证后段的检出率下降，仍需新时段复验。另两线保留第二阶段方案。原 #25 交接索引保持不变，#10 校准仅在验证集预演，尚未冻结部署阈值或开展测试集终评。

## #25 高空报率优化与 #10 交接

查看 [训练前预案](results/issue25/plan.md)、[验证报告](results/issue25/report.md)、[实验配置](results/issue25/config.json) 和 [候选索引](results/issue25/selected_models.json)。本轮保留 #9 的所有结果，按任务书 §4.1–4.7 和扩展要求第 4 条执行。未使用测试集选型或终评。

### 从头复验

先按下文构建 #6 的 `issue6_v2`，保留八个原始 CSV 供校验。使用 #9 相同的 Python 3.12、CUDA 版 PyTorch、NumPy 和 Matplotlib 环境。需要 `local_outputs/issue9_log_2026`、`issue9_log_2027` 下共六份权重和对应的配置、验证记录。缺失时先按下文 #9 命令用 `--prefix issue9` 重新训练，记录重训版本。先核对数据、掩码、训练均值与标准差、权重、68 组本地逐头结果和仓库中 #9 的阈值及汇总指标。任何一步报错先定位差异再继续。

从仓库根目录按顺序执行。正式运行名为 `issue25`。示例使用新运行名和独立汇总目录，避免覆盖正式交接文件。环境或脚本变化时改用另一个新名称。下列 PYTHONPATH 仅适用于本机依赖目录。

~~~powershell
$env:PYTHONPATH = 'model_training/local_outputs/issue8_cuda;model_training/local_outputs/issue6_deps'
$run = 'issue25_repeat'
$out = "model_training/local_outputs/${run}_report"
py -3.12 -m unittest discover -s model_training/tests
py -3.12 model_training/scripts/verify_precision.py --baseline-only
py -3.12 model_training/scripts/train_precision.py --run $run
py -3.12 model_training/scripts/train_precision.py --run $run --combo
py -3.12 model_training/scripts/score_precision.py --run $run
py -3.12 model_training/scripts/issue25_summary.py --run $run --out $out
py -3.12 model_training/scripts/verify_precision.py --run $run --out $out
~~~

- 单项先行，组合单独训练。三条产品线、两个种子，14 个候选配置各有 6 份记录。4/8/16/32 轮共享训练前缀，所以 84 份候选记录对应 66 条独立训练轨迹。另有 #9 和两个简单对照。实际早停、最佳轮、损失、更新次数与资源消耗见 [逐轮表](results/issue25/curves.tsv) 和 [运行记录](results/issue25/models.json)。#9 缺失的逐轮资源字段保留 NA。
- 本地结果按 `model_training/local_outputs/<run>/<case>/<product>_<seed>/` 分开。正式训练产物为 `model.pt`、`run.json`，统一评分读取或生成 `validation.json`。中断后以相同命令恢复，已完成的权重和评估记录需通过校验。哈希基于文件字节，换行方式、依赖和 GPU 差异都应记录。配置文件由汇总脚本导出，固定参数实现见 `train_precision.py`。
- 汇总脚本先校验 99 个阈值的决策和配对约束，再重载 种子 2026的三个候选。独立复验用排序法重算 68 个基线头和 34 个交接头的两套阈值与混淆矩阵。只需重绘仓库报告可执行 `py -3.12 model_training/scripts/issue25_report.py`，无需 GPU、原始数据或权重。

### 给 #10 的使用约定

读取 #25 索引中每条产品线的 `weights`（相对于 `model_training/`），先对照 SHA-256。用 `train_precision.Forecast(len(windows), variant)` 加载对应 state_dict，保持 `eval()`。列序见 `source.columns`，按索引先变换、再标准化，最后对每个快照的 `mask_indices` 置零。输入为批量 × 历史快照 × 25 × 65 × 71。参考 `score_precision.predict` 的批量和 sigmoid 顺序。气象组消融保留全部输入列与海陆代理，多尺度版本额外含空间分支。

`validation_only` 中的最大 CSI 和匹配 POD 阈值仅用于验证比较。#10 需另行校准、冻结最终阈值，再统一终评。原始 CSV、特征、权重及逐帧输出仅保存在本地。

## #9 GPU 对照实验

查看 [实验预案](results/experiment_plan.md)、[消融报告](results/ablation.md) 和 [复现 Notebook](notebooks/02_predict_eval.ipynb)。选定的权重和暂用验证阈值见 [候选索引](results/selected_models.json)。测试集仍封存。

从仓库根目录使用 Python 3.12.8，沿用 #6 的 issue6_v2 和基础科学计算依赖。#9 的训练环境使用 torch 2.8.0+cu128、NumPy 2.2.6、scikit-learn 1.8.0、SciPy 1.13.1、joblib 1.5.3、Matplotlib 3.8.4。使用具备相同版本的环境即可。本机 CUDA 版 torch 已在独立目录，避免与 #8 的 CPU 版本混用。其他机器可在独立环境通过 PyTorch 官方 cu128 源安装 torch 2.8.0。

~~~powershell
$env:PYTHONPATH = 'model_training/local_outputs/issue8_cuda;model_training/local_outputs/issue6_deps'
py -3.12 -m unittest discover -s model_training/tests -v
py -3.12 model_training/scripts/03_train_experiment.py --prefix issue9
py -3.12 model_training/scripts/ablation_report.py --prefix issue9 --out model_training/local_outputs/issue9_report
py -3.12 model_training/scripts/replay_validation.py --run issue9_log_2026 --product 3h_8 --head 1
~~~

每个运行名为前缀、方案和种子用下划线拼接。复验时换用新前缀，同配置完整运行会跳过，残缺目录不覆盖。重放其他候选时改用索引中该产品线的 run 和 product。log 方案重载后先变换前 8 列，再用本次训练段参数标准化。重放脚本按训练设备执行。GPU 权重请保持 CUDA 环境，跨设备输出有浮点差异。相同种子固定初始参数和样本顺序，硬件、算子及驱动差异可能引入数值波动。

只看结果时无需 GPU 或本地权重。Notebook 默认读取已提交的摘要，也可以直接用以下命令重绘。

~~~powershell
py -3.12 model_training/scripts/ablation_report.py --summary model_training/results/ablation_summary.json --out model_training/local_outputs/replot9
~~~

## 复现训练输入

使用 Python 3.10+，本次验证为 Python 3.12.8。按需在独立环境安装下列依赖。已配置本机项目依赖时，只需设置 PYTHONPATH 并运行测试和构建命令。

~~~powershell
py -3.12 -m pip install --target model_training/local_outputs/issue6_deps -r model_training/requirements-inputs.txt
$env:PYTHONPATH = 'model_training/local_outputs/issue6_deps'
py -3.12 -m unittest discover -s model_training/tests -v
py -3.12 model_training/scripts/01_data_check.py --run issue6_v2
~~~

默认读取 02_原始数据，可用 --data-dir 指向同版本的八张 CSV。--run 使用新目录名，重复执行改为 issue6_v3 等。脚本不会覆盖已有运行。若退出码非零或缺少最后生成的 data_quality.json，禁止使用该次输出。对账失败按报错定位帧格，源表哈希失败先找回原始文件。自建清单允许 Git 的 CRLF/LF 转换，原始 SHA-256 另行保存。官方原包和切分索引仍待核对。

## 输出与训练约定

新版 NPZ 的 candidate_start_frames 表示 2,784 个数组位置。valid_start_frames 表示 2,557 个有效起报，不能直接取数组前 2,557 帧。用 origins.npz 中的 train、validation、test 布尔掩码索引。split_reference 下的 label_only_counts 仅检查标签窗口，leakage_safe_start_counts 还检查历史长度。旧版 NPZ 的逐头统计包含预热期，请用新命令重建。

feature_quality.md 与 feature_quality.json 按有效起报分别报告三段分布、零值、常量列、尾部计数和逐要素填补前后差异。相关矩阵只在训练段计算。coverage.svg 为上北下南的首小时气象覆盖图。全月核查仅用于记录覆盖变化，不回写特征。统计报告和图仅保存在本地。

本地目录为 model_training/local_outputs/加运行名。禁止上传数据、分区、张量或权重。训练输入构建无随机采样，无模型阈值。两次运行可核对 data_quality.json 内的特征哈希。

| 产物 | 使用方法 |
|---|---|
| source_audit.json、lightning/date=YYYY-MM-DD/ | 八表审计与全量按日落雷明细，查询入格点须限定 in_grid=1 |
| lightning_grid_15min.npz | 逐格次数、最大绝对电流和三线小端位压缩标签。时间使用虚拟 +08:00，按帧号与特征对齐 |
| features.npy | 按起报、行、列、特征排列，用 numpy.load 的 mmap_mode="r" 分批读取 |
| feature_config.json | 固定列顺序、单位、窗口、填补参数及有效范围。首 24 帧占位，不参与训练 |
| origins.npz | frame、time、valid、train、validation、test、last_lightning、weather_hour，布尔掩码直接索引第一维 |
| data_quality.json、data_check.md | 版本、校验值、逐头正样本率、对账结果和可读报告 |

所有时间窗口左闭右开。历史次数覆盖 1/4/12/24 帧，上一帧统计绝对电流峰值与全域活跃格比例。3×3、5×5、半径 10 km 圆盘统计前一小时次数，含中心，越界补零。按任务书 2 km 边长计算，圆盘含 81 个格心。空间位置由行列和距中心距离给出，日内时间用正余弦编码。

小时气象假设观测小时结束后可用，在 t=06:15 取 05:00 的记录。首个有效起报前 6 小时的观测用于拟合分要素均值，随后冻结。五个缺失标记区分填补值与真实零值。首小时气象覆盖作为海陆代理，不能识别真实海岸线。改动起报及以后观测不得改变当前特征。

train_heads.py 使用 taskbook_split.training_ranges()，与 origins.npz 逐段一致。仅训练段拟合标准化。旧的 leakage_safe_start_ranges() 只检查标签窗，不能单独用作特征训练范围。SGD 默认仅训练和验证，--final-test 独立重载冻结模型。

## 接口与模拟数据

- `schemas/probability_frame.schema.json` 定义大屏和智能体共用字段。
- `mock/probability_frame.mock.json` 是明确标记 `is_mock: true` 的合成 65×71 概率帧。
- `scripts/validate_csv.py` 可查看字段、缺测率、时间范围、重复主键、外键及导出符合口径的完整概率帧。

## 固定口径

- 网格 65×71，共 4,615 格，2 km 分辨率。
- 时间为虚拟 2026-06，全月 2,880 个 15 min 帧。
- `cell_id = row * 71 + col`，row 自南向北，col 自西向东。
- `coordinate_origin = bottom_left_zero_based`，`probability_grid[0][0]` 对应西南角。大屏若以左上角为原点且屏幕行号向下递增，绘制北朝上的地图时使用 `screen_row = 64 - row`，列号不变。接口保留原始行序。
- 1h×24 为 24 个每头 4 帧标签，3h×8 为 8 个每头 12 帧标签，1h&3h 为 0–1 h 与 0–3 h 两个头。
- 标签以起报帧 t 为公式起点，最大跨度 96 帧，因此全月可构造 2,784 个起报帧。


## 单独复查审计和标签

```powershell
python model_training/scripts/audit_source_data.py --data-dir "02_原始数据" --output "model_training/local_outputs/source_audit.json"
python model_training/scripts/build_lightning_products.py --lightning-csv "02_原始数据/lightning_points_202606.csv" --output-npz "model_training/local_outputs/lightning_grid_15min.npz"
python -m unittest discover -s model_training/tests -v
```

审计报告仅保存汇总统计。标签脚本将 `in_grid=1` 的落雷记录按事件时间向下对齐到 15 min 帧，输出次数场、每格最大绝对电流和 bit-packed 标签。manifest 记录数据 SHA-256、输入行数、聚合总数、帧数、标签头形状与各头正样本率。

## 文件说明

- `scripts/audit_source_data.py` 核对 8 个 CSV 的行数、字段缺失、主外键和 cell_id 公式。
- `scripts/build_lightning_products.py` 按任务书公式重建落雷次数场和 34 个标签头。
- `scripts/train_heads.py` 提供按头训练、验证选阈值和测试评估入口。
- `scripts/train_baseline.py` 是早期单标签通用演示，不作为本项目的 34 头训练入口。
- `tests/` 包含网格、Schema 样例、CSV 校验、标签公式和时间切分测试。
