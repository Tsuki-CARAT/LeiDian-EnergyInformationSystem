"""Offline one-page patrol brief. Validate the isolated full-day export first."""

import html
import json
from collections import Counter
from pathlib import Path

import verify_issue11 as audit

ROOT = Path(__file__).resolve().parents[2]
DAY = "2026-06-23"
FOLDER = ROOT / "results/forecast_history" / DAY


def run():
    old = audit.OUT
    try:
        audit.OUT = FOLDER
        audit.verify()
    finally:
        audit.OUT = old
    catalog = json.loads((FOLDER / "index.json").read_bytes())["entries"]
    audit.require(
        len(catalog) == 96 * 34
        and all(x["identity"]["frame_time"].startswith(DAY) for x in catalog),
        "全天导出不全",
    )
    forecasts = []
    levels = Counter()
    for entry in catalog:
        meta = entry["identity"]
        if meta["product"] != "1h_3h" or meta["head"] != 2:
            continue
        side = audit.read(FOLDER / (entry["stem"] + ".sidecar.json"), entry["sidecar_sha256"])
        ranking = side["risks"]
        levels.update(r["risk_level"] for r in ranking)
        forecasts.append((ranking[0]["risk_score"], meta, ranking, entry["stem"]))
    audit.require(len(forecasts) == 96, "缺少三小时预报")
    _, meta, rank, stem = sorted(forecasts, key=lambda x: (-x[0], x[1]["frame_time"]))[0]
    window = (
        meta["valid_start"][:16].replace("T", " ")
        + " 至 "
        + meta["valid_end"][:16].replace("T", " ")
    )
    obs = audit.read(FOLDER / (stem + ".verification.json"))
    affected = sum(v > 0 for row in obs["actual_count"] for v in row)
    top = "、".join(html.escape(row["line_id"]) for row in rank[:3])
    exposure = sum(row["exposed_towers"] for row in rank)
    table = ""
    for i, r in enumerate(rank, 1):
        table += f"""<tr><td>{i}</td><td>{html.escape(r["line_id"])}</td><td>{r["tower_count"]}</td>
        <td>{r["tower_prob_mean"]:.2%}</td><td>{r["risk_score"]:.5f}</td><td>{r["risk_level"]}</td><td>{r["exposed_towers"]}</td></tr>"""
    counts = "　".join(f"{name} {levels[name]}" for name in "红橙黄蓝")
    text = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>线路巡检教学简报</title>
<style>
@page{{size:A4;margin:14mm}}body{{max-width:850px;margin:2em auto;padding:0 1em;font:16px/1.6 "Microsoft YaHei",sans-serif;color:#18364a}}
header{{border-top:6px solid #06716b;padding-top:14px;color:#06716b;font-weight:bold}}
h1{{margin:.18em 0;font-size:1.85em}}h2{{font-size:1.15em;margin:1.2em 0 .3em}}
aside{{border-left:5px solid #06716b;background:#edf6f5;padding:1em;margin:1em 0}}p{{margin:.4em 0}}
table{{width:100%;font-size:.92em;text-align:right;border-collapse:collapse;font-variant-numeric:tabular-nums}}
th,td{{padding:5px;border-bottom:1px solid #dbe6e9}}th{{background:#123d50;color:white}}
td:nth-child(2),th:nth-child(2){{text-align:left}}footer{{margin-top:1em;color:#425e71;font-size:.83em}}
@media print{{body{{font-size:10.5pt;padding:0;margin:0}}th{{color:#123d50;background:white}}}}
</style><body><header>历史回放　/　线路风险教学简报　·　{DAY}</header>
<h1>未来 3 小时线路走廊巡检排序</h1>
<p>有效时段　{window}（虚拟北京时间，右端不含）</p>
<aside><b>建议优先巡检或值守　{top}</b><br>
这些线路在本次起报的相对风险排序较高。共有 {exposure} 基杆塔所在格的预报概率达到 0.35。排序仅供课堂推演，不能定位单塔或估算跳闸概率。</aside>
<table><thead><tr><th>顺位</th><th>线路代号</th><th>杆塔数</th><th>所在格均值</th><th>风险分</th><th>等级</th><th>暴露数</th></tr></thead><tbody>{table}</tbody></table>
<h2>这一次起报是怎样选出的</h2>
<p>在短临双头模型 96 个起报中，选全线路最高风险分最大的一次，若相同取最早时刻。仅按模型分数选例，没有用事后落雷挑选。全天线路评次按等级计为 {counts}。相邻窗口有重叠。</p>
<h2>同窗事后核对</h2>
<p>上述 3 小时内，全域共 {len(obs["lightning_points"]):,} 次入格回击，涉及 {affected:,} 个有雷格。全域实况与线路风险的统计对象不同，蓝色也可能出现落雷。实况仅作事后核验。</p>
<p>每基杆塔取 2 km 格点的原始校准概率。线路分为全塔均值 × 电压 / 10 kV ×（1 + 0.04 × 历史故障次数，上限按 5 次计）。黄、橙、红下限依次为 0.20、0.35、0.50。</p>
<footer>某地区电网 10 kV 线路脱敏样本（2026）　·　CSV v2 验证段　·　{html.escape(meta["model_version"])}<br>本地帧号　{html.escape(stem)}　·　以验证期拟合保序回归，未作独立业务验收。</footer></body></html>"""
    (ROOT / "results/line_brief.html").write_text(text, encoding="utf8")
    print(window, counts, affected, "个有雷格")


if __name__ == "__main__":
    try:
        run()
    except (OSError, KeyError, TypeError, IndexError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"简报未生成，请检查完整验证日及冻结版本。{exc}") from exc
