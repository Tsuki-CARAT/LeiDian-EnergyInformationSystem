# Issue #22 · 五段式预警报告与 AQ1–AQ9 验收

本 Issue 负责在 #17–#21 已有工具、预测、历史观测和回放上下文上完成报告层。真实预测使用本地 LIGHTNING_FORECAST_DIR，报告不写入仓库，复现轨迹只保存在被 .gitignore 忽略的 results 目录。

## 完成范围

- local 模式的 get_data_capabilities 会根据已核验预测索引注册 build_report。
- build_report 使用同一产品、预测头和起报时刻，依次组合格点概率、线路排行、起报前一小时实况、可用线路研判和措施库。
- 每条证据保留工具名、参数、来源和统一响应。报告正文固定为五段，数字和排行由已核验证据重建。
- local 模式报告不调用模拟 FrameProvider。预测字段来自冻结导出，观测字段来自本地 CSV，措施来自本地措施库。
- 能力核对先于报告工具。缺预测、缺措施库、起报前观测不足、版本或证据不一致时停止或明确说明。

## 本地复现

在仓库根目录设置：

~~~powershell
$env:LIGHTNING_DATA_SOURCE = "local"
$env:LIGHTNING_AGENT_PLANNER = "rule"
$env:LIGHTNING_FORECAST_DIR = "results/forecast_exports"
.\.venv\Scripts\python.exe -m scripts.verify_issue20 --require-frozen
.\.venv\Scripts\python.exe -m scripts.verify_issue22
~~~

verify_issue22 选择索引中双头第 2 头的连续起报，运行任务书 AQ1–AQ9。它会在 results/issue22-review/ 生成 agent_eval.md、agent_trace.json 和 risk_report.md，这些文件包含本地数据结果，禁止提交或上传。

## AQ6 报告结构

报告由结构化证据重建，固定包含：

1. 概况，记录起报、产品、有效窗口、模型与校准信息、数据版本和网格口径。
2. 风险研判，引用全域概率、线路等级分布和起报前一小时实况。
3. 重点线路，逐线路列出风险分、等级和暴露杆塔 / 总杆塔数。
4. 措施建议，引用 measure_id、citation 和规程关联。
5. 说明，列出 2 km 格点边界、教学用途和证据到来源的映射。

报告验证器会拒绝以下情况：

- 格点、排行和线路证据的预测版本或有效窗口不一致。
- 重点线路表与结构化排行不一致。
- 摘要、证据编号、来源映射或措施引用缺失。
- 预测证据被替换为模拟数据，或者报告内部出现未经工具核验的数字。

## 验收边界

- 本 Issue 只验证本地 RulePlanner。没有外部模型密钥时，不宣称 OpenAI 规划器已通过。
- 真实预测帧、观测 CSV、报告输出和运行轨迹只保存在本地忽略目录。
- Kafka/Flink、水位线、迟到、checkpoint、分区和背压不属于本地报告验收。
- 2 km 格点不能定位单塔，也不能作为带电作业或生产决策依据。
