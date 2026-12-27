"""Loopback-only FastAPI entry point for the M5/M6 integration demo."""

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette.sse import EventSourceResponse

from agent import forecast_verification, local_forecasts
from agent.data_provider import COUNT, DataError, ToolInputError, data_source, provider
from agent.forecast import Product
from agent.openai_planner import configured_planner
from realtime.observations import ObservationDataError, observation_provider
from scripts.agent_tools import TOOL_SCHEMAS, execute_tool
from scripts.lightning_agent import run_agent

app = FastAPI(title="雷电研判 · 本地联调", version="1.0.0")


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse(
        status_code=422,
        content={
            "ok": False,
            "error": "参数错误。请检查问题、上下文、倍速 0.1–100、起始帧 0–95 和循环开关 0/1。",
        },
    )


@app.exception_handler(DataError)
@app.exception_handler(ToolInputError)
async def unavailable(request, exc):
    return JSONResponse(
        status_code=503 if isinstance(exc, DataError) else 422,
        content={"ok": False, "error": str(exc)},
    )


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(Path(__file__).with_name("demo.html"))


@app.get("/api/tools")
def schemas():
    planner = configured_planner()
    return {
        "data_source": data_source(),
        "planner": planner if planner in ("rule", "openai") else "invalid",
        "tools": TOOL_SCHEMAS,
        "output_scope": "工具成功返回的 data 字段",
        "success_fields": ["ok", "tool", "query", "data", "sources", "caveats", "summary"],
        "error_fields": ["ok", "tool", "error"],
    }


@app.get("/api/forecast")
def forecast_frame(response: Response, time: str, product: Product, head: int = Query(ge=1, le=24)):
    """One verified local field. Never expose legacy risk_probability as an M4 score."""
    response.headers["Cache-Control"] = "no-store"
    return local_forecasts.dashboard(time, {"product": product, "head": head})


@app.get("/api/forecast/verification")
def forecast_audit(
    response: Response,
    time: str,
    product: Product,
    head: int = Query(ge=1, le=24),
    sidecar_sha256: str | None = Query(None, pattern="^[0-9a-f]{64}$"),
):
    """Post-event comparison only. Keep observations out of the planner's seven tools."""
    response.headers["Cache-Control"] = "no-store"
    return forecast_verification.verify_window(
        time, {"product": product, "head": head}, sidecar_sha256
    )


@app.get("/api/capabilities")
def capabilities():
    return execute_tool("get_data_capabilities", {})


@app.get("/api/observations/capabilities")
def observation_capabilities():
    """Report the configured historical observation source independently of forecasts."""
    try:
        source = observation_provider()
        return {"ok": True, "data": source.capabilities()}
    except ObservationDataError as exc:
        return {"ok": False, "status": "not_configured", "error": str(exc)}


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    intent: Literal[
        "", "line", "adaptive_line", "grid", "joint", "measures", "rank", "report", "lightning"
    ] = ""
    time: str | None = Field(None, max_length=100)
    start_time: str | None = Field(None, max_length=100)
    end_time: str | None = Field(None, max_length=100)
    pending_scope: Literal["area", "line", "both"] | None = None
    pending_previous_hour: bool = False
    line_id: str | None = Field(None, max_length=100)
    cell_id: int | None = Field(None, ge=0, le=4614)
    product: Product | None = None
    head: int | None = Field(None, ge=1, le=24)
    valid_start: str | None = Field(None, max_length=100)
    valid_end: str | None = Field(None, max_length=100)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    message: str = Field(min_length=1, max_length=500)
    context: Context = Field(default_factory=Context)
    current_frame: str | None = Field(None, max_length=100)
    max_iterations: int = Field(6, ge=1, le=20)


def answer(body: Question, emit=None):
    return run_agent(
        body.message,
        context=body.context.model_dump(),
        current_frame=body.current_frame,
        max_iterations=body.max_iterations,
        emit=emit,
    )


async def chat_events(body):
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    start = loop.time()

    def publish(event):
        loop.call_soon_threadsafe(queue.put_nowait, event)

    def run():
        try:
            result = answer(body, publish)
            publish(dict(type="final", result=result, elapsed_ms=round((loop.time()-start)*1000)))
        except (DataError, ToolInputError) as exc:
            publish(dict(type="error", error=str(exc)))
        except Exception:
            publish(dict(type="error", error="研判服务异常，本轮已中止。"))

    task = asyncio.create_task(asyncio.to_thread(run))
    try:
        while True:
            event = await queue.get()
            yield json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n"
            if event["type"] in ("final", "error"):
                break
    finally:
        task.cancel()


@app.post("/api/chat")
def chat(body: Question, request: Request):
    if "application/x-ndjson" in request.headers.get("accept", ""):
        return StreamingResponse(
            chat_events(body), media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    return answer(body)


@app.get("/api/tools/{name}")
def schema(name: str):
    if name not in TOOL_SCHEMAS:
        return JSONResponse(
            status_code=404, content={"ok": False, "tool": name, "error": "工具未注册。"}
        )
    return TOOL_SCHEMAS[name]


@app.post("/api/tools/{name}")
def call(name: str, args: dict):
    return execute_tool(name, args)


def event(kind: str, payload: dict):
    return {"event": kind, "data": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}


async def replay_events(request: Request, source, start: int, speed: float, loop: bool):
    """Each connection owns its cursor. A repeated pass restarts at frame zero."""
    index = start
    while not await request.is_disconnected():
        frame = source.frame(index)
        common = dict(
            mode="replay",
            is_mock=True,
            frame_index=index,
            frame_count=COUNT,
            frame_time=frame["frame_time"],
            progress=(index + 1) / COUNT,
            replay_ts=datetime.now(timezone.utc).isoformat(),
        )
        yield event("frame", dict(common, status="playing", frame=frame))
        index += 1
        if index == COUNT:
            if not loop:
                yield event("end", dict(common, status="ended"))
                return
            index = 0
        await asyncio.sleep(0.8 / speed)


async def observation_replay_events(
    request: Request, source, day: str, start: int, speed: float, loop: bool
):
    """Stream historical observation windows without attaching mock forecasts."""
    index = start
    while not await request.is_disconnected():
        try:
            await asyncio.to_thread(source.check_snapshot)
        except ObservationDataError:
            yield event(
                "end",
                dict(
                    mode="observation_replay",
                    status="source_changed",
                    clear_observation=True,
                    observation=None,
                    error="观测源已变更或不可用，请清空当前观测，重新校验后再连接。",
                ),
            )
            return
        frame = source.day_frame(day, index)
        common = dict(
            mode="observation_replay",
            is_mock=False,
            source_kind="csv_historical_observation",
            frame_index=index,
            frame_count=96,
            frame_time=frame["frame_time"],
            progress=(index + 1) / 96,
            replay_ts=datetime.now(timezone.utc).isoformat(),
        )
        yield event("frame", dict(common, status="playing", observation=frame))
        index += 1
        if index == 96:
            if not loop:
                yield event(
                    "end", dict(common, status="ended", clear_observation=True, observation=None)
                )
                return
            index = 0
        await asyncio.sleep(0.8 / speed)


@app.get("/api/replay", response_class=EventSourceResponse)
async def replay(
    request: Request,
    speed: float = Query(1, ge=0.1, le=100, allow_inf_nan=False),
    start: int = Query(0, ge=0, lt=COUNT),
    loop: int = Query(0, ge=0, le=1),
):
    source = provider()
    return EventSourceResponse(
        replay_events(request, source, start, speed, bool(loop)),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        send_timeout=15,
    )


@app.get("/api/observations/replay", response_class=EventSourceResponse)
async def observations_replay(
    request: Request,
    day: str = Query("2026-06-01"),
    speed: float = Query(1, ge=0.1, le=100, allow_inf_nan=False),
    start: int = Query(0, ge=0, lt=96),
    loop: int = Query(0, ge=0, le=1),
):
    try:
        source = await asyncio.to_thread(observation_provider)
    except ObservationDataError as exc:
        return JSONResponse(
            status_code=503, content={"ok": False, "status": "not_configured", "error": str(exc)}
        )
    try:
        source.validate_day(day)
    except ObservationDataError as exc:
        return JSONResponse(
            status_code=422, content={"ok": False, "status": "invalid_request", "error": str(exc)}
        )
    return EventSourceResponse(
        observation_replay_events(request, source, day, start, speed, bool(loop)),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        send_timeout=15,
    )
