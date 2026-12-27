# 从清洁版 CSV 到模型和大屏

~~~mermaid
flowchart TD
  A["原始八表 · CSV v2"] --> B["自建 SHA-256、字段与外键检查"]
  B --> C["落雷明细 · gzip 对照与 30 个日期分区"]
  B --> D["其余七表 Parquet"]
  C --> E["DuckDB points 视图"]
  E --> F["15 min 次数和绝对电流峰值"]
  B --> G["#6 本地 NPZ · 34 头标签"]
  F -->|逐格复核| G
  D --> H["气象五要素和缺测标志"]
  H --> I["25 列因果特征"]
  F --> I
  I -->|三段首末复算| J["#6 features.npy"]
  G --> K["#10 三个冻结模型"]
  J --> K
  D --> L["网格、杆塔、线路及历史系数"]
  D --> M["故障、措施、规程查询"]
  L --> N["#11 线路风险"]
  K --> N
  N --> O["按起报、产品和头索引的大屏 JSON"]
  E --> P["独立临时库 10× / 50×，不进入模型"]
~~~

## 复现与按日更新

在仓库根目录使用 requirements.txt 对应的项目环境。保留 02_原始数据 中的八张原始 CSV。主命令复用 local_outputs/issue6_v2。目录不存在时调用 01_data_check.py 先建输入，若已有目录不完整则停止，避免修改冻结输入。

~~~powershell
.\.venv\Scripts\python.exe model_training/scripts/etl_parquet_duckdb.py
~~~

可选单日回放在完整建仓后执行。脚本只替换指定分区，核对该日与 #6 一致并校验其他 29 天字节摘要。如源数据发生修订，自建清单校验会阻止混入其他版本，应先重新审计并独立建版。

~~~powershell
.\.venv\Scripts\python.exe model_training/scripts/etl_parquet_duckdb.py --day 2026-06-15
~~~

本地 DuckDB 文件为 model_training/local_outputs/issue7/lightning.duckdb。视图指向本机绝对路径，迁移目录后重新运行主命令。以下四个查询可在该库中执行。

~~~sql
SELECT date, count(*) FROM points WHERE date = DATE '2026-06-15'
  AND time >= TIMESTAMP '2026-06-15 12:00' AND time < TIMESTAMP '2026-06-15 13:00' GROUP BY date;
SELECT count(*) FROM points WHERE in_grid=1 AND cell_id=71;
SELECT date, count(*) FROM line_events WHERE line_id='FDR-05' GROUP BY date ORDER BY date;
SELECT cell_id, count(*), max(abs(current_ka)) FROM points
  WHERE date=DATE '2026-06-15' AND in_grid=1 AND current_ka < -10 GROUP BY cell_id;
~~~

line_events 先将同一线路内的杆塔格点去重，按格点关联落雷。跨线路走廊可以重叠，不能直接求和当作全域次数。线路打分另按全部杆塔计权。同库保留 grid_2km、lines、towers、faults、measures_library、regulations_index 和 weather_1h_2km 视图。故障、措施和规程不进入预测特征。

## 时间纪律与版本

原始段按任务书数量顺序切为 2,006、429、431 帧，末 14 帧未分配。候选起报为 [0,2784)。预热 24 帧，完整 96 帧标签必须在同一段内。训练、验证、测试有效起报为 [24,1911)、[2006,2340)、[2435,2771)。不随机打散，不使用未来观测。原包切分索引仍待官方验证。

训练特征实际来自 #6。这里在 [24, 1910, 2006, 2339, 2435, 2770] 截断未来输入，从 Parquet 复算全部 25 列并与原张量逐格比较，差异为零。下游链接仅描述既有交付，主命令不训练或执行测试集推理。

| 列 | 字段 | 来源 | 时间范围 |
|---:|---|---|---|
| 0 | count_15m | L | [t-1,t) |
| 1 | count_60m | L | [t-4,t) |
| 2 | count_180m | L | [t-12,t) |
| 3 | count_360m | L | [t-24,t) |
| 4 | max_abs_ka | max_abs_current_ka | [t-1,t) |
| 5 | box3 | L 3×3 | [t-4,t) |
| 6 | box5 | L 5×5 | [t-4,t) |
| 7 | disk10km | L 欧氏距离≤5格 | [t-4,t) |
| 8 | active_share | L>0 格数/4615 | [t-1,t) |
| 9 | precip | weather_1h_2km | 上一个完整小时 |
| 10 | temp | weather_1h_2km | 上一个完整小时 |
| 11 | rh | weather_1h_2km | 上一个完整小时 |
| 12 | press | weather_1h_2km | 上一个完整小时 |
| 13 | ws | weather_1h_2km | 上一个完整小时 |
| 14 | precip_missing | precip | 上一个完整小时，缺测为1 |
| 15 | temp_missing | temp | 上一个完整小时，缺测为1 |
| 16 | rh_missing | rh | 上一个完整小时，缺测为1 |
| 17 | press_missing | press | 上一个完整小时，缺测为1 |
| 18 | ws_missing | ws | 上一个完整小时，缺测为1 |
| 19 | land_proxy | 首小时气象任一要素有值 | 首小时结束后固定 |
| 20 | row_norm | row/64 向北 | 静态 |
| 21 | col_norm | col/70 向东 | 静态 |
| 22 | center_km | 2×格点至(32,35)的欧氏距离 | 静态 |
| 23 | day_sin | sin(2π×日内帧/96) | 起报日历 |
| 24 | day_cos | cos(2π×日内帧/96) | 起报日历 |

- 本地重建场 SHA-256 为 `989e98722cda708e0c70e8d8df34a382fb3f7502e78f7da0acc354d42498969c`。
- 特征张量 SHA-256 为 `5db6991085c92f04b6df908251b1fd55359af5629dbc4c276769a99277492128`。
- #10 冻结标识为 `00ba739b0e51ef756f8010eb85082fa6dfe7f3f9105c09941d524d2a80212acc`。
- #11 的 04_line_risk.py 输出 results/forecast_exports/index.json，按需读取 frame、sidecar 和 verification。详见[真实预测交接](line_risk_brief.md)。

[质量记录](data_quality.json)保存各脚本 LF 文本摘要、输入与分区 SHA-256、运行环境、计时和质量门。raw 记录本地文件原始字节摘要。csv_manifest 使用 Git LF 字节，若 Windows 检出为 CRLF，仅统一换行符再逐表比较。机器负载、依赖版本、字体或 Parquet 编码变化可影响耗时和文件字节。跨环境应另核对行数、聚合场及标签。官方清单、原脚本和官方场未随 CSV 提供，当前通过仅限自建清单口径。若失败请检查本地 local_outputs/issue7/last_failure.json，已发布的成功记录不代表本次失败运行。
