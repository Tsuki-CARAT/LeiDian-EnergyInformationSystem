# 课程交付清单与复现指南

某地区电网 10 kV 线路脱敏样本（2026） · CSV v2 · 虚拟北京时间 2026 年 6 月

**答辩先打开 [离线讲解](defense.html)，再查 [模型卡](model_card.md) 与 [终评报告](eval_report.md)。** 需要演示线路巡检时，在本机打开仓库根目录的 `results/line_brief.html`。该页为静态简报。模型资料放在 `model_training/` 内，真实帧及本机离线包位于仓库根目录下的 `results/`。以下命令均从仓库根目录运行。

## 按任务书验收

依据任务书、数据字典、CSV 打包说明、扩展要求第 4 条、技术讲解第 21、27–31 页和 Issue #12。对应 PR、复现步骤和证据如下。模型部分核对数据、训练、评估、线路风险与样例接口。下游页面及回放服务另行验收。

|任务书与来源|复现步骤|交付物与结论|
|---|---|---|
|§2.2–2.4 · #6 / PR #13、#7 / PR #35|B1|[数据校验](data_check.md)、[审计](data_audit.md)、[EDA 笔记本](../notebooks/01_eda.ipynb)、[四幅图](../figures/eda/)。八表通过自建清单。378,741 条回击中 372,914 条入格。课程原包仍待核对。|
|§3.2–3.6 · #7 / PR #35|B1|[性能及微批报告](bigdata_perf.md)、[质量门](data_quality.json)、[血缘和 SQL](lineage.md)。30 个日分区，全月次数与峰值共 13,291,200 个帧格零差异。10 倍和 50 倍扩容对账通过。6 月 15 日 566 批、96 窗，主动注入的 1 条迟到记录被丢弃。|
|§4.1–4.3 · #6 / PR #13|B1、A3|[标签边界与分段](data_check.md)、[特征测试](../tests/test_training_features.py)。三线共 34 头、25 列特征。有效起报 1,887 / 334 / 336。时间切分依任务书数量重建，末 14 帧未分配。|
|§4.4、扩展 4 · #8 / PR #15|B2|[基线](baseline.md)、[独立训练入口](../scripts/02_train_model.py)。按学生包调整为 2 km、4 快照和 25 通道，三线独立训练。原始记录在 `model_training/local_outputs/issue8_baseline/`。|
|§4.6、扩展 4 · #9 / PR #24、#25 / PR #27、PR #28|B2–B3、A1|[实验入口](../scripts/03_train_experiment.py)、[评估笔记本](../notebooks/02_predict_eval.ipynb)、[单变量消融](ablation.md)、[精确率与检出率对照](issue25/report.md)、[后续验证](../experiments/precision_followup/README.md)。已报告两种子均值、范围及开销。|
|§4.5 · #10 / PR #31、#32|B4、A2|[冻结清单](../experiments/issue10/frozen/manifest.json)、[指标](metrics.json)、[终评](eval_report.md)、[可靠性图](../figures/calibration/)。34 头 × 4 方法 × 3 段，共 408 组阈值及指标核对。|
|§4.6–4.7 · #12 本次提交|A1–A3|[模型卡](model_card.md)、[逐轮曲线](frozen_curves.png)、[复验记录](delivery_check.json)、[损失扩展](loss_extension.md)。三线复训得到相同的选轮和权重，已核对样例版本。|
|§5.2、§5.5、扩展 1 的数据接口 · #11 / PR #33|B5、A1–A2|[分级与接口](line_risk_brief.md)、[敏感性](line_risk_sensitivity.md)、[命中诊断](line_hits.md)。原始 68 份样例和新增 3,264 份全日预测分开核验。已有接口记录不等于正式页面通过。|

## 实验取舍与答辩要点

- 对同一时效比较。冻结测试段未来 1 小时，逐小时模型 CSI 23.5209%，短临 21.8632%。未来 3 小时，三小时模型 25.3000%，短临 26.9866%。全天产品还要承担远期预报，不能按整线均值直接排名。测试段三线整体 FAR 仍高，模型仅供教学。
- §4.6 选做第 1 项用合成输入验证因果掩码，未来权重和扰动后的前缀变化均为零。第 2、3 项的 Swin 形状、移位、合并、四专家 top-2 门控及辅助损失梯度见[结构测试](../tests/test_reference_model.py)和[基线记录](baseline.md)。
- 第 4 项在**固定骨干**的相同输出上训练新增预测层，完成 3 线 × 10 方案 × 2 种子的 60 次实验。两个全天产品的分类 CSI 以 BCE 最高。短临加 Dice 为 6.1916%，BCE 为 6.1906%，差距仅 0.001 个百分点，小于种子波动。次数与峰值的 MAE 均以对数 Smooth L1 最低。DFL、负二项和 Gamma 输出维度有变化。结果仅支持这个受控设置，未做所有损失的端到端重训。保留正式模型和终评。
- 线路按全塔均值、额定电压及历史系数计算。113,560 个起报、预测头和线路组合没有红橙告警，命中率为未定义。独立生成的巡检简报使用 6 月 23 日短临 3 小时头，当天最高线路分出现在 18:45 起报。全域有雷与走廊等级回答的问题不同，不能定位单塔。
- 正式结果只使用清洁版输入。结构单元测试、阈值边界和损坏文件测试使用合成数据。全天验证样例仅核验离线文件，不代表实时服务已上线。

## A · 在已有本地产物上复核

**A1　训练环境。** 本机使用 Python 3.12.8、RTX 4080 Laptop、CUDA 12.8、torch 2.8.0+cu128、NumPy 2.2.6、SciPy 1.13.1、scikit-learn 1.8.0、Matplotlib 3.8.4。以下路径为本机已安装的独立依赖。新机器按[环境说明](../README.md)另建训练环境，使用对应 CUDA 版 PyTorch，避免混入 CPU 基线依赖。运行前须有 #6 输入、#28 模型、#10 参数及原终评记录。以下步骤不调用测试集终评。

~~~powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH='model_training/local_outputs/issue8_cuda;model_training/local_outputs/issue6_deps;model_training/scripts'
py -3.12 model_training/scripts/repeat_frozen.py
py -3.12 model_training/scripts/line_hits.py
py -3.12 model_training/scripts/loss_extension.py
py -3.12 model_training/scripts/export_history.py
~~~

第一条在临时目录重训种子 2026，复验记录为 `model_training/local_outputs/issue10_final_v1/repeat_audit.json`。本机 3 个权重文件 SHA-256 均一致，184 个状态张量的最大绝对差及逐轮验证损失最大差均为 0。训练时长随机器变化。跨设备或依赖版本变化可能导致浮点差异，严格校验不通过时保留差异，不能改写正式摘要。最后一条单独生成 `results/forecast_history/2026-06-23/index.json`，不改动原 68 份样例。

**A2　报告与接口环境。** 另开 PowerShell 或清除当前会话中的训练依赖路径。项目 .venv 使用根目录 requirements.txt，版本见[性能记录](bigdata_perf.md)。只有首次安装才需运行注释中的两行。默认使用项目数据目录和两个本地索引。

~~~powershell
# py -3.12 -m venv .venv
# .\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONUTF8='1'
$env:PYTHONPATH=$null
$env:LIGHTNING_FORECAST_DIR=$null
$env:LIGHTNING_DATA_DIR=(Resolve-Path -LiteralPath '02_原始数据').Path
.\.venv\Scripts\python.exe model_training/scripts/model_delivery.py
.\.venv\Scripts\python.exe model_training/scripts/daily_brief.py
~~~

模型卡读取已有正式指标和 A1 记录。简报脚本逐份检查全日的模型版本、分级、格点、线路排行和有效窗。输出为本地 `results/line_brief.html`。逐帧数据按授权范围留在本机。

**A3　自动化与反向验证。** 从 A2 的同一终端运行。

~~~powershell
$env:PYTHONPATH='model_training/local_outputs/issue8_cuda;model_training/scripts'
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q -rs tests model_training/tests
~~~

模型交付反向用例见[模型复验测试](../tests/test_model_delivery.py)及[帧与接口测试](../tests/test_issue11.py)。

|检查|实测结果|
|---|---|
|打乱时间或引入未来信息|随机切分和泄漏配置被拒绝。改变未来观测不改变当前特征。相邻起报共享标签窗，打乱会使同一过程跨段、虚高成绩。|
|在验证段改变首头阈值|按 0.01、冻结值、0.10 的顺序，逐小时告警格次为 139,366 / 9,269 / 2,186，三小时为 517,660 / 26,751 / 5,846，短临为 157,792 / 9,912 / 1,921。冻结值依次 0.05、0.06、0.05。源表在 [frozen](../experiments/issue10/frozen/) 的各产品 validation.tsv。另有[同帧反向记录](../experiments/issue10/reverse.tsv)。|
|修改阈值、混淆矩阵或样本数|拒绝不匹配的记录，提示“阈值不符”或“样本数不符”。|
|命中与漏报边界|合成数据检验同格多塔去重、红橙临界值、窗口右端排除、无告警返回空值。|
|文件、时间和参数异常|缺少权重或摘要不符时停止生成模型卡。无效产品或头号、起报未覆盖、样例损坏分别由导出或校验入口拒绝，不能沿用旧结果。|

**A4　打包。** 在有 Git 和 markdown-it-py 4.2.0 的 Python 3.12 环境中，先完成 A2，再执行 `py -3.12 model_training/scripts/package_course.py`。生成 `results/model_evidence.zip` 和本机展开版，打开包内 index.html 查看。包内只附相关代码，运行测试仍需原项目。

## B · 从头重建的顺序

以下是原实验与导出顺序，供独立工作副本使用。实际执行单条命令出现错误即停止，不在现有冻结工作区重建。需要自备同版八表、依赖和本地模型目录。脚本使用固定交接名及来源摘要，换设备重训产生不同哈希时，应作为新实验记录，不能用旧索引给新权重背书。

**B1　重建输入与列式查询。** 使用 [#6 依赖](../requirements-inputs.txt) 和独立项目 .venv。

~~~powershell
$env:PYTHONPATH='model_training/local_outputs/issue6_deps'
py -3.12 model_training/scripts/01_data_check.py --run issue6_v2
$env:PYTHONPATH=$null
.\.venv\Scripts\python.exe model_training/scripts/etl_parquet_duckdb.py
~~~

本地输出目录为 `model_training/local_outputs/issue6_v2` 和 `model_training/local_outputs/issue7`。只接受质量门通过的产物。

**B2　基线、两种子消融与首轮训练。** #8 的 CPU 环境和原命令见[基线说明](baseline.md)。#9 起切换至 A1 训练环境。

~~~powershell
$env:PYTHONPATH='model_training/local_outputs/issue6_deps'
py -3.12 model_training/scripts/02_train_model.py --run issue8_baseline --epochs 4 --batch 16
$env:PYTHONPATH='model_training/local_outputs/issue8_cuda;model_training/local_outputs/issue6_deps;model_training/scripts'
py -3.12 model_training/scripts/03_train_experiment.py --prefix issue9
py -3.12 model_training/scripts/ablation_report.py --prefix issue9
py -3.12 model_training/scripts/verify_precision.py --baseline-only
py -3.12 model_training/scripts/train_precision.py --run issue25
py -3.12 model_training/scripts/train_precision.py --run issue25 --combo
py -3.12 model_training/scripts/score_precision.py --run issue25
py -3.12 model_training/scripts/issue25_summary.py --run issue25
py -3.12 model_training/scripts/verify_precision.py --run issue25
~~~

**B3　后续训练、空间偏置及候选对照。** 使用 A1 环境。按[分散组批](../experiments/precision_followup/README.md)、[雷暴降权](../experiments/storm_balance/README.md)、[位移和校准](../experiments/validation_motion/README.md)、[边界优化](../experiments/edge_refinement/README.md)顺序。另有独立的[降低空报实验](../experiments/far_reduction/README.md)，未替换终评版本。

~~~powershell
py -3.12 model_training/scripts/train_followup.py --run pr27_followup
py -3.12 model_training/scripts/score_followup.py --run pr27_followup
py -3.12 model_training/scripts/audit_followup.py --run pr27_followup
py -3.12 model_training/scripts/report_followup.py --run pr27_followup
py -3.12 model_training/scripts/train_storm.py --run storm_v1
py -3.12 model_training/scripts/score_storm.py --run storm_v1
py -3.12 model_training/scripts/report_storm.py --run storm_v1
py -3.12 model_training/scripts/verify_storm.py --run storm_v1
py -3.12 model_training/scripts/motion_probe.py
py -3.12 model_training/scripts/validation_calibration.py
py -3.12 model_training/scripts/report_calibration.py
py -3.12 model_training/scripts/train_edge.py
py -3.12 model_training/scripts/score_edge.py
py -3.12 model_training/scripts/train_edge_joint.py
py -3.12 model_training/scripts/score_edge_joint.py
py -3.12 model_training/scripts/edge_blend.py
py -3.12 model_training/scripts/report_edge.py
py -3.12 model_training/scripts/verify_edge.py
~~~

**B4　校准与终评历史命令。** 用 A1 环境，先核对[验证方法](../experiments/issue10/README.md)。原版本已终评。本次只读取保存结果。最后两行记录原发布流程，不能循环调参。

~~~powershell
py -3.12 model_training/scripts/issue10_validate.py
py -3.12 model_training/scripts/issue10_validate.py --verify
py -3.12 model_training/scripts/issue10_sensitivity.py
py -3.12 model_training/scripts/issue10_report.py
py -3.12 model_training/scripts/issue10_freeze.py
# py -3.12 model_training/scripts/issue10_final.py --final
# py -3.12 model_training/scripts/issue10_publish.py
~~~

**B5　原样例导出。** 用 A1 环境。以 `results/forecast_exports/index.json` 为入口。之后可按 A1–A3 生成补充材料。

~~~powershell
py -3.12 model_training/scripts/04_line_risk.py --first 2006 --size 2
py -3.12 model_training/scripts/verify_issue11.py
~~~

## 课程扩展与验收范围

|扩展要求|本次交付|仍待验收|
|---|---|---|
|1 · 三类大屏及预测分级|[三线预测与同窗实况](line_risk_brief.md)，另附 96 次连续起报的本地核对命令|三类大屏的展示、切换和回放|
|2 · 主子智能体|模型版本、有效窗口和线路排行可供接口核对|规划执行、多轮问答和报告的系统验收|
|3 · 热力图显示|核对显示参数变化时原始概率、风险和校验结果不变|正式页面的视觉效果与交互|
|4 · 基线优化|[训练过程与模型卡](model_card.md)、[单变量消融](ablation.md)、[损失对照](loss_extension.md)及[答辩讲解](defense.html)|模型部分已有本地复验记录，固定骨干的扩展结论限于该实验条件|

## 尚待确认

1. 学生包只有 CSV。缺课程方 SHA256SUMS.txt、manifest.json、load_data.py、aggregate_lightning.py、原始 NPZ 与切分索引。当前结果只证明自建 CSV v2 流程内一致。取得原包后需复核官方校验和、原脚本结果、逐格场与切分。仓库 #10 的 manifest 仅为模型冻结清单。
2. 本次不验收 Kafka/Flink 集群或 SSE 回放服务。微批水位线仅为模拟，未测集群容错、背压或在线吞吐。未接入生产数据源。大屏验收、运行截图、智能体及外部模型超出本次范围。不将 #11、#21、#34 或整门课程标为完成。
3. 只在本机保存 CSV、Parquet、特征张量、权重、校准参数和真实帧。离线汇报包仅供课程线下使用，不含清洁版数据包或真实逐帧文件。
