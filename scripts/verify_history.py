"""Verify outbound historical SSE without a server port, agent calls or a browser."""

import csv
import json
import os
from datetime import datetime
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from realtime.history import BASE, CSV, STEP, ZONE
from realtime.replay_gateway import app


def require(test, message):
    if not test:
        raise ValueError(message)


def reference(path, day):
    # Independent Python CSV pass. Gateway selects with DuckDB.
    records = [[] for _ in range(96)]
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if not row["time"].startswith(day) or row["in_grid"] != "1":
                continue
            t = datetime.fromisoformat(row["time"]).replace(tzinfo=ZONE)
            records[4 * t.hour + t.minute // 15].append(
                (t, int(row["cell_id"]), float(row["current_ka"]), row["stroke_type"])
            )
    return records


def check(client, day, product, head, truth, archive):
    resp = client.get(
        "/api/replay", params=dict(day=day, product=product, head=head, speed=100, start=0, loop=0)
    )
    require(
        resp.status_code == 200 and "no-store" in resp.headers["cache-control"], "回放接口不可用"
    )
    events = [json.loads(s[6:]) for s in resp.text.splitlines() if s.startswith("data: ")]
    require(
        len(events) == 97
        and events[-1]["status"] == "ended"
        and all(events[-1][k] is None for k in ("observation", "frame", "forecast")),
        "结束状态错误",
    )
    midnight = datetime.fromisoformat(day).replace(tzinfo=ZONE)
    base = (midnight.day - 1) * 96
    available = []
    counts = archive["lightning_count"][base : base + 96].reshape(96, -1)
    peaks = archive["max_abs_current_ka"][base : base + 96].reshape(96, -1)
    ids = set()
    polarity = [0, 0, 0]
    for i, e in enumerate(events[:-1]):
        stamp = midnight + i * STEP
        require(
            e["frame_time"] == stamp.isoformat()
            and e["frame_index"] == i
            and not e["is_mock"]
            and e["window_end"] == (stamp + STEP).isoformat()
            and e["progress"] == (i + 1) / 96
            and datetime.fromisoformat(e["replay_ts"]).tzinfo is not None,
            "时间或进度错位",
        )
        obs = e["observation"]
        actual = []
        cells = {}
        for x in obs["points"]:
            require(
                x["event_id"] not in ids and x["cell_id"] == 71 * x["row"] + x["col"],
                "重复事件或坐标错误",
            )
            ids.add(x["event_id"])
            c = x["cell_id"]
            ka = x["current_ka"]
            actual.append((datetime.fromisoformat(x["event_time"]), c, ka, x["stroke_type"]))
            val = cells.setdefault(
                str(c), dict(count=0, positive=0, negative=0, zero=0, max_abs_ka=0)
            )
            pos = 0 if ka > 0 else 1 if ka < 0 else 2
            val[("positive", "negative", "zero")[pos]] += 1
            polarity[pos] += 1
            val["count"] += 1
            val["max_abs_ka"] = max(val["max_abs_ka"], abs(ka))
        require(sorted(actual) == sorted(truth[i]) and cells == obs["cells"], "事件或极性不一致")
        require(set(map(int, cells)) == set(np.flatnonzero(counts[i])), "非空格不一致")
        for k, v in cells.items():
            require(
                counts[i, int(k)] == v["count"] and peaks[i, int(k)] == np.float32(v["max_abs_ka"]),
                "离线场不一致",
            )
        if e["frame"] is None:
            require(e["forecast"] is None and "不可用" in e["forecast_status"], "缺预测未清空")
        else:
            m = e["forecast"]["meta"]
            require(
                (m["frame_time"], m["product"], m["head"]) == (stamp.isoformat(), product, head)
                and not e["frame"]["is_mock"],
                "预测未对齐",
            )
            available.append(i)
    return dict(
        day=day,
        product=product,
        head=head,
        events=len(ids),
        polarity=polarity,
        aligned=available,
        missing=96 - len(available),
        windows=96,
        end=True,
        first_replay=events[0]["replay_ts"],
        last_replay=events[-1]["replay_ts"],
    )


def run():
    os.environ["LIGHTNING_DATA_SOURCE"] = "local"
    folder = Path(os.environ.get("LIGHTNING_DATA_DIR", BASE / "02_原始数据"))
    log = []
    with (
        TestClient(app) as client,
        np.load(
            BASE / "model_training/local_outputs/issue6_v2/lightning_grid_15min.npz"
        ) as archive,
    ):
        for day in ("2026-06-15", "2026-06-21", "2026-06-23"):
            truth = reference(folder / CSV, day)
            for product in ("1h_3h",) if day.endswith("15") else ("1h_24", "3h_8", "1h_3h"):
                record = check(client, day, product, 1, truth, archive)
                expected = {"15": [], "21": [86, 87], "23": list(range(96))}[day[-2:]]
                require(
                    record["aligned"] == expected,
                    "预测时段缺失或错配，请先导出 #11 样例与 6 月 23 日全日预测，并检查预测目录配置",
                )
                log.append(record)
        for params in [
            dict(day="2026-06-31"),
            dict(day="2026-06-15", head=3, product="1h_3h"),
            dict(day="2026-06-15", start=96),
        ]:
            r = client.get("/api/replay", params=params)
            require(r.status_code == 422 and r.json()["error"], "错误输入未拒绝")
    require(log[0]["events"] > 0, "历史样本为空")
    rows = [
        "# 本地历史回放对账记录",
        "",
        "某地区电网 10 kV 线路脱敏样本（2026）。仅验证历史数据回放与显示链路中的后端 SSE 部分。"
        "本次实测到 HTTP 客户端为止，未验收大屏、问答、在线观测或 Kafka/Flink 集群。",
        "",
        "|日期|产品首头|入格次数|正 / 负 / 零电流|窗口|匹配预测帧号（从 0 开始）|缺预测|",
        "|---|---|---:|---|---:|---|---:|",
    ]
    for r in log:
        ids = "0–95" if len(r["aligned"]) == 96 else ", ".join(map(str, r["aligned"])) or "无"
        rows.append(
            f"|{r['day']}|{r['product']}|{r['events']:,}|{' / '.join(map(str, r['polarity']))}|96|{ids}|{r['missing']}|"
        )
    rows += [
        "",
        "同一日期的观测不跨产品累加。以虚拟北京时间的左闭右开 15 分钟为窗。HTTP 回放使用 speed=100、start=0、loop=0。"
        "逐点核对 CSV v2 的时间、类型、带符号电流和格号，逐格核对 #6 离线场的次数与绝对峰值。"
        "每次均收到 96 个窗口及一条清空数据的 end。缺预测时保留实际观测，预测为 null。"
        "对不存在的日期、越界头号和起点均返回中文错误。",
        "",
        "6 月 15 日在训练段，只回放观测。6 月 21 日使用原两次起报。6 月 23 日是验证段内独立导出的完整一天，导出时核验 34 个头，本表仅通过 SSE 抽查各产品首头。每个观测窗为 15 分钟，不能直接作为整个预报有效时段的实况。",
        "",
        "网关在本地数据模式下显式指定 day 才读取真实历史事件。frame_time 为窗口起点，event_time 为原事件时间，"
        "replay_ts 为 UTC 推送时刻。observation.cells 仅列非空格，未列格点表示该窗口内无事件。"
        "frame 为同一起报的冻结概率，forecast 提供版本、线路排行和条件场。当前窗观察不进入预测。"
        "时间戳跨度按 15 分钟推进，演示间隔为 0.8 秒除以 speed，loop=1 到末帧后从 0 开始。",
        "",
        "先按[复现清单](../model_training/results/delivery.md)生成两个样例和全日预测。按日期读取 results/forecast_history 下的对应子目录，缺目录则使用 results/forecast_exports。设置 LIGHTNING_FORECAST_DIR 会覆盖这两个默认位置。",
        "",
        "~~~powershell",
        "$env:LIGHTNING_DATA_SOURCE='local'",
        "$env:LIGHTNING_DATA_DIR=(Resolve-Path -LiteralPath '02_原始数据').Path",
        r".\.venv\Scripts\python.exe -m scripts.verify_history",
        r".\.venv\Scripts\python.exe -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765",
        "~~~",
        "",
        "本机请求示例为 `/api/replay?day=2026-06-23&product=1h_3h&head=1&start=0&speed=1&loop=0`。"
        "无 day 沿用原演示接口。记录保存在本地 results/history_log.json，未存储事件和预测明细。"
        "窗口水位线与迟到模拟见[批处理报告](../model_training/results/bigdata_perf.md)。本次不涉及集群背压、重启恢复和端到端一致性保证。",
    ]
    out = BASE / "results"
    out.mkdir(exist_ok=True)
    (out / "history_log.json").write_text(json.dumps(log, indent=2) + "\n", encoding="utf8")
    (out / "realtime_report.md").write_text("\n".join(rows) + "\n", encoding="utf8")
    print(*rows[6 : 6 + len(log)], sep="\n")


if __name__ == "__main__":
    try:
        run()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"历史对账失败，请核对源文件和本地预测。{exc}") from exc
