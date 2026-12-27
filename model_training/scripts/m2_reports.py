"""Render the three public summaries from one verified run. No event-level exports."""

from datetime import datetime, timedelta


def timestamp(frame):
    return (datetime(2026, 6, 1) + timedelta(minutes=15 * frame)).strftime("%m-%d %H:%M")


def audit(report):
    data = report["eda"]
    w = data["weather"]
    tables = report["gates"]["G2"]["actual"]
    lines = [
        "# 雷电样本审计 · CSV v2",
        "",
        "## 范围与时间分辨率",
        "",
        f"2026 年 6 月虚拟本地时间，从 {tables['first']} 至 {tables['last']}。"
        f"全月 378,741 条记录，入格 {tables['in_grid']:,} 条（{tables['rate']:.4%}）。"
        "域外点保留在明细表，聚合仅取 in_grid=1。同刻多次回击分别计数。"
        "西南角起算，行向北、列向东，格点号为 row × 71 + col。",
        "",
        "| 窗口 | 帧数 | 有雷帧格 | 全域正样本率 | 入格次数 |",
        "|---|---:|---:|---:|---:|",
    ]
    for item in data["resolutions"]:
        lines.append(
            f"| {item['minutes']} min | {item['frames']:,} | {item['active']:,} | "
            f"{item['rate']:.4%} | {item['total']:,} |"
        )
    lines += [
        "",
        "窗口按月初对齐，左闭右开。正样本率为至少一次落雷的帧格数除以（帧数 × 4,615）。"
        "逐种窗口从明细重算，再以短窗求和次数和取最大绝对电流对账。"
        "时间窗越宽，同一次雷暴的多次回击越容易合并，分母缩小，有雷比例上升。",
        "",
        "![15 分钟时序](../figures/eda/timeline.png)",
        "",
        f"最高一帧出现在 {timestamp(data['busiest_frame'])}，入格 {data['most_strokes']:,} 次。"
        "短时集中会拉高均值，相邻窗口共享同一过程，不能视为独立雷暴。",
        "",
        "![西南原点的空间分布](../figures/eda/spatial.png)",
        "",
        "热力图覆盖全月原始计数，平方根映射仅用于增强低值区对比。空白格表示本月无入格记录，不能据此划定安全区域。",
        "",
        "## 标签和任务书图 2 的参照值",
        "",
        "以 15 分钟次数场的前缀和核验 34 个头的全部 2,784 个候选起报。"
        "每个起报分母均为 4,615 格，起点指 6 月 1 日 00:00，含训练预热帧。"
        "表中均值、中位数、P95、峰值为起报间分布。",
        "",
        "| 产品及预测头 | 起点有雷格 | 起点 | 均值 | 中位数 | P95 | 峰值 | 首次峰值起报 |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, x in data["labels"].items():
        lines.append(
            f"| {name} | {x['first_cells']:,} | {x['first']:.4%} | {x['mean']:.4%} | "
            f"{x['median']:.4%} | {x['p95']:.4%} | {x['maximum']:.4%} | "
            f"{timestamp(x['peak_origin'])} |"
        )
    lines += [
        "",
        "起点的未来 1 小时和 3 小时分别对应 12 和 29 个有雷格，四舍五入复现约 0.26% 和 0.63%。"
        "3h×8 第 5 头覆盖起报后 [12, 15) 小时，首个起报覆盖当天中午的强雷暴，约 33% 与任务书一致。"
        "全月均值纳入静稳期，峰值则从所有起报中取最大，两者都不应拿起点值验收。",
        "",
        "![正样本率时序](../figures/eda/labels.png)",
        "",
        "## 缺测和边界",
        "",
        f"气象表有 {w['rows']:,} 行。全域共 {w['total']:,} 个格点小时，"
        f"其中 {w['absent']:,} 个缺整行。已有行中，气温和风速各缺 {w['missing']['temp']:,} 项，"
        f"其余三要素无行内缺值。合计缺测率 {w['overall']:.4%}。"
        "首小时覆盖仅作为海陆代理，不能辨别海洋与观测盲区。训练取上一完整小时，缺值用训练预热期均值填补并附缺测标志。",
        "",
        "![气象缺测比例](../figures/eda/weather.png)",
        "",
        "故障表仅 23 条，不能据此估计单塔跳闸概率。须避免以下三类错误。",
        "",
        "1. 随机切分会让相邻的重叠标签窗同时进入训练与验证。按时间划分并隔离完整 96 帧目标窗。",
        "2. 起报后回击或当小时未完成的气象量会泄漏未来信息。只允许截止起报前的观测。",
        "3. 把 2 km 格点风险当成单塔落雷结论会超出分辨率。线路评估按杆塔所在格聚合。",
        "",
        "本版自建八表清单通过，课程官方清单、原脚本及官方场对照仍待验。"
        "详见[质量门记录](data_quality.json)、[原数据检查](data_check.md)和[复核笔记本](../notebooks/01_eda.ipynb)。",
    ]
    return lines


def performance(report):
    m = report["machine"]
    mb = report["microbatch"]
    src = report["gates"]["G2"]["actual"]
    versions = "、".join(f"{k} {v}" for k, v in m["versions"].items())
    lines = [
        "# 列式查询、压力测试与微批复核",
        "",
        "## 同一落雷明细到 15 分钟格点场",
        "",
        f"{m['cpu']}，{m['logical_cores']} 个逻辑处理器，{m['os']}，Python {m['python']}。"
        f"依赖版本为 {versions}。",
        "",
        f"378,741 行中 372,914 行入格。gzip 文件 {src['gzip_bytes']:,} 字节，"
        f"30 个 Zstandard Parquet 分区共 {src['parquet_bytes']:,} 字节。"
        "由原始 CSV 逐字节生成 gzip，级别 6、mtime=0，解压后复核 SHA-256。"
        "复用 #6 日分区，并逐列与该压缩输入比对。",
        "",
        "各引擎线程上限为 4，按轮次轮换执行顺序。pandas 的 C 解析器和部分聚合本身可能只使用单线程。"
        "计时从读取 time、cell_id、current_ka、in_grid 开始，含筛选、分组和还原两个完整稠密场，"
        "不含启动、建视图、压缩和事后校验。使用 perf_counter，未清空操作系统缓存。",
        "",
        "| 路径 | 第 1 轮 ms | 第 2 轮 ms | 第 3 轮 ms | 中位数 ms |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, row in report["baseline"].items():
        lines.append(
            f"| {name} | " + " | ".join(f"{v:.3f}" for v in row["ms"] + [row["median_ms"]]) + " |"
        )
    best = min(report["baseline"], key=lambda k: report["baseline"][k]["median_ms"])
    lines += [
        "",
        f"本机本次中位数最低的是 {best}。相近耗时可能随文件缓存与系统负载换序，结果仅适用于上述规模和硬件。"
        "每轮都与 DuckDB 基准对比，基准另与本地重建 NPZ 逐格比较。"
        "13,291,200 个帧格的次数与 float32 最大绝对电流均为零差异。",
        "",
        "## 分区与执行计划",
        "",
        f"6 月 15 日重建 {src['replay']['rows']:,} 条完整明细，其他 29 天文件摘要未变。"
        "示例 SQL 按日及入格状态筛选负电流小于 −10 kA 的记录。"
        "DuckDB 的 JSON 计划显示扫描 1/30 个文件，扫描输出仅 cell_id 与 current_ka，"
        "两个行过滤条件进入扫描算子。HASH_GROUP_BY 在 DuckDB 内完成聚合，未将明细拉回 Python 分组。"
        "完整计划见本地 local_outputs/issue7/plan.json。",
        "",
        "## 放大压测",
        "",
        "从全部明细与复制号交叉连接，物化到独立 DuckDB 临时表。建表和聚合分别计时，各三轮中位数。"
        "聚合按原事件时间和格点归组，副本间不去重。原始次数逐格乘以倍数，峰值不变。"
        "每轮检查全部行数、入格总数和两个完整场，压测结束释放临时表。放大数据不写入任何训练目录。",
        "",
        "| 放大 | 明细行 | 入格次数 | 建表 ms | 聚合 ms | 次数差异 | 峰值差异 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for factor, item in report["stress"].items():
        lines.append(
            f"| {factor}× | {item['rows']:,} | {item['in_grid']:,} | "
            f"{item['build']['median_ms']:.3f} | {item['aggregate']['median_ms']:.3f} | "
            f"{item['count_differences']} | {item['peak_differences']} |"
        )
    lines += [
        "",
        "## 6 月 15 日微批",
        "",
        f"按事件时间排序，每个非空分钟一批。{mb['events']:,} 个入格点形成 {mb['batches']} 批。"
        "每批先用上一批的水位线判定，结束时将水位线单调推进到已见最大事件时间减 15 分钟。"
        "窗口以当地零点为锚点，每 15 分钟滚动，左闭右开。窗口结束时刻小于等于水位线时结算并释放状态。",
        "",
        f"正常流未丢弃事件。末批后、最终排空前，水位线为 {mb['watermark']}，"
        f"额外重放 {mb['late_time']} 的最早事件，原窗口已关闭，丢弃 {mb['dropped']} 条。"
        "末尾把水位线推进到次日零点，未落雷格补零。"
        f"96 个窗口共 {mb['compared']:,} 个帧格，次数与最大绝对电流对比批处理均为零差异。"
        "这是本机事件时间模拟，未验证 Kafka、Flink、网络乱序、重启恢复或生产吞吐。",
        "",
        "[复现命令与示例 SQL](lineage.md) · [逐轮计时和质量门](data_quality.json)",
    ]
    return lines


def lineage(report):
    src = report["gates"]["G1"]["actual"]
    cuts = report["gates"]["G4"]["actual"]
    cols = report["features"]["columns"]
    return [
        "# 从清洁版 CSV 到模型和大屏",
        "",
        "~~~mermaid",
        "flowchart TD",
        '  A["原始八表 · CSV v2"] --> B["自建 SHA-256、字段与外键检查"]',
        '  B --> C["落雷明细 · gzip 对照与 30 个日期分区"]',
        '  B --> D["其余七表 Parquet"]',
        '  C --> E["DuckDB points 视图"]',
        '  E --> F["15 min 次数和绝对电流峰值"]',
        '  B --> G["#6 本地 NPZ · 34 头标签"]',
        "  F -->|逐格复核| G",
        '  D --> H["气象五要素和缺测标志"]',
        '  H --> I["25 列因果特征"]',
        "  F --> I",
        '  I -->|三段首末复算| J["#6 features.npy"]',
        '  G --> K["#10 三个冻结模型"]',
        "  J --> K",
        '  D --> L["网格、杆塔、线路及历史系数"]',
        '  D --> M["故障、措施、规程查询"]',
        '  L --> N["#11 线路风险"]',
        "  K --> N",
        '  N --> O["按起报、产品和头索引的大屏 JSON"]',
        '  E --> P["独立临时库 10× / 50×，不进入模型"]',
        "~~~",
        "",
        "## 复现与按日更新",
        "",
        "在仓库根目录使用 requirements.txt 对应的项目环境。保留 02_原始数据 中的八张原始 CSV。"
        "主命令复用 local_outputs/issue6_v2。目录不存在时调用 01_data_check.py 先建输入，"
        "若已有目录不完整则停止，避免修改冻结输入。",
        "",
        "~~~powershell",
        ".\\.venv\\Scripts\\python.exe model_training/scripts/etl_parquet_duckdb.py",
        "~~~",
        "",
        "可选单日回放在完整建仓后执行。脚本只替换指定分区，核对该日与 #6 一致并校验其他 29 天字节摘要。"
        "如源数据发生修订，自建清单校验会阻止混入其他版本，应先重新审计并独立建版。",
        "",
        "~~~powershell",
        ".\\.venv\\Scripts\\python.exe model_training/scripts/etl_parquet_duckdb.py --day 2026-06-15",
        "~~~",
        "",
        "本地 DuckDB 文件为 model_training/local_outputs/issue7/lightning.duckdb。"
        "视图指向本机绝对路径，迁移目录后重新运行主命令。以下四个查询可在该库中执行。",
        "",
        "~~~sql",
        "SELECT date, count(*) FROM points WHERE date = DATE '2026-06-15'",
        "  AND time >= TIMESTAMP '2026-06-15 12:00' AND time < TIMESTAMP '2026-06-15 13:00' GROUP BY date;",
        "SELECT count(*) FROM points WHERE in_grid=1 AND cell_id=71;",
        "SELECT date, count(*) FROM line_events WHERE line_id='FDR-05' GROUP BY date ORDER BY date;",
        "SELECT cell_id, count(*), max(abs(current_ka)) FROM points",
        "  WHERE date=DATE '2026-06-15' AND in_grid=1 AND current_ka < -10 GROUP BY cell_id;",
        "~~~",
        "",
        "line_events 先将同一线路内的杆塔格点去重，按格点关联落雷。跨线路走廊可以重叠，不能直接求和当作全域次数。"
        "线路打分另按全部杆塔计权。同库保留 grid_2km、lines、towers、faults、measures_library、"
        "regulations_index 和 weather_1h_2km 视图。故障、措施和规程不进入预测特征。",
        "",
        "## 时间纪律与版本",
        "",
        f"原始段按任务书数量顺序切为 2,006、429、431 帧，末 {cuts['unassigned_frames']} 帧未分配。"
        "候选起报为 [0,2784)。预热 24 帧，完整 96 帧标签必须在同一段内。"
        "训练、验证、测试有效起报为 [24,1911)、[2006,2340)、[2435,2771)。"
        "不随机打散，不使用未来观测。原包切分索引仍待官方验证。",
        "",
        f"训练特征实际来自 #6。这里在 {report['features']['origins']} 截断未来输入，"
        "从 Parquet 复算全部 25 列并与原张量逐格比较，差异为零。下游链接仅描述既有交付，主命令不训练或执行测试集推理。",
        "",
        "| 列 | 字段 | 来源 | 时间范围 |",
        "|---:|---|---|---|",
        *[f"| {x['index']} | {x['name']} | {x['source']} | {x['window']} |" for x in cols],
        "",
        f"- 本地重建场 SHA-256 为 `{src['issue6']['lightning_grid_15min.npz']}`。",
        f"- 特征张量 SHA-256 为 `{src['issue6']['features.npy']}`。",
        f"- #10 冻结标识为 `{report['freeze_id']}`。",
        "- #11 的 04_line_risk.py 输出 results/forecast_exports/index.json，按需读取 frame、sidecar 和 verification。"
        "详见[真实预测交接](line_risk_brief.md)。",
        "",
        "[质量记录](data_quality.json)保存各脚本 LF 文本摘要、输入与分区 SHA-256、运行环境、计时和质量门。"
        "raw 记录本地文件原始字节摘要。csv_manifest 使用 Git LF 字节，若 Windows 检出为 CRLF，仅统一换行符再逐表比较。"
        "机器负载、依赖版本、字体或 Parquet 编码变化可影响耗时和文件字节。跨环境应另核对行数、聚合场及标签。"
        "官方清单、原脚本和官方场未随 CSV 提供，当前通过仅限自建清单口径。"
        "若失败请检查本地 local_outputs/issue7/last_failure.json，已发布的成功记录不代表本次失败运行。",
    ]


def write_reports(report, folder):
    for name, render in (
        ("data_audit", audit),
        ("bigdata_perf", performance),
        ("lineage", lineage),
    ):
        text = "\n".join(render(report)) + "\n"
        (folder / f"{name}.md").write_text(text, encoding="utf8", newline="\n")
