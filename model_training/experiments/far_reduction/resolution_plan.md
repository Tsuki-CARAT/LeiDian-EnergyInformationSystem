# 阈值分辨率复核（探索）

原 0.01 扫描未产生通过全部条件的替代模型。由于步长可能让满足下限的最近一个点比原始命中数多很多，另比较同一训练结果的 .001 网格（#10 已做过同类诊断）。对照也使用相同步长，并列取低。逐头按原主模型在细网格的最大 CSI 点确定 TP 下限，另计算达到下限所需的最少 FP（阈值取可达的最高点）和对应 FAR、POD。该诊断不替换任务书最大 CSI 主结果。前段选最大 CSI，后段不调阈值。绝不使用测试集。

复核 1h×24 的 joint_lightning、joint_pool 与 history_rank，3h×8 的 history_rank、history_long 与 PR #28 旧融合，短临双头的 history_recent 与 history_long。另探索把每条线的两个分支按概率 1:1 等权结合。1h×24 使用 joint_pool 和 history_rank，3h×8 使用旧融合和 history_long，短临使用 history_recent 和 history_long。并不交叉混用产品线或种子。保留所有方案。要求双种子各自最大 CSI 不降、共同检出下限 FP 和 FAR 下降，同时单列前后段检出和误报，保持原预案的跨段门槛。因已查看初步分析，全部为补充诊断。
