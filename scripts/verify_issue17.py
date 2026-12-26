"""Local AQ3 acceptance. Independent DuckDB reference, no raw rows or reports exported."""

from datetime import datetime, timedelta

import duckdb
from fastapi.testclient import TestClient

from agent.data_provider import data_dir, data_source
from realtime.replay_gateway import app
from scripts.agent_tools import execute_tool

START = "2026-06-15 11:45"
END = "2026-06-15 12:45"
LINE = "FDR-05"
QUESTION = f"查询 {START} 至 12:45 全域实况落雷，并统计 {LINE} 走廊落雷"
POINTS = "lightning_points_202606.csv"


def reference(db, line):
    """Filter the original CSV by event time, with a semi-join for corridor cells."""
    where = 'in_grid=1 AND "time" >= ?::TIMESTAMP AND "time" < ?::TIMESTAMP'
    args = [START, END]
    if line:
        where += " AND cell_id IN (SELECT cell_id FROM towers WHERE line_id=? AND in_grid=1)"
        args.append(line)
    db.execute(
        f'CREATE OR REPLACE TEMP TABLE hits AS SELECT "time", cell_id, current_ka FROM points WHERE {where}',
        args,
    )
    stats = db.execute("""
        SELECT count(*), count(DISTINCT cell_id), count(*) FILTER (current_ka > 0),
               count(*) FILTER (current_ka < 0), max(abs(current_ka)) FROM hits
    """).fetchone()
    buckets = db.execute("""
        SELECT time_bucket(INTERVAL '15 minutes', "time") AS t, count(*),
               count(*) FILTER (current_ka > 0), count(*) FILTER (current_ka < 0),
               max(abs(current_ka)) FROM hits GROUP BY t
    """).fetchall()
    frames = {t: tuple(values) for t, *values in buckets}
    top = db.execute(
        "SELECT cell_id, count(*) FROM hits GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5"
    ).fetchall()
    return stats, frames, top


def verify():
    if data_source() != "local":
        raise SystemExit("请先设置 LIGHTNING_DATA_SOURCE=local。")
    with TestClient(app) as client, duckdb.connect(":memory:") as db:

        def ask(message, context=None):
            response = client.post("/api/chat", json={"message": message, "context": context or {}})
            response.raise_for_status()
            reply = response.json()
            assert reply["ok"] and not reply["is_mock"] and reply["outcome"] == "answered", reply[
                "answer"
            ]
            return reply

        combined = ask(QUESTION)
        assert [s["tool"] for s in combined["trace"]] == ["query_lightning"] * 2
        db.read_csv(str(data_dir() / POINTS), header=True).create_view("points")
        db.read_csv(str(data_dir() / "towers.csv"), header=True).create_view("towers")
        first = ask(f"{START} 至 12:45 全域落雷")
        follow = ask(f"那 {LINE} 呢？", first["context"])
        for line, step, turn in zip((None, LINE), combined["trace"], (first, follow)):
            stats, frames, top = reference(db, line)
            args = dict(start_time=START, end_time=END, line_id=line)
            direct = execute_tool("query_lightning", args)
            api = client.post("/api/tools/query_lightning", json=args).json()
            assert api == direct == step["result"]
            assert direct["summary"] in combined["answer"]
            assert direct["sources"] == [POINTS] + (["lines.csv", "towers.csv"] if line else [])
            d = direct["data"]
            assert d == turn["trace"][0]["result"]["data"]
            assert d["line_id"] == line and not d["is_mock"] and d["current_unit"] == "kA"
            assert (
                tuple(
                    d[k]
                    for k in (
                        "total_strokes",
                        "active_cells",
                        "positive",
                        "negative",
                        "max_current_ka",
                    )
                )
                == stats
            )
            assert [(x["cell_id"], x["count"]) for x in d["hotspots"]] == top
            assert len(d["frames"]) == 4
            for i, f in enumerate(d["frames"]):
                t = datetime.fromisoformat(START) + timedelta(minutes=15 * i)
                assert f["frame_time"] == t.isoformat() + "+08:00"
                assert (f["count"], f["positive"], f["negative"], f["max_abs_ka"]) == frames.get(
                    t, (0, 0, 0, None)
                )
            print(line or "全域", "核对通过", stats, "逐帧", [f["count"] for f in d["frames"]])


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请关闭 Python 优化模式以启用核对断言。")
    verify()
