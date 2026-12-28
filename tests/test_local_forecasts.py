"""Ephemeral synthetic fixtures for #20. No exported predictions or teaching data."""

import hashlib
import json
import struct
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from agent import local_observations as local
from agent import summaries
from agent.data_provider import DAY, ROOT, STEP, DataError
from agent.forecast import HEAD_COUNTS
from model_training.lei_dian_contract import make_frame
from realtime.replay_gateway import app
from scripts.agent_tools import CORE_TOOLS, execute_tool
from scripts.verify_issue20 import verify

TIME = "2026-06-15T12:45:00+08:00"
LINE = "FDR-91"
GRID = "query_grid_probability"
LINE_RISK = "assess_line_risk"
RANK = "rank_risk_lines"
PRODUCTS = {"1h_24": (1, 2), "3h_8": (3, 6), "1h_3h": (0, 3)}


def write(path, data):
    raw = json.dumps(data, ensure_ascii=False).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def export(root, product, i):
    dt = datetime.fromisoformat(TIME) + timedelta(minutes=15 * i)
    start, end = PRODUCTS[product]
    stem = f"{product}-{i}"
    grid = [[0.0] * 71 for _ in range(65)]
    grid[0][:5] = [0.35, 0.5, 0.2, 0.19, 0.35]
    grid[-1][-1] = 0.8
    grid[2][1] = 0.81 + i * 0.1
    # Exercise the non-mock wire format only inside this temporary test directory.
    frame = make_frame(
        dt.isoformat(),
        product,
        grid,
        model_version="test-only",
        line_risks=[dict(line_id=LINE, risk_probability=0.01, risk_level="low")],
    )
    identity = dict(
        product=product,
        head=2,
        frame_time=dt.isoformat(),
        valid_start=(dt + timedelta(hours=start)).isoformat(),
        valid_end=(dt + timedelta(hours=end)).isoformat(),
        data_version="csv-v2-202606",
        stage="validation",
        model_version="test-only",
        calibration_source="val",
        calibration_version="none",
        threshold_source="val-csi",
        threshold=0.5,
        frame_sha256=write(root / f"{stem}.frame.json", frame),
    )
    # FDR-91 has two towers at 0 and one at 4614. Historical multiplier capped at 1.2.
    rows = [
        dict(
            line_id=LINE,
            tower_count=3,
            exposed_towers=3,
            tower_prob_mean=0.5,
            risk_score=0.6,
            risk_level="红",
        )
    ]
    for n, (p, level) in enumerate([(0.5, "红"), (0.2, "黄"), (0.19, "蓝"), (0.35, "橙")], 92):
        rows.append(
            dict(
                line_id=f"FDR-{n}",
                tower_count=1,
                exposed_towers=int(p >= 0.35),
                tower_prob_mean=p,
                risk_score=p,
                risk_level=level,
            )
        )
    side = dict(identity=identity, risks=rows[::-1])
    if product == "1h_3h":
        side.update(
            conditional_count=[[2.5] * 71 for _ in range(65)],
            conditional_peak_ka=[[17] * 71 for _ in range(65)],
        )
    return dict(
        identity=identity, stem=stem, sidecar_sha256=write(root / f"{stem}.sidecar.json", side)
    )


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "local")
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIGHTNING_FORECAST_DIR", str(tmp_path))
    monkeypatch.setattr(local, "MANIFEST", tmp_path / "hashes.json")
    lines = "line_id,tower_count,voltage_kv,historical_fault_count\nFDR-91,3,10,8\n"
    towers = "tower_id,line_id,grid_row,grid_col,cell_id,in_grid\nT1,FDR-91,0,0,0,1\nT2,FDR-91,0,0,0,1\nT3,FDR-91,64,70,4614,1\n"
    for i in range(1, 5):
        lines += f"FDR-{91 + i},1,10,0\n"
        towers += f"U{i},FDR-{91 + i},0,{i},{i},1\n"
    events = "time,in_grid,row,col,cell_id,current_ka\n2026-06-15 12:15:00.000,1,0,0,0,1\n2026-06-15 13:15:00.000,1,0,0,0,999\n"
    hashes = {}
    for name, value in [(local.LINES, lines), (local.TOWERS, towers), (local.POINTS, events)]:
        raw = value.encode()
        (tmp_path / name).write_bytes(raw)
        hashes[name] = hashlib.sha256(raw).hexdigest()
    write(local.MANIFEST, hashes)
    entries = [export(tmp_path, p, i) for p in PRODUCTS for i in range(2)]
    write(tmp_path / "index.json", dict(schema_version="m6-index-1", entries=entries))
    return tmp_path


def call(name=GRID, product="1h_3h", head=2, time=TIME, **kwargs):
    return execute_tool(name, dict(time=time, forecast=dict(product=product, head=head), **kwargs))


@pytest.mark.parametrize("product", PRODUCTS)
@pytest.mark.parametrize("i", [0, 1])
def test_three_products_two_origins(bundle, product, i):
    dt = datetime.fromisoformat(TIME) + timedelta(minutes=15 * i)
    args = dict(product=product, time=dt.isoformat())
    area = call(**args)["data"]
    start, end = PRODUCTS[product]
    assert area["valid_start"] == (dt + timedelta(hours=start)).isoformat()
    assert area["valid_end"] == (dt + timedelta(hours=end)).isoformat()
    assert area["window_kind"] == ("累计" if start == 0 else "逐段")
    assert area["top_cells"][0] == dict(cell_id=143, probability=0.81 + i * 0.1)
    assert area["cells_ge_threshold"] == 3 and area["threshold"] == 0.5
    assert call(**args, cell_id=4614)["data"]["prob_mean"] == 0.8
    assert call(**args, line_id=LINE)["data"]["prob_mean"] == pytest.approx(0.575)
    risk = call(LINE_RISK, **args, line_id=LINE)["data"]
    assert (
        risk["tower_prob_mean"] == 0.5 and risk["risk_score"] == 0.6 and risk["exposed_towers"] == 3
    )
    rank = call(RANK, **args, top_n=3)["data"]
    assert rank["level_distribution"] == dict(红=2, 橙=1, 黄=1, 蓝=1)
    assert [r["line_id"] for r in rank["rank"]] == [LINE, "FDR-92", "FDR-95"]
    assert area["sidecar_sha256"] == risk["sidecar_sha256"] == rank["sidecar_sha256"]
    assert not area["is_mock"]
    if start:
        assert area["count"] is area["intensity"] is None
        assert "强度预测不可用" in call(**args)["summary"]
    else:
        assert area["count"]["mean"] == 2.5 and area["count"]["unit"] == "次"
        assert area["intensity"]["maximum"] == 17 and area["intensity"]["unit"] == "kA"


def test_coverage_and_chat(bundle):
    with TestClient(app) as c:
        caps = c.get("/api/capabilities").json()["data"]
        assert caps["available_heads"] == {p: [2] for p in PRODUCTS}
        assert [r["frames"] for r in caps["forecast_ranges"]] == [2] * 3
        assert "build_report" in caps["available_tools"]

        def ask(message, context=None):
            return c.post("/api/chat", json=dict(message=message, context=context or {})).json()

        first = ask("FDR-91 线路 2026-06-15 12:45 起未来 3.5 小时雷电风险如何？")
        assert first["outcome"] == "clarify" and not first["trace"] and "3.5" in first["answer"]
        second = ask("双头第2头", first["context"])
        assert second["outcome"] == "answered" and "0.6000" in second["answer"]
        q = ask("2026-06-15 12:45 哪些线路需要重点值守？")
        assert q["outcome"] == "clarify"
        assert ask("3h_8 第2头", q["context"])["trace"][0]["tool"] == RANK
        joint = ask("2026-06-15 12:45 双头第2头 联合研判 起报前一小时 FDR-91 风险")
        assert joint["outcome"] == "answered"
        assert [s["tool"] for s in joint["trace"]] == ["query_lightning", LINE_RISK, GRID]
        assert "模拟" not in joint["answer"] and "999" not in joint["answer"]
        assert "验证预览" in joint["answer"] and "val-csi" in joint["answer"]
        change = ask("那 FDR-92 呢", joint["context"])
        assert (
            change["outcome"] == "answered"
            and change["trace"][1]["result"]["data"]["risk_score"] == 0.5
        )
        assert ask("2026-06-15 12:45 双头第2头 预测落雷次数和强度")["trace"][0]["tool"] == GRID
        report = ask("2026-06-15 12:45 双头第2头 起报前一小时 生成雷电预警报告")
        assert report["outcome"] == "answered"
        assert [step["tool"] for step in report["trace"]] == [
            "get_data_capabilities",
            "build_report",
        ]
        assert all(
            section in report["trace"][-1]["result"]["data"]["markdown"]
            for section in (
                "## 一、概况",
                "## 二、风险研判",
                "## 三、重点线路",
                "## 四、措施建议",
                "## 五、说明",
            )
        )
        assert all(
            t in report["answer"]
            for t in ("全网 雷电预警报告", "实况与预测", "复核建议", "研判依据")
        )
        evidence = report["trace"][-1]["result"]["data"]["evidence"]
        assert len(evidence) >= 3 and all(item["sources"] for item in evidence)


def test_threshold_and_gap(bundle):
    a = call()["data"]
    b = call(threshold=0.2)["data"]
    assert a["threshold"] == b["threshold"] and b["cells_ge_threshold"] > a["cells_ge_threshold"]
    assert a["top_cells"] == b["top_cells"]
    assert call(time="2026-06-15T04:45:00Z")["data"]["frame_time"] == TIME
    assert not call(time="2026-06-15 13:15")["ok"]
    assert not call(head=1)["ok"] and not call(head=3)["ok"]
    assert not call(cell_id=1, line_id=LINE)["ok"]
    (bundle / "1h_3h-0.frame.json").unlink()
    assert not call()["ok"]
    data = execute_tool("get_data_capabilities", {})["data"]
    assert data["forecast_errors"]
    assert [r["frames"] for r in data["forecast_ranges"] if r["product"] == "1h_3h"] == [1]


def test_local_acceptance_and_frozen_gate(bundle):
    assert "各两帧" in verify()
    with pytest.raises(DataError, match="连续两帧"):
        verify(frozen=True)


def test_dashboard_same_field_and_reject_missing(bundle):
    with TestClient(app) as client:
        for product in PRODUCTS:
            for i in range(2):
                time = (datetime.fromisoformat(TIME) + timedelta(minutes=15 * i)).isoformat()
                args = dict(product=product, time=time, head=2)
                response = client.get("/api/forecast", params=args)
                assert (
                    response.status_code == 200 and response.headers["cache-control"] == "no-store"
                )
                data = response.json()
                assert data["frame"]["line_risks"] == [] and data["rank"][0]["risk_score"] == 0.6
                assert (
                    data["frame"]["probability_grid"][2][1]
                    == call(**args, cell_id=143)["data"]["prob_mean"]
                )
                assert (
                    data["meta"]["sidecar_sha256"] == call(RANK, **args)["data"]["sidecar_sha256"]
                )
        for key, value in [("head", 3), ("product", "other"), ("time", "2026-06-15 14:00")]:
            response = client.get("/api/forecast", params={**args, key: value})
            assert response.status_code in (422, 503) and "frame" not in response.json()


@pytest.mark.parametrize(
    "key,value",
    [
        ("model_version", "other"),
        ("head", 1),
        ("valid_end", TIME),
        ("product", "3h_8"),
        ("threshold", 0.7),
        ("calibration_version", "other"),
        ("threshold_source", "other"),
        ("exposed_towers", 2),
        ("tower_count", 1),
        ("risk_level", "橙"),
        ("tower_prob_mean", 0.6),
        ("risk_score", 0.01),
        ("missing", None),
        ("observed_count", [[1]]),
        ("conditional_count", [[1]]),
    ],
)
def test_reject_wrong_table_even_with_fresh_checksum(bundle, key, value):
    path = bundle / "index.json"
    index = json.loads(path.read_bytes())
    entry = index["entries"][-2]
    file = bundle / "1h_3h-0.sidecar.json"
    side = json.loads(file.read_bytes())
    if key in side["identity"]:
        side["identity"][key] = value
    elif key == "missing":
        side["risks"].pop(0)
    elif key in side["risks"][-1]:
        side["risks"][-1][key] = value
    else:
        side[key] = value
    entry["sidecar_sha256"] = write(file, side)
    write(path, index)
    for name, args in [(GRID, {}), (LINE_RISK, dict(line_id=LINE)), (RANK, dict(top_n=1))]:
        r = call(name, **args)
        assert not r["ok"] and "data" not in r


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), True, -0.1, 1.1, "0.3"])
def test_reject_corrupt_grid(bundle, bad):
    index = json.loads((bundle / "index.json").read_bytes())
    item = index["entries"][-2]
    path = bundle / "1h_3h-0.frame.json"
    frame = json.loads(path.read_bytes())
    frame["probability_grid"][11][2] = bad
    item["identity"]["frame_sha256"] = write(path, frame)
    side_path = bundle / "1h_3h-0.sidecar.json"
    side = json.loads(side_path.read_bytes())
    side["identity"] = item["identity"]
    item["sidecar_sha256"] = write(side_path, side)
    write(bundle / "index.json", index)
    assert not call()["ok"]


def test_inconsistent_tool_cannot_publish(bundle, monkeypatch):
    original = CORE_TOOLS[GRID]

    def corrupt(**kwargs):
        result = original(**kwargs)
        result["data"]["model_version"] = "wrong"
        return result

    monkeypatch.setitem(CORE_TOOLS, GRID, corrupt)
    assert not call()["ok"]


def update_side(bundle, mutate):
    path = bundle / "index.json"
    index = json.loads(path.read_bytes())
    entry = index["entries"][-2]
    file = bundle / "1h_3h-0.sidecar.json"
    side = json.loads(file.read_bytes())
    mutate(entry["identity"])
    side["identity"] = entry["identity"]
    entry["sidecar_sha256"] = write(file, side)
    write(path, index)


@pytest.mark.parametrize(
    "field,value",
    [
        ("valid_start", "2026-06-15T13:45:00+08:00"),
        ("valid_end", "2026-06-15T16:45:00+08:00"),
        ("model_version", "unexpected"),
        ("frame_time", "2026-06-15T12:46:00+08:00"),
        ("head", True),
        ("threshold", -0.1),
        ("frame_time", "2026-06-15T12:45:00"),
    ],
)
def test_internally_consistent_but_wrong_metadata(bundle, field, value):
    update_side(bundle, lambda identity: identity.update({field: value}))
    assert not call()["ok"]


def test_changed_threshold_splits_coverage_and_cannot_mix_versions(bundle, monkeypatch):
    original = CORE_TOOLS[GRID]

    def switched(**kwargs):
        update_side(bundle, lambda identity: identity.update(threshold=0.82))
        return original(**kwargs)

    monkeypatch.setitem(CORE_TOOLS, GRID, switched)
    with TestClient(app) as c:
        r = c.post(
            "/api/chat", json=dict(message=TIME + " FDR-91 双头第2头 联合研判 起报前一小时")
        ).json()
        assert r["outcome"] == "partial" and r["completed_steps"] == [1, 2]
        assert "不一致" in r["answer"] and "0.82" not in r["answer"]
        ranges = c.get("/api/capabilities").json()["data"]["forecast_ranges"]
        assert [x["frames"] for x in ranges if x["product"] == "1h_3h"] == [1, 1]
    assert call()["data"]["cells_ge_threshold"] == 0


def test_missing_or_ambiguous_pair_fails_closed(bundle):
    path = bundle / "index.json"
    index = json.loads(path.read_bytes())
    index["entries"].append(index["entries"][-2])
    write(path, index)
    assert not call()["ok"]
    assert not execute_tool("get_data_capabilities", {})["data"]["registered_products"]
    path.unlink()
    assert not call()["ok"]
    assert execute_tool("query_lightning", dict(start_time=TIME, end_time="2026-06-15 13:45"))["ok"]


def test_frame_floor_mock_isolation_and_explicit_forecast(bundle, monkeypatch):
    d = call(time="2026-06-15 12:59:59")["data"]
    assert d["frame_time"] == TIME and d["requested_time"] == "2026-06-15 12:59:59"
    assert not execute_tool(GRID, dict(time=TIME))["ok"]
    with TestClient(app) as client:
        r = client.post("/api/chat", json=dict(message=TIME + " 3h_8 第2头 全域落雷概率")).json()
        assert r["outcome"] == "answered" and r["trace"][0]["tool"] == GRID
        monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "mock")
        mock = client.post(
            "/api/chat", json=dict(message="2026-06-01 08:00 MOCK-LINE-001 未来3.5小时风险")
        ).json()
        assert mock["outcome"] == "refused" and "3.5" in mock["answer"]
        assert [s["tool"] for s in mock["trace"]] == ["get_data_capabilities"]
        assert (
            client.get("/api/forecast", params=dict(time=TIME, product="1h_3h", head=2)).status_code
            == 503
        )
        assert not call()["ok"]


@pytest.mark.parametrize("scope,line", [("全域", None), ("FDR-91 走廊", LINE)])
@pytest.mark.parametrize("quantity", ["落雷次数和强度", "雷电流强度", "会落雷几次"])
def test_future_quantities_do_not_run_history(bundle, scope, line, quantity):
    with TestClient(app) as client:
        r = client.post(
            "/api/chat", json=dict(message=f"{TIME} 双头未来3小时 {scope}{quantity}")
        ).json()
        assert r["outcome"] == "answered"
        assert [row["tool"] for row in r["trace"]] == [GRID]
        assert r["trace"][0]["args"]["line_id"] == line
        assert "2.5 次" in r["answer"] and "17 kA" in r["answer"] and "999" not in r["answer"]
        follow = client.post(
            "/api/chat", json=dict(message="那强度呢？", context=r["context"])
        ).json()
        assert [row["tool"] for row in follow["trace"]] == [GRID]
        actual = client.post(
            "/api/chat", json=dict(message=TIME + " 起一小时实况落雷次数", context=r["context"])
        ).json()
        assert [row["tool"] for row in actual["trace"]] == ["query_lightning"]
        prior = client.post(
            "/api/chat", json=dict(message="那前一小时实况落雷次数呢？", context=r["context"])
        ).json()
        assert [row["tool"] for row in prior["trace"]] == ["query_lightning"]
        assert prior["trace"][0]["args"]["start_time"] == "2026-06-15T11:45:00+08:00"
        assert prior["trace"][0]["args"]["end_time"] == TIME


@pytest.fixture
def chat(bundle, monkeypatch):
    monkeypatch.setenv("LIGHTNING_AGENT_PLANNER", "rule")
    with TestClient(app) as client:

        def ask(message, previous=None, **options):
            context = previous["context"] if previous else {}
            response = client.post(
                "/api/chat", json=dict(message=message, context=context, **options)
            )
            response.raise_for_status()
            return response.json()

        yield ask


@pytest.mark.parametrize(
    "question", ["预测全域落雷总数", "全域预报的落雷频次", "双头第2头 FDR-91 走廊落雷总次数"]
)
def test_aggregate_forecast_requires_confirmation(chat, question):
    pending = chat("2026-06-15 12:45 " + question)
    assert pending["outcome"] == "clarify" and not pending["trace"]
    assert "条件" in pending["answer"] and "不能" in pending["answer"]
    assert "预测头" in pending["answer"]
    ready = chat("改查双头第2头的条件次数", pending)
    assert ready["outcome"] == "answered"
    (step,) = ready["trace"]
    assert step["tool"] == GRID and step["result"]["data"]["frame_time"] == TIME
    assert step["args"]["line_id"] == (LINE if LINE in question else None)


@pytest.mark.parametrize(
    "scope,line,cell", [("全域", None, None), ("格点 143", None, 143), ("FDR-91 走廊", LINE, None)]
)
def test_change_forecast_origin_never_substitutes_observations(chat, scope, line, cell):
    first = chat(f"2026-06-15 12:45 双头未来3小时{scope}落雷次数和强度")
    assert first["outcome"] == "answered"
    for clock in ("13:00", "13:15"):
        when = "2026-06-15 " + clock
        reply = chat(f"那 {when} 的落雷次数和强度呢？", first)
        (step,) = reply["trace"]
        assert step["tool"] == GRID
        assert step["args"] == dict(
            time=when, line_id=line, cell_id=cell, forecast=dict(product="1h_3h", head=2)
        )
        assert "999 kA" not in reply["answer"]
        if clock == "13:15":
            assert reply["outcome"] == "error" and "不可用" in reply["answer"]
            continue
        assert reply["outcome"] == "answered"
        data = step["result"]["data"]
        assert data["frame_time"] == data["valid_start"] == "2026-06-15T13:00:00+08:00"
        assert data["valid_end"] == "2026-06-15T16:00:00+08:00"
        for key in ("valid_start", "valid_end", "product", "head", "line_id", "cell_id"):
            assert reply["context"][key] == data[key]
        if cell is not None:
            assert data["prob_mean"] == pytest.approx(0.91)


@pytest.mark.parametrize(
    "anchor", ["2026-06-15 13:00 前一小时", "2026-06-15T05:00:00Z 过去1小时", "当前帧前一个小时"]
)
def test_joint_to_previous_hour_uses_new_anchor(chat, anchor):
    first = chat("2026-06-15 12:45 双头第2头 联合研判 起报前一小时 FDR-91 风险")
    assert first["outcome"] == "answered"
    end = "2026-06-15T13:00:00+08:00"
    reply = chat(f"{anchor} FDR-91 走廊实况落雷次数", first, current_frame=end)
    assert reply["outcome"] == "answered"
    (step,) = reply["trace"]
    assert step["tool"] == "query_lightning"
    assert step["args"] == dict(start_time="2026-06-15T12:00:00+08:00", end_time=end, line_id=LINE)
    data = step["result"]["data"]
    for key in ("start_time", "end_time", "line_id"):
        assert step["args"][key] == data[key] == reply["context"][key]
    # Both neighboring windows have one event. Only its peak distinguishes them.
    assert data["total_strokes"] == 1 and data["max_current_ka"] == 1
    assert "999 kA" not in reply["answer"]


@pytest.mark.parametrize("line_first", [True, False])
def test_previous_hour_survives_missing_time_and_line(chat, line_first):
    pending = chat("前一小时走廊实况落雷次数")
    assert pending["outcome"] == "clarify" and not pending["trace"]
    stamp = "2026-06-15 13:00"
    second = chat(LINE if line_first else stamp, pending)
    assert second["outcome"] == "clarify" and not second["trace"]
    if line_first:
        assert "截止时刻" in second["answer"]
    reply = chat(stamp if line_first else LINE, second)
    assert reply["outcome"] == "answered" and "pending_previous_hour" not in reply["context"]
    (step,) = reply["trace"]
    assert step["tool"] == "query_lightning"
    assert step["args"] == dict(
        start_time="2026-06-15T12:00:00+08:00", end_time="2026-06-15T13:00:00+08:00", line_id=LINE
    )
    assert step["result"]["data"]["max_current_ka"] == 1


def test_pending_previous_hour_allows_explicit_window_override(chat):
    pending = chat("前一小时全域落雷次数")
    assert "截止时刻" in pending["answer"]
    reply = chat("改为 2026-06-15 13:00 至 13:30", pending)
    assert "pending_previous_hour" not in reply["context"]
    (step,) = reply["trace"]
    assert step["args"]["end_time"] == "2026-06-15 13:30"
    assert step["result"]["data"]["max_current_ka"] == 999


def test_forecast_history_switch_requires_clear_intent(chat):
    first = chat(f"{TIME} 双头第2头 全域落雷次数")
    ambiguous = chat("预测和实况落雷次数呢？", first)
    assert ambiguous["outcome"] == "clarify" and not ambiguous["trace"]
    actual = chat("那 2026-06-15 13:00 至 13:30 的全域落雷次数呢？", first)
    (step,) = actual["trace"]
    assert actual["outcome"] == "answered" and step["tool"] == "query_lightning"
    assert step["result"]["data"]["max_current_ka"] == 999
    forecast = chat("那 2026-06-15 13:00 的预报呢？", actual)
    assert forecast["outcome"] == "clarify" and not forecast["trace"]


@pytest.mark.parametrize("metric", ["落雷", "落雷数量", "落雷次数和强度"])
def test_forecast_without_product_collects_selection_before_query(chat, metric):
    pending = chat(f"{TIME} 全域预报的{metric}")
    assert pending["outcome"] == "clarify" and not pending["trace"]
    assert "产品" in pending["answer"] and "预测头" in pending["answer"]
    ready = chat("双头第2头", pending)
    assert ready["outcome"] == "answered" and [s["tool"] for s in ready["trace"]] == [GRID]
    changed = chat("那 2026-06-15 13:00 呢？", ready)
    (step,) = changed["trace"]
    assert (
        step["tool"] == GRID and step["result"]["data"]["frame_time"] == "2026-06-15T13:00:00+08:00"
    )


@pytest.mark.parametrize("question", ["预测正闪次数", "预报落雷热点", "格点 143 实况落雷次数"])
def test_unsupported_scope_or_metric_does_not_switch_sources(chat, question):
    reply = chat(f"{TIME} {question}")
    assert reply["outcome"] == "clarify" and not reply["trace"]


def field(x):
    return [[x] * 71 for _ in range(65)]


def publish_fixture(root, product, head, origin, *, change=None, points=False):
    """Temporary synthetic values exercising #33's exact wire format and #10's metadata."""
    lock = json.loads(
        (ROOT / "model_training/experiments/issue10/frozen/manifest.json").read_bytes()
    )
    spec = lock["products"][product]
    method = spec["method"]
    h = spec["heads"][head - 1]
    policy = h["methods"][method]
    start, end = h["window"]
    dt = DAY + STEP * origin
    # All model thresholds are below 0.19. Seven active cells, five fictitious lines.
    frame = json.loads((root / f"{product}-0.frame.json").read_bytes())
    frame.update(frame_time=dt.isoformat(), model_version=spec["version"], line_risks=[])
    side = json.loads((root / f"{product}-0.sidecar.json").read_bytes())
    side["risks"].sort(key=lambda r: -r["risk_score"])
    raw = json.dumps(frame).encode()
    identity = dict(
        frame_time=dt.isoformat(),
        product=product,
        head=head,
        valid_start=(dt + start * STEP).isoformat(),
        valid_end=(dt + end * STEP).isoformat(),
        stage="frozen",
        model_version=spec["version"],
        calibration_version=method + "-" + policy["parameter_sha256"],
        calibration_source="val-" + lock["freeze_id"],
        threshold_source="maxCSI-" + spec["scan_sha256"],
        threshold=struct.unpack("f", struct.pack("f", policy["threshold"]))[0],
        data_version="csv-v2-202606",
        frame_sha256=hashlib.sha256(raw).hexdigest(),
    )
    side.update(identity=identity, conditional_count=field(2), conditional_peak_ka=field(30))
    side_bytes = json.dumps(side).encode()
    digest = hashlib.sha256(side_bytes).hexdigest()
    grades = field(1)
    grades[0][:5] = [3, 4, 2, 1, 3]
    grades[-1][-1] = grades[2][1] = 4
    audit = dict(
        identity=identity.copy(),
        sidecar_sha256=digest,
        grade_lower_bounds=dict(
            probability=[0.2, 0.35, 0.5],
            conditional_count=[2, 5, 10],
            conditional_peak_ka=[10, 30, 60],
        ),
        grades=dict(probability=grades, conditional_count=field(2), conditional_peak_ka=field(3)),
        actual_count=field(0),
        actual_peak_ka=field(0.0),
        lightning_points=[],
        metrics=dict(tp=0, fp=7, fn=0, tn=4608, POD=None, FAR=1.0, CSI=0.0),
    )
    if points:
        point = dict(event_time=dt.isoformat(), row=0, col=0, cell_id=0, current_ka=-7.5)
        audit["lightning_points"] = [point, point.copy()]
        audit["actual_count"][0][0] = 2
        audit["actual_peak_ka"][0][0] = 7.5
        audit["metrics"].update(tp=1, fp=6, POD=1.0, FAR=6 / 7, CSI=1 / 7)
    if change:
        change(audit)
    audit_bytes = json.dumps(audit).encode()
    stem = f"{product}-{origin}-h{head:02d}-{digest[:16]}-{hashlib.sha256(audit_bytes).hexdigest()[:12]}"
    for suffix, content in [("frame", raw), ("sidecar", side_bytes), ("verification", audit_bytes)]:
        (root / f"{stem}.{suffix}.json").write_bytes(content)
    return dict(stem=stem, identity=identity, sidecar_sha256=digest)


def publish_summary(root, entries):
    digest = write(root / "index.json", dict(schema_version="m6-index-1", entries=entries))
    ref = json.loads((ROOT / "model_training/results/metrics.json").read_bytes())
    report = dict(
        freeze_id=ref["freeze_id"],
        validation=[2006, 2340],
        exported=[2006, 2008],
        index_sha256=digest,
        products={},
    )
    for product in HEAD_COUNTS:
        spec = ref["splits"]["validation"][product]
        heads = []
        for row in spec["heads"]:
            point = row["methods"][spec["method"]]["point"]
            heads.append(
                dict(
                    head=row["head"],
                    threshold=point["threshold"],
                    metrics={k: point[k] for k in ("tp", "fp", "fn", "tn", "POD", "FAR", "CSI")},
                )
            )
        report["products"][product] = dict(heads=heads)
    path = root / f"validation-{digest}.json"
    write(path, report)
    return path


def test_strict_all_heads_and_missing_pair(bundle):
    entries = [
        publish_fixture(bundle, p, h, i)
        for p, n in HEAD_COUNTS.items()
        for h in range(1, n + 1)
        for i in (2006, 2007)
    ]
    report = publish_summary(bundle, entries)
    assert "68 份" in verify(frozen=True)
    data = json.loads(report.read_bytes())
    data["products"]["1h_24"]["heads"][-1]["metrics"]["tp"] += 1
    write(report, data)
    with pytest.raises(DataError, match="指标"):
        verify(frozen=True)
    publish_summary(bundle, entries[:-1])
    with pytest.raises(DataError, match="缺头"):
        verify(frozen=True)


@pytest.mark.parametrize(
    "key,value",
    [
        ("model_version", "test-only"),
        ("calibration_version", "none"),
        ("threshold", 0.8),
        ("threshold_source", "other"),
        ("calibration_source", "old"),
    ],
)
def test_frozen_label_alone_is_not_evidence(bundle, key, value):
    item = publish_fixture(bundle, "1h_3h", 2, 2006)
    sidepath = bundle / (item["stem"] + ".sidecar.json")
    side = json.loads(sidepath.read_bytes())
    item["identity"][key] = value
    side["identity"] = item["identity"]
    item["sidecar_sha256"] = write(sidepath, side)
    write(bundle / "index.json", dict(schema_version="m6-index-1", entries=[item]))
    result = call(time=item["identity"]["frame_time"])
    assert not result["ok"] and "冻结清单" in result["error"]
    assert not execute_tool("get_data_capabilities", {})["data"]["registered_products"]


def test_verification_is_separate_and_window_is_half_open(bundle):
    item = publish_fixture(bundle, "1h_3h", 2, 2006, points=True)
    write(bundle / "index.json", dict(schema_version="m6-index-1", entries=[item]))
    start = item["identity"]["frame_time"]
    end = item["identity"]["valid_end"]
    events = "time,in_grid,row,col,cell_id,current_ka\n"
    for stamp in [start, start, end]:
        events += stamp[:19].replace("T", " ") + ".000,1,0,0,0,-7.5\n"
    (bundle / local.POINTS).write_bytes(events.encode())
    hashes = json.loads(local.MANIFEST.read_bytes())
    hashes[local.POINTS] = hashlib.sha256(events.encode()).hexdigest()
    write(local.MANIFEST, hashes)
    args = dict(time=start, product="1h_3h", head=2)
    with TestClient(app) as c:
        frame = c.get("/api/forecast", params=args).json()
        assert not frame["frame"]["lightning_points"] and "actual_count" not in frame
        args["sidecar_sha256"] = frame["meta"]["sidecar_sha256"]
        result = c.get("/api/forecast/verification", params=args)
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        body = result.json()
        assert len(body["lightning_points"]) == body["actual_count"][0][0] == 2
        assert body["actual_peak_ka"][0][0] == 7.5 and body["metrics"]["tp"] == 1
        assert body["grades"]["conditional_peak_ka"][0][0] == 3
        assert "actual_count" not in str(call(time=start))
        assert (
            c.get(
                "/api/forecast/verification", params=dict(args, sidecar_sha256="0" * 64)
            ).status_code
            == 503
        )
        (bundle / (item["stem"] + ".verification.json")).unlink()
        assert c.get("/api/forecast/verification", params=args).status_code == 503
        assert c.get("/api/forecast", params=args).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        lambda a: a["metrics"].update(tp=1),
        lambda a: a["identity"].update(head=1),
        lambda a: a["grades"]["probability"][0].__setitem__(0, 1),
        lambda a: a["actual_count"][0].__setitem__(0, 1),
        lambda a: a["lightning_points"].append(
            dict(event_time=a["identity"]["valid_end"], cell_id=0, row=0, col=0, current_ka=1)
        ),
    ],
)
def test_reject_contradictory_audit_with_fresh_digest(bundle, change):
    item = publish_fixture(bundle, "1h_3h", 2, 2006, change=change)
    write(bundle / "index.json", dict(schema_version="m6-index-1", entries=[item]))
    with TestClient(app) as c:
        r = c.get(
            "/api/forecast/verification",
            params=dict(time=item["identity"]["frame_time"], product="1h_3h", head=2),
        )
        assert r.status_code == 503 and set(r.json()) == {"ok", "error"}


def test_partial_corruption_blocks_reports_even_for_an_intact_head(bundle, chat):
    (bundle / "3h_8-1.frame.json").write_bytes(b"corrupt")
    result = execute_tool("get_data_capabilities", {})
    data = result["data"]
    assert data["forecast_errors"] and data["forecast_ranges"]
    assert data["registered_products"] == [] and data["available_heads"] == {}
    assert not {GRID, LINE_RISK, RANK, "build_report"}.intersection(data["available_tools"])
    assert "query_lightning" in data["available_tools"]
    assert "本地预警报告" not in result["summary"] and "已停用" in str(result["caveats"])
    reply = chat(f"{TIME} 双头第2头 起报前一小时 生成报告")
    assert reply["outcome"] == "error" and "不可用" in reply["answer"]
    assert [t["tool"] for t in reply["trace"]] == ["get_data_capabilities"]
    assert not call("build_report", lookback_minutes=60)["ok"]
    assert chat(f"{TIME} 起一小时全域实况落雷")["outcome"] == "answered"


def test_report_collects_product_and_lookback_before_capability_check(chat):
    pending = chat("生成 2026-06-15 12:45 起的雷电预警报告")
    assert pending["outcome"] == "clarify" and "预测头" in pending["answer"]
    assert not pending["trace"]
    lookback = chat("双头第2头", pending)
    assert lookback["outcome"] == "clarify" and not lookback["trace"]
    answer = chat("2小时", lookback)
    assert answer["outcome"] == "answered"
    assert [t["tool"] for t in answer["trace"]] == ["get_data_capabilities", "build_report"]
    assert answer["trace"][-1]["result"]["data"]["frame_time"] == TIME


def test_issue22_verbatim_questions_and_separate_substitutes(bundle, monkeypatch):
    from scripts import verify_issue22 as audit

    # Use the course IDs on fictitious lines so the actual prompt and scope are exercised.
    hashes = json.loads(local.MANIFEST.read_bytes())
    for name in (local.LINES, local.TOWERS, "1h_3h-0.sidecar.json"):
        path = bundle / name
        raw = path.read_bytes().replace(b"FDR-91", b"FDR-05").replace(b"FDR-92", b"FDR-01")
        path.write_bytes(raw)
        if name in hashes:
            hashes[name] = hashlib.sha256(raw).hexdigest()
    write(local.MANIFEST, hashes)
    entries = [publish_fixture(bundle, "1h_3h", 2, i) for i in (2006, 2007)]
    write(bundle / "index.json", dict(schema_version="m6-index-1", entries=entries))
    (bundle / "measures_library.csv").write_text(
        "measure_id,category,measure_text,applicable_voltage,citation,priority\n"
        + "".join(f"S{i},测试,样例{i},10kV,TEST-001,{i}\n" for i in (1, 2, 3)),
        encoding="utf-8",
    )
    (bundle / "regulations_index.csv").write_text(
        "reg_id,title,code\nA,测试,TEST-001\n", encoding="utf-8"
    )
    output = bundle / "review"
    audit.evaluate(output)
    records = json.loads((output / "agent_trace.json").read_bytes())
    rows = {r["id"]: r for r in records}
    assert [r["id"] for r in records if r["kind"] == "original"] == [f"AQ{i}" for i in range(1, 10)]
    assert {r["id"] for r in records if r["diff"]} == {"AQ1", "AQ2", "AQ4", "AQ6"}
    assert all(not r["failures"] and r["actual"]["answer"] for r in records)
    assert rows["AQ1"]["query"] == "FDR-05 线路 2026-06-15 12:45 起未来 3.5 小时雷电风险如何？"
    assert rows["AQ1"]["expected"]["tools"] == [LINE_RISK]
    assert rows["AQ1-boundary"]["actual"]["outcome"] == "clarify"
    assert rows["AQ4-limit"]["actual"]["iterations"] == 3
    assert rows["AQ4-limit"]["actual"]["outcome"] == "limit"
    assert rows["AQ5"]["actual"]["trace"][0]["args"]["line_id"] == "FDR-01"
    assert rows["AQ6-adapted"]["query"] != rows["AQ6"]["query"]
    assert rows["AQ6-adapted"]["actual"]["trace"][-1]["result"]["data"]["stage"] == "frozen"
    assert sum(r["source"] == "mock" for r in records) == 9
    assert "priority=3" in (output / "risk_report.md").read_text(encoding="utf-8")
    assert "max_iterations=3" in (output / "agent_eval.md").read_text(encoding="utf-8")
    # Keep diagnostics on failure and never publish an unverified report.
    rows["AQ3"]["failures"].append("unexpected scope")
    monkeypatch.setattr(audit, "run_cases", lambda stamp: records)
    with pytest.raises(RuntimeError, match="AQ3"):
        audit.evaluate(bundle / "failed")
    assert (bundle / "failed" / "agent_trace.json").exists()
    assert not (bundle / "failed" / "risk_report.md").exists()


@pytest.mark.parametrize(
    "tool,prompt,options",
    [
        (GRID, "全域格点概率", {}),
        (LINE_RISK, "FDR-91 风险", {"line_id": LINE}),
        (RANK, "哪些线路需要重点值守？", {}),
        ("build_report", "生成报告 起报前一小时", {"lookback_minutes": 60}),
    ],
)
@pytest.mark.parametrize("suffix", ["frame", "sidecar"])
def test_forecast_gate_rechecks_sibling_files_after_success(
    bundle, chat, tool, prompt, options, suffix
):
    q = f"{TIME} 双头第2头 {prompt}"
    assert call(tool, **options)["ok"]
    sibling = bundle / f"3h_8-1.{suffix}.json"
    raw = sibling.read_bytes()
    # Corrupt an unrelated file without changing its size or the index.
    sibling.write_bytes(b"!" + raw[1:])
    assert not call(tool, **options)["ok"]
    reply = chat(q)
    assert reply["outcome"] == "error" and "不可用" in reply["answer"]
    assert all(t["tool"] == "get_data_capabilities" for t in reply["evidence"])
    assert tool not in execute_tool("get_data_capabilities", {})["data"]["available_tools"]
    sibling.write_bytes(raw)
    assert chat(q)["outcome"] == "answered"
    assert tool in execute_tool("get_data_capabilities", {})["data"]["available_tools"]


@pytest.mark.parametrize(
    "fault",
    ["total", "source", "version", "frame", "coherent", "polarity", "peak", "hotspot", "boolean"],
)
def test_report_rechecks_observations_even_when_text_and_mapping_agree(chat, monkeypatch, fault):
    original = CORE_TOOLS["build_report"]

    def corrupt(**kwargs):
        result = original(**kwargs)
        report = result["data"]
        obs = next(e for e in report["evidence"] if e["tool"] == "query_lightning")
        data = obs["data"]
        frame = next(f for f in data["frames"] if f["count"])
        if fault == "source":
            obs["sources"] = ["unrelated.csv"]
            result["sources"] = sorted({s for e in report["evidence"] for s in e["sources"]})
        elif fault == "version":
            data["data_version"] = "wrong-version"
        elif fault == "frame":
            data["frames"].reverse()
        elif fault == "boolean":
            frame["count"] = True
        elif fault == "coherent":
            data["total_strokes"] = data["positive"] = frame["count"] = 987654
            frame["positive"] = data["hotspots"][0]["count"] = 987654
        elif fault == "peak":
            data["max_current_ka"] = frame["max_abs_ka"] = 987654
        elif fault == "polarity":
            data["positive"] = frame["positive"] = 0
            data["negative"] = frame["negative"] = 1
        elif fault == "hotspot":
            data["hotspots"][0]["cell_id"] = 1
        else:
            data["total_strokes"] = 987654
        obs["summary"] = summaries.lightning(data)
        result["summary"] = report["markdown"] = summaries.report_markdown(
            report, report["evidence"]
        )
        return result

    monkeypatch.setitem(CORE_TOOLS, "build_report", corrupt)
    reply = chat(f"{TIME} 双头第2头 起报前一小时 生成报告")
    assert reply["outcome"] == "error"
    assert [t["tool"] for t in reply["evidence"]] == ["get_data_capabilities"]
    assert set(reply["trace"][-1]["result"]) == {"ok", "tool", "error"}
    assert all(
        x not in reply["answer"]
        for x in ("## 一、概况", "unrelated.csv", "wrong-version", "987654")
    )


def test_standalone_observation_rejects_bad_source_and_keeps_scope(chat, monkeypatch):
    original = CORE_TOOLS["query_lightning"]

    def corrupt(**kwargs):
        result = original(**kwargs)
        result["sources"] = [local.POINTS]  # Omit the line and tower tables.
        return result

    monkeypatch.setitem(CORE_TOOLS, "query_lightning", corrupt)
    reply = chat("2026-06-15 11:45 至 12:45 FDR-91 走廊实况落雷")
    assert reply["outcome"] == "error" and not reply["evidence"]
    assert set(reply["trace"][0]["result"]) == {"ok", "tool", "error"}
