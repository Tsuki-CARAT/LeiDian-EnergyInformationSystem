"""Ephemeral synthetic fixtures for #20. No exported predictions or teaching data."""

import hashlib
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from agent import local_observations as local
from model_training.lei_dian_contract import make_frame
from realtime.replay_gateway import app
from scripts.agent_tools import CORE_TOOLS, execute_tool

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
        assert "build_report" not in caps["available_tools"]

        def ask(message, context=None):
            return c.post("/api/chat", json=dict(message=message, context=context or {})).json()

        first = ask("FDR-91 线路 2026-06-15 12:45 起未来 3.5 小时雷电风险如何？")
        assert first["outcome"] == "clarify" and not first["trace"] and "3.5" in first["answer"]
        second = ask("双头第2头", first["context"])
        assert second["outcome"] == "answered" and "0.6000" in second["answer"]
        q = ask("2026-06-15 12:45 哪些线路需要重点值守？")
        assert q["outcome"] == "clarify"
        assert ask("3h_8 第2头", q["context"])["trace"][0]["tool"] == RANK
        joint = ask("2026-06-15 12:45 双头第2头 联合研判 FDR-91 风险")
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
    from agent.data_provider import DataError
    from scripts.verify_issue20 import verify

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
        r = c.post("/api/chat", json=dict(message=TIME + " FDR-91 双头第2头 联合研判")).json()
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
    assert execute_tool("query_lightning", dict(start_time=TIME))["ok"]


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
