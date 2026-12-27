# 三线预测帧与线路风险交付 · Issue #11

三个模型均沿用 [#10 冻结清单](../experiments/issue10/frozen/manifest.json)。已导出验证段前两个连续起报的所有 34 个头，共 68 份真实预测。两个起报为北京时间 2026-06-21 21:30 和 21:45。每个头都能独立读取 65×71 未平滑的校准概率、条件次数和条件峰值电流、线路排行，以及分开存放的同窗实况。

这两帧适合核对接口。它们处于静稳期，三个产品的空报率都超过 96%。[完整验证段的敏感性分析](line_risk_sensitivity.md)显示线路分数均低于 0.20。线路全部为蓝色，不能据此判定没有雷电。

## 红橙告警教学诊断

在完整验证段按起报、预测头、线路统计，三线合计 113,560 次评测。红色和橙色均未触发，命中率无定义。不能据此推断线路安全或将格点结果解释为单塔定位。[同窗命中规则与逐线统计](line_hits.md)仅供教学诊断。

合成边界测试覆盖红 / 橙命中与未命中、无告警返回 null、同格多塔与重复回击只计一次，以及有效窗左闭右开边界。测试入口为 `python -m pytest -q model_training/tests/test_issue11.py model_training/tests/test_line_hits.py`。合成样例不参与上述真实验证段统计。

## 如何读结果

数据版本为 `csv-v2-202606`，输入特征为 issue6-v2。只对验证起报 [2006, 2340) 做离线推理，使用原模型的四个历史快照、特征掩码和训练期标准化参数。1h×24 及 3h×8 使用 Platt，1h&3h 使用训练末空间偏置和保序回归。逐头使用验证集最大 CSI 对应阈值，沿用 #10 的 float32 比较精度。不重新训练、拟合或调整阈值，没有再次执行测试集推理。

| 产品 | 导出份数 | TP | FP | FN | POD | FAR | CSI |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1h×24 | 48 | 67 | 5,807 | 299 | 18.31% | 98.86% | 1.09% |
| 3h×8 | 16 | 67 | 1,972 | 291 | 18.72% | 96.71% | 2.88% |
| 1h&3h | 4 | 1 | 43 | 50 | 1.96% | 97.73% | 1.06% |

表内先合并两次起报、全部对应预测头的格点混淆矩阵，再计算比率。它与 [#10 终评报告](eval_report.md) 的完整测试段逐头等权平均口径不同。每帧另存逐头结果，分母为零记 null。验证段共 334 次起报，实际 52,407,940 个格点预测与原推理程序逐值一致，逐头 TP、FP、FN、TN、POD、FAR、CSI 与 [metrics.json](metrics.json) 的 validation 记录均相同。仅凭这两帧无法评价泛化能力。

### 条件次数和强度

冻结的 Swin-MoE 多任务模型已经在有雷格点上使用 Smooth L1 拟合 log1p 次数及最大绝对电流。通过 expm1 还原连续预测，保留小数。条件为该格在该头的有效窗口内有雷。条件次数不能直接当作无条件事件总数，强度也不预测极性。实况点另存带符号电流。

分级是本次联调用的显示约定，课程未给出次数、强度的硬性边界。等级为 1–4，区间左闭右开，最后一档含上界。概率分级与 §5.2 的数值边界一致。格点命中仍使用冻结阈值。

| 场 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| 发生概率 | < 0.20 | [0.20, 0.35) | [0.35, 0.50) | ≥ 0.50 |
| 条件次数，次 | < 2 | [2, 5) | [5, 10) | ≥ 10 |
| 条件最大绝对电流，kA | < 10 | [10, 30) | [30, 60) | ≥ 60 |

验证时从原始 CSV 的域内点按 15 min、格点独立重建次数和最大绝对电流，与原始格点归档逐项核对。窗口内取次数之和、绝对电流最大值，次数大于零即为有雷，再与打包标签对账。仅在实况有雷的格点计算下表，样本按起报、头、格点汇合，重叠时窗可重复覆盖同一事件。

| 产品 | 有雷格点样本 | 次数 MAE，次 | 次数同档率 | 强度 MAE，kA | 强度同档率 |
|---|---:|---:|---:|---:|---:|
| 1h×24 | 142,824 | 0.4730 | 86.68% | 6.1624 | 71.35% |
| 3h×8 | 136,850 | 0.6975 | 78.60% | 7.0704 | 60.28% |
| 1h&3h | 22,111 | 0.4173 | 86.27% | 6.3576 | 66.26% |

同档率受分级宽度和样本分布影响。校准器使用同一验证段拟合，以上为离线复核结果。

## 本地交付与接口

正式索引位于仓库根目录的 `results/forecast_exports/index.json`。按带时区起报时间、产品、从 1 开始的头号取唯一条目。1h_24 的第 k 头取 [k−1, k) 小时，3h_8 取 [3(k−1), 3k) 小时，1h_3h 两头分别取 [0, 1)、[0, 3) 小时。字段 stage=frozen 表示使用冻结模型，样本来源为验证段。西南原点从零起算，cell_id = row × 71 + col。

| 文件 | 读取方式 |
|---|---|
| index.json | 采用 m6-index-1，先定位 stem、identity 和 sidecar_sha256。只认索引，不扫描目录猜测帧。 |
| &lt;stem&gt;.frame.json | 共享 Schema 1.0.0，is_mock=false，包含校准后未平滑网格。旧的三级线路字段及实况列表留空。 |
| &lt;stem&gt;.sidecar.json | 同一 identity、全量四级风险 risks、conditional_count、conditional_peak_ka。模型版本来自冻结清单，校准及阈值来源包含对应摘要。 |
| &lt;stem&gt;.verification.json | 逐格 grades、分级下界、逐帧 metrics、同窗 lightning_points、actual_count 和 actual_peak_ka。仅用于事后对照，禁止输入模型。 |
| validation-&lt;索引 SHA-256&gt;.json | 完整验证段逐头校验、条件误差和线路敏感性汇总。 |

加载时先检查时间、产品、头、窗口、模型、校准和文件摘要。查询未覆盖时间、缺少同窗预测或校验失败时，消费端应清空旧图层并提示“该时段预测不可用”。缺项不得补零、使用未来实况代填或回退到 mock。只按需取一帧，完整导出和原始数据均不进 Git。

## 复现

在仓库根目录使用 #10 相同的 Python 3.12、CUDA、权重、特征归档和校准参数。默认导出两个起报，支持验证段内连续 2–96 个起报。每次先核验完整验证段，全部通过后再切换索引。新命令报错时不能用上次发布的切片代替本次数据。

~~~powershell
$env:PYTHONPATH = 'model_training/local_outputs/issue8_cuda;model_training/local_outputs/issue6_deps;model_training/scripts'
$env:PYTHONUTF8 = '1'
py -3.12 model_training/scripts/04_line_risk.py --first 2006 --size 2
py -3.12 model_training/scripts/verify_issue11.py
py -3.12 -m unittest discover -s model_training/tests
~~~

### 消费端核对

[PR #30](https://github.com/Tsuki-CARAT/LeiDian-EnergyInformationSystem/pull/30) 的 36c58b0 使用 dashboard、query_grid_probability 和 rank_risk_lines。独立运行其 verify_issue20 --require-frozen 通过。再用 [PR #16](https://github.com/Tsuki-CARAT/LeiDian-EnergyInformationSystem/pull/16) 的 8c1fae5 对每个真实帧执行 course.ts 的 adapt 和 CourseMap.vue 的 smooth。该版本不存在任务中提到的 build_dashboard_data.py。

68 份预测全部按同一产品、起报、头和版本核对。包括适配后的全部格点、峰值 cell_id 对应工具返回的概率及两个条件预测、完整线路排行。将显示阈值、平滑 σ、透明度分别设为 (0.05, 0, 1)、(0.35, 1.2, 0.9)、(0.95, 3, 0.2)，每次都从未平滑网格复算混淆矩阵、线路分数、等级和暴露数，结果一致。

在项目虚拟环境中用 FastAPI TestClient 调用 GET /api/forecast，逐份检查 HTTP 200 和 Cache-Control 为 no-store。两个未导出的相邻时刻 21:15、22:00 均返回错误状态和中文不可用提示，响应未携带旧概率场。

以下可选核验使用 Node.js 24、按根目录 requirements.txt 创建的 .venv 和两个 PR 的本地快照。仅提取联调需要的文件，不合并其他开发分支。

~~~powershell
$d = 'model_training/local_outputs/issue11_clients'
New-Item -ItemType Directory -Force -Path $d | Out-Null
git fetch origin +refs/pull/30/head:refs/remotes/origin/pr30 +refs/pull/16/head:refs/remotes/origin/pr16
git archive --format=zip --output="$d/agent.zip" 36c58b0 agent scripts realtime docs model_training/csv_v2_sha256.json model_training/schemas model_training/mock
git archive --format=zip --output="$d/view.zip" 8c1fae5 dashboard/src model_training/mock
Expand-Archive -LiteralPath "$d/agent.zip" -DestinationPath "$d/pr30" -Force
Expand-Archive -LiteralPath "$d/view.zip" -DestinationPath "$d/pr16" -Force
$env:PYTHONPATH = 'model_training/local_outputs/issue8_cuda;model_training/scripts'
.\.venv\Scripts\python.exe model_training/scripts/verify_issue11.py --clients $d
.\.venv\Scripts\python.exe -m pytest -q tests model_training/tests
~~~

**仍待页面联调。** 本次验证覆盖数据接口、大屏适配函数和显示参数隔离。PR #16 页面仍使用模拟源。正式页面须按当前产品、头、起报从接口取数，从 rank 取四级风险，按 stem 关联同窗实况与分级。还需在浏览器验收热力图、时间切换、分级展示以及缺帧清空。当前联调没有验证实际电网运行效果。
