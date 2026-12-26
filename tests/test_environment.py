"""Offline environment checks. No application API, credentials or network required."""

import os
import sys
from importlib import import_module
from pathlib import Path
from typing import TypedDict

import pytest
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def test_project_python():
    assert sys.version_info >= (3, 10)
    assert Path(sys.prefix).resolve() == (ROOT / ".venv").resolve(), "请选择项目 .venv 解释器"


def test_data_stack():
    import duckdb
    import polars as pl

    table = pl.DataFrame({"x": [1, 2]}).to_arrow()
    with duckdb.connect(":memory:") as db:
        db.register("sample", table)
        assert db.sql("SELECT sum(x) FROM sample").fetchall() == [(3,)]
    for module in ("numpy", "pandas", "scipy", "sklearn", "plotly", "matplotlib", "ipykernel"):
        import_module(module)


def test_local_csv_access():
    location = os.getenv("LIGHTNING_DATA_DIR") or dotenv_values(ROOT / ".env").get(
        "LIGHTNING_DATA_DIR"
    )
    if not location:
        pytest.skip("未设置本机数据路径，仅跳过数据访问检查")
    base = ROOT / location
    for name in (
        "lightning_points_202606",
        "weather_1h_2km",
        "grid_2km",
        "lines",
        "towers",
        "faults",
        "measures_library",
        "regulations_index",
    ):
        path = base / f"{name}.csv"
        with path.open(encoding="utf-8-sig") as stream:
            assert "," in stream.readline() and stream.readline().strip(), name


def test_graph_and_memory(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    from langchain_core.tools import tool
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    import_module("langchain_openai")

    @tool
    def increment(value: int) -> int:
        """Increment a synthetic counter."""
        return value + 1

    class State(TypedDict, total=False):
        count: int
        message: str

    def run_tool(state: State):
        return {"count": increment.invoke({"value": state.get("count", 0)})}

    child = StateGraph(State)
    child.add_node("tool", run_tool)
    child.add_edge(START, "tool")
    child.add_edge("tool", END)

    parent = StateGraph(State)
    parent.add_node("child", child.compile())
    parent.add_edge(START, "child")
    parent.add_edge("child", END)
    graph = parent.compile(checkpointer=InMemorySaver())

    def turn(thread_id: str):
        return graph.invoke({"message": "test"}, {"configurable": {"thread_id": thread_id}})

    assert [turn(key)["count"] for key in ("a", "a", "b")] == [1, 2, 1]


def test_fastapi_sse():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sse_starlette.sse import EventSourceResponse

    import_module("uvicorn")
    app = FastAPI()

    @app.get("/test")
    async def endpoint():
        async def sample():
            for t in ("00:00", "00:15"):
                yield {"event": "test", "data": t}

        return EventSourceResponse(sample())

    with TestClient(app) as client:
        response = client.get("/test")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = [line for line in response.text.splitlines() if line.startswith("data:")]
        assert events == ["data: 00:00", "data: 00:15"]
