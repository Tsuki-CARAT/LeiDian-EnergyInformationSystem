"""Local M5 acceptance. Compare every streamed cell with an independent DuckDB batch."""

import argparse
import json
from datetime import datetime

import duckdb
from fastapi.testclient import TestClient

from agent.data_provider import LOCAL, ROOT, STEP, DataError, data_dir, data_source, parse_time
from agent.forecast import HEAD_COUNTS
from agent.local_observations import POINTS
from agent.openai_planner import configured_planner
from realtime.replay_gateway import app


def reference(day):
    with duckdb.connect(":memory:") as db:
        db.read_csv(str(data_dir() / POINTS), header=True).create_view("points")
        rows = db.execute(
            """
            SELECT time_bucket(INTERVAL '15 minutes', "time") AS t, cell_id,
                   count(*), max(abs(current_ka)),
                   count(*) FILTER (current_ka > 0), count(*) FILTER (current_ka < 0)
            FROM points WHERE in_grid=1 AND CAST("time" AS DATE)=CAST(? AS DATE)
            GROUP BY 1, 2
        """,
            [day],
        ).fetchall()
    return {(dt.replace(tzinfo=LOCAL), cell): stats for dt, cell, *stats in rows}


def verify(day, product, head, require_frozen=False):
    if not __debug__ or data_source() != "local" or configured_planner() != "rule":
        raise SystemExit("请使用 local 数据和 rule 规划器，关闭 Python 优化模式。")
    choice = dict(product=product, head=head)
    records = []
    with TestClient(app) as client:
        response = client.get("/api/replay", params=dict(day=day, speed=100, loop=0, **choice))
        if not response.is_success:
            raise SystemExit(response.json()["error"])
        expected = reference(day)
        midnight = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=LOCAL)
        lines = response.text.splitlines()
        assert [s[7:] for s in lines if s.startswith("event: ")] == ["frame"] * 96 + ["end"]
        frames = [json.loads(s[6:]) for s in lines if s.startswith("data: ")]
        assert len(frames) == 97 and frames[-1]["status"] == "ended"
        assert frames[-1]["clear_observation"] and frames[-1]["clear_forecast"]
        for i, frame in enumerate(frames[:-1]):
            when = midnight + i * STEP
            assert frame["frame_index"] == i and frame["selection"] == choice
            assert not frame["is_mock"] and frame["progress"] == (i + 1) / 96
            assert datetime.fromisoformat(frame["replay_ts"]).tzinfo
            actual = frame["observation"]
            assert parse_time(frame["frame_time"]) == parse_time(actual["window_start"]) == when
            assert parse_time(actual["window_end"]) == when + STEP
            assert all(when <= parse_time(e["event_time"]) < when + STEP for e in actual["events"])
            count, peak = actual["grids"]["count"], actual["grids"]["max_abs_current_ka"]
            total = pos = neg = 0
            maximum = None
            for r in range(65):
                for c in range(71):
                    n, p, plus, minus = expected.pop((when, r * 71 + c), (0, None, 0, 0))
                    assert (count[r][c], peak[r][c]) == (n, p), (i, r, c)
                    total += n
                    pos += plus
                    neg += minus
                    if p is not None:
                        maximum = max(maximum or 0, p)
            summary = actual["summary"]
            assert [
                summary[k]
                for k in ("in_grid_count", "positive_count", "negative_count", "max_abs_current_ka")
            ] == [total, pos, neg, maximum], i
            reply = client.post(
                "/api/chat",
                json=dict(
                    message="当前帧全域实况落雷", current_frame=frame["frame_time"], replay=choice
                ),
            ).json()
            assert reply["outcome"] == "answered" and not reply["is_mock"]
            (step,) = reply["trace"]
            d = step["result"]["data"]
            assert (d["start_time"], d["end_time"]) == (when.isoformat(), (when + STEP).isoformat())
            assert [d[k] for k in ("total_strokes", "positive", "negative", "max_current_ka")] == [
                total,
                pos,
                neg,
                maximum,
            ], i
            forecast = frame["forecast"]
            if forecast:
                meta = forecast["meta"]
                assert datetime.fromisoformat(meta["frame_time"]) == when
                assert (
                    client.get(
                        "/api/forecast", params=dict(time=frame["frame_time"], **choice)
                    ).json()
                    == forecast
                )
                prediction = client.post(
                    "/api/chat",
                    json=dict(
                        message="当前全域格点概率",
                        current_frame=frame["frame_time"],
                        replay=dict(choice, sidecar_sha256=meta["sidecar_sha256"]),
                    ),
                )
                result = prediction.json()
                assert result["outcome"] == "answered"
                (grid,) = result["trace"]
                assert grid["tool"] == "query_grid_probability"
                field = grid["result"]["data"]
                assert field["sidecar_sha256"] == meta["sidecar_sha256"]
                assert field["prob_max"] == max(map(max, forecast["frame"]["probability_grid"]))
            else:
                assert frame["clear_forecast"] and frame["forecast_error"]
            records.append(
                dict(
                    index=i,
                    frame_time=frame["frame_time"],
                    replay_ts=frame["replay_ts"],
                    stage=forecast["meta"]["stage"] if forecast else None,
                    error=frame["forecast_error"],
                )
            )
    assert not expected
    frozen = sum(row["stage"] == "frozen" for row in records)
    available = sum(row["stage"] is not None for row in records)
    if require_frozen and frozen != 96:
        raise SystemExit(f"同日冻结预测仅 {frozen}/96 帧，未通过严格验收。")
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    log = out / f"replay_{day}_{product}_{head}.json"
    log.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    report = f"""# M5 历史回放核验

## 来源与窗口

本地教学数据 {actual["source"]["data_version"]}，北京时间 {day}，历史事件按 15 分钟左闭右开聚合。时间戳保留原事件时间，replay_ts 单独记录推送时间。
数据文件 {POINTS}，规范化 SHA-256 为 {actual["source"]["source_sha256"]}。

## 核对结果

- FastAPI TestClient 收到 96 帧及结束事件。使用 DuckDB 独立聚合，逐窗核对 65 × 71 格的次数和最大绝对电流，西南原点。逐帧复核智能体的全域问答、起止时间、入格总数、正负闪与峰值，96 窗通过。
- {product} 第 {head} 头按起报时刻匹配。可用 {available} 帧，其中冻结 {frozen} 帧，未覆盖 {96 - available} 帧。缺项保留观测并清空预测，未覆盖窗口不计作预测验收通过。
- 每帧记录见 [{log.name}]({log.name})。复现命令为 `python -m scripts.verify_issue21 --day {day} --product {product} --head {head}`。

## 验收边界

仅验证历史数据回放与显示链路。此脚本检查 SSE 与问答接口，浏览器截图及操作记录单独留存。未验证 Kafka、Flink、水位线、checkpoint、分区与背压。教学回放不代表在线监测，2 km 格点不能定位单塔。
"""
    (out / "realtime_report.md").write_text(report, encoding="utf-8")
    print(f"{day} 96 帧、end、逐格 DuckDB 和问答核对通过。预测 {available}/96，冻结 {frozen}/96。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", default="2026-06-15")
    parser.add_argument("--product", choices=HEAD_COUNTS, default="1h_3h")
    parser.add_argument("--head", type=int, default=2)
    parser.add_argument("--require-frozen", action="store_true")
    try:
        verify(**vars(parser.parse_args()))
    except (DataError, duckdb.Error, OSError, ValueError):
        raise SystemExit("回放对账失败，请检查数据目录、日期、CSV 及导出文件。") from None
