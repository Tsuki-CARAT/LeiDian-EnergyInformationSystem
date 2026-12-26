# 模型训练模块前期交付

本目录对应 GitHub Issue #2，提供源数据审计、落雷 15 min 格点聚合、任务书标签构造、时间防泄漏切分、34 个独立头训练入口、概率帧 Schema 与 mock 示例。

## 固定口径

- 网格 65×71，共 4,615 格，2 km 分辨率。
- 时间为虚拟 2026-06，全月 2,880 个 15 min 帧。
- `cell_id = row * 71 + col`，row 自南向北，col 自西向东。
- `coordinate_origin = bottom_left_zero_based`，`probability_grid[0][0]` 对应西南角。大屏若以左上角为原点且屏幕行号向下递增，绘制北朝上的地图时使用 `screen_row = 64 - row`，列号不变。接口保留原始行序。
- 1h×24 为 24 个每头 4 帧标签，3h×8 为 8 个每头 12 帧标签，1h&3h 为 0–1 h 与 0–3 h 两个头。
- 标签以起报帧 t 为公式起点，最大跨度 96 帧，因此全月可构造 2,784 个起报帧。

## 本地数据与安全

本仓库已有的原始 CSV 按用户确认保留，文件内容不作修改。本次交付不新增或改动原始 CSV。真实数据衍生帧、标签包、特征张量和模型权重输出到 `model_training/local_outputs/`，该目录由本目录的 `.gitignore` 忽略，不纳入本次提交。

任务书要求 Python 3.10+。当前环境 `python --version` 检查结果为 Python 3.13.12，满足版本要求。单元测试在该环境下通过。

## 审计与标签重建

```powershell
python model_training/scripts/audit_source_data.py --data-dir "02_原始数据" --output "model_training/local_outputs/source_audit.json"
python model_training/scripts/build_lightning_products.py --lightning-csv "02_原始数据/lightning_points_202606.csv" --output-npz "model_training/local_outputs/lightning_grid_15min.npz"
python -m unittest discover -s model_training/tests -v
```

审计报告仅保存汇总统计。标签脚本将 `in_grid=1` 的落雷记录按事件时间向下对齐到 15 min 帧，输出次数场、每格最大绝对电流和 bit-packed 标签。manifest 记录数据 SHA-256、输入行数、聚合总数、帧数、标签头形状与各头正样本率。

任务书 split 数为 train 2,006、validation 429、test 431，合计 2,866，比全月少 14 帧。`taskbook_split.py` 明确记录这一差异，并给出整段 96 帧目标窗口不跨 split 边界的起报范围。最终报告应说明采用的边界和有效样本数。

## 34 头训练入口

`train_heads.py` 独立拟合 24 + 8 + 2 个 SGD 逻辑回归基线。它接收形状为 `(2784, 65, 71, F)` 或 `(2784, 4615, F)` 的本地特征 NPY，并读取上述标签 NPZ。特征张量尚未由本次前期任务生成，所以训练入口只完成了编译与参数入口检查，尚未拟合真实模型。

训练脚本默认随机种子为 2026，也可通过 `--seed` 指定。脚本按安全时间范围运行，标准化只在训练段拟合，类别权重只由训练标签计算，阈值在验证段按 CSI 选择，测试段只进行最终评估。训练结果、模型权重都必须保存到仓库外或已忽略的本地输出目录。

## 数据契约

- `schemas/probability_frame.schema.json` 定义大屏和智能体共用字段。
- `mock/probability_frame.mock.json` 是明确标记 `is_mock: true` 的合成 65×71 概率帧。
- `scripts/validate_csv.py` 可查看字段、缺测率、时间范围、重复主键、外键及导出符合口径的完整概率帧。

## 文件说明

- `scripts/audit_source_data.py` 核对 8 个 CSV 的行数、字段缺失、主外键和 cell_id 公式。
- `scripts/build_lightning_products.py` 按任务书公式重建落雷次数场和 34 个标签头。
- `scripts/train_heads.py` 提供按头训练、验证选阈值和测试评估入口。
- `scripts/train_baseline.py` 是早期单标签通用演示，不作为本项目的 34 头训练入口。
- `tests/` 包含网格、Schema 样例、CSV 校验、标签公式和时间切分测试。
