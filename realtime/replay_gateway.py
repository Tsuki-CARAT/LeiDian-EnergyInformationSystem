"""Loopback-only FastAPI entry point for the M5/M6 integration demo."""

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from time import perf_counter
from typing import Literal

from fastapi import FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette.sse import EventSourceResponse

from agent import forecast_verification, local_forecasts
from agent.data_provider import (
    COUNT,
    HISTORY_MINUTES,
    DataError,
    ToolInputError,
    align,
    data_source,
    parse_time,
    provider,
)
from agent.forecast import HEAD_COUNTS, Product, Selection
from agent.openai_planner import configured_planner
from agent.planner import TIME, requests_current
from realtime.clarifications import Confirmation, confirm, offer
from realtime.dashboard import router as dashboard_router
from realtime.history import ReplayBinding, assemble, bind_reply
from realtime.observations import ObservationDataError, observation_provider
from scripts.agent_tools import TOOL_SCHEMAS, execute_tool
from scripts.lightning_agent import run_agent

app = FastAPI(title="雷电研判 · 本地联调", version="1.0.0")
app.include_router(dashboard_router)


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
def page(live: str = "0"):
    if os.getenv("LIGHTNING_DASHBOARD") == "1":
        return FileResponse(
            Path(__file__).resolve().parents[1] / "dashboard/dist/index.html",
            headers={"Cache-Control": "no-store"},
        )
    if live == "1" and data_source() == "local":
        return history_page()
    return FileResponse(Path(__file__).with_name("demo.html"))


@app.get("/history", include_in_schema=False)
def history_page():
    return FileResponse(Path(__file__).with_name("history.html"))


@app.get("/history.js", include_in_schema=False)
def history_script():
    return FileResponse(Path(__file__).with_name("history.js"), media_type="text/javascript")


@app.get("/api/knowledge/{code}")
def knowledge_document(code: str):
    from agent.decision import pdf_path

    path = pdf_path(code)
    if not path:
        return Response(status_code=404)
    return FileResponse(
        path, media_type="application/pdf", headers={"X-Content-Type-Options": "nosniff"}
    )


@app.get("/api/tools")
def schemas():
    planner = configured_planner()
    return {
        "data_source": data_source(),
        "planner": planner if planner in ("rule", "openai", "deepseek") else "invalid",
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


class ObservationWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    time: str | None = Field(None, max_length=100)
    line_id: str | None = Field(None, pattern=r"^(?:FDR-|MOCK-LINE-)[A-Z0-9_-]{1,90}$")
    needs_line: bool = False
    calendar_day: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    minutes: int | None = Field(None, ge=-HISTORY_MINUTES, le=HISTORY_MINUTES)
    end_time: str | None = Field(None, max_length=100)
    end_day: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class PendingEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    field: Literal["start", "end"]
    value: str = Field(min_length=1, max_length=100)
    only: bool = False
    index: int | None = Field(None, ge=0, le=4)


class CompositeRequest(BaseModel):
    """Only user selections cross turns. Rebuild all tool calls on the server."""

    model_config = ConfigDict(extra="forbid", strict=True)
    history_line: str = Field(pattern=r"^(?:全域|FDR-[A-Z0-9_-]{1,90})$")
    forecast_line: str | None = Field(None, pattern=r"^FDR-[A-Z0-9_-]{1,90}$")
    kind: Literal["line", "report", "rank", "grid", "measures"] | None = None
    cell_id: int | None = Field(None, ge=0, le=4614)
    limit: int | None = Field(None, ge=1, le=20)
    measure_query: str | None = Field(None, min_length=1, max_length=600)
    stage: Literal["forecast", "history"]
    measures: bool
    report: bool
    history_query: str | None = Field(None, min_length=1, max_length=600)
    forecast_time: str | None = Field(None, max_length=100)
    product: Product | None = None
    head: int | None = Field(None, ge=1, le=24)
    lookback: int | None = Field(None, ge=1, le=HISTORY_MINUTES)


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    memory_id: str | None = Field(None, pattern="^[a-f0-9]{32}$")
    intent: Literal[
        "", "line", "adaptive_line", "grid", "joint", "measures", "rank", "report", "lightning"
    ] = ""
    time: str | None = Field(None, max_length=100)
    start_time: str | None = Field(None, max_length=100)
    end_time: str | None = Field(None, max_length=100)
    end_day: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    pending_scope: Literal["area", "line", "both"] | None = None
    pending_previous_hour: bool = False
    pending_lookback: bool = False
    result_limit: int | None = Field(None, ge=1, le=20)
    observation_minutes: int | None = Field(None, ge=-HISTORY_MINUTES, le=HISTORY_MINUTES)
    suggested_time: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
    issue_day: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    both_scopes: bool = False
    observation_windows: list[ObservationWindow] | None = Field(None, min_length=1, max_length=5)
    pending_edit: PendingEdit | None = None
    pending_compare: bool = False
    detail_order: Literal["time", "peak", "latest"] | None = None
    detail_sign: Literal["正闪", "负闪"] | None = None
    detail_limited: bool | None = None
    detail_size: int | None = Field(None, ge=1, le=20)
    detail_page: int | None = Field(None, ge=1, le=100000)
    pending_check: bool = False
    checked_window: bool = False
    requested_time: str | None = Field(None, max_length=100)
    clock_end: str | None = Field(None, pattern=r"^\d{2}:\d{2}$")
    issue_clock: str | None = Field(None, pattern=r"^\d{1,2}:\d{2}$")
    batch_lines: list[str] | None = Field(None, min_length=2, max_length=20)
    batch_measures: bool = False
    decision_tasks: list[Literal["history", "forecast", "measures", "report"]] | None = Field(
        None, min_length=1, max_length=4
    )
    composite_request: CompositeRequest | None = None
    line_id: str | None = Field(None, max_length=100)
    cell_id: int | None = Field(None, ge=0, le=4614)
    product: Product | None = None
    head: int | None = Field(None, ge=1, le=24)
    valid_start: str | None = Field(None, max_length=100)
    valid_end: str | None = Field(None, max_length=100)
    replay_binding: ReplayBinding | None = None


class ReplaySelection(Selection):
    line_id: str | None = Field(None, pattern=r"^FDR-[A-Z0-9_-]{1,90}$")
    sidecar_sha256: local_forecasts.Digest | None = None


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    message: str = Field(min_length=1, max_length=500)
    context: Context = Field(default_factory=Context)
    current_frame: str | None = Field(None, max_length=100)
    replay: ReplaySelection | None = None
    screen: (
        Literal[
            "snapshot",
            "following",
            "connecting",
            "history",
            "forecast",
            "ended",
            "disconnected",
            "stopped",
        ]
        | None
    ) = None
    max_iterations: int = Field(6, ge=1, le=20)

    def asks_current(self):
        if not requests_current(self.message):
            return False
        stamp = TIME.search(self.message)
        if not stamp:
            return True
        # A timestamp restating the playing frame must not bypass its version check.
        try:
            return self.current_frame is not None and parse_time(stamp[0]) == parse_time(
                self.current_frame
            )
        except ToolInputError:
            return False


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    time: str = Field(min_length=16, max_length=100)
    line_id: str | None = Field(None, min_length=1, max_length=100)
    forecast: Selection | None = None
    top_n: int = Field(3, ge=1, le=20)
    lookback_minutes: int = Field(ge=1, le=HISTORY_MINUTES)
    is_mock: bool
    report_id: str | None = Field(None, pattern="^[a-f0-9]{64}$")
    sidecar_sha256: str | None = Field(None, max_length=100)


@app.post("/api/report/docx", response_class=Response)
def download_report(body: ReportRequest):
    """Rebuild from local verified inputs only. Never trust client-supplied prose."""
    from agent.report_docx import render_docx
    from agent.warning_report import make_report

    if body.is_mock != (data_source() == "mock"):
        return JSONResponse({"error": "数据模式已变化，请重新生成报告。"}, status_code=409)
    result = execute_tool(
        "build_report",
        body.model_dump(include={"time", "line_id", "forecast", "top_n", "lookback_minutes"}),
    )
    if not result["ok"]:
        return JSONResponse({"error": result["error"]}, status_code=422)
    d = result["data"]
    if (body.report_id and d["report_id"] != body.report_id) or (
        body.sidecar_sha256 and d.get("sidecar_sha256") != body.sidecar_sha256
    ):
        return JSONResponse(
            {"error": "本地数据或报告内容已变更，请重新生成报告后再下载。"}, status_code=409
        )
    return Response(
        render_docx(make_report(d, d["evidence"])),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'attachment; filename="lightning-report.docx"',
        },
    )


@app.post("/api/chat")
def chat(body: Question | Confirmation, request: Request):
    if "application/x-ndjson" in request.headers.get("accept", ""):
        return StreamingResponse(
            chat_events(body, ndjson=True),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    return respond(body)


def respond(body, progress=None, emit=None):
    if isinstance(body, Confirmation):
        message, previous = confirm(body)
        body = Question(message=message, context=previous)
    original = body.context.model_dump(exclude_none=True, exclude_defaults=True)
    context = {key: value for key, value in original.items() if key != "replay_binding"}
    binding = body.context.replay_binding
    view = body.replay
    # Freeze UI defaults at send time only on a fresh request for the playing frame.
    # An ordinary change of line must keep the previous issue time, head and window.
    current = body.asks_current()
    if current:
        binding = None
    elif binding and (
        data_source() != "local" or not binding.matches(context.get("time"), context)
    ):
        raise ToolInputError("回放版本与上次查询的起报、产品或预测头不一致，请重新选择当前帧。")
    if body.screen in ("ended", "disconnected", "stopped", "connecting") and body.current_frame:
        raise ToolInputError("回放已停止，请清除旧帧并重新选择。")
    if current and view:
        if data_source() != "local" or view.head > HEAD_COUNTS[view.product]:
            raise ToolInputError("请核对本地历史回放模式、产品和预测头。")
        context.update(product=view.product, head=view.head)
        if view.line_id:
            context.update(line_id=view.line_id, cell_id=None, selected_line=True)
        if "sidecar_sha256" in view.model_fields_set and body.current_frame:
            try:
                frame = parse_time(body.current_frame)
            except ToolInputError:
                frame = None  # The planner asks for a valid frame in this case.
            if frame and frame == align(frame):
                binding = ReplayBinding(
                    frame_time=frame.isoformat(), **view.model_dump(exclude={"line_id"})
                )
    result = run_agent(
        body.message,
        context=context,
        current_frame=body.current_frame,
        screen=body.screen,
        max_iterations=body.max_iterations,
        progress=progress,
        emit=emit,
    )
    if binding and result.get("action") == "verification":
        for row in result["trace"]:
            meta = row["result"].get("data", {}).get("verification", {}).get("meta")
            if (
                meta
                and binding.matches(meta.get("frame_time"), meta)
                and meta.get("sidecar_sha256") != binding.sidecar_sha256
            ):
                raise DataError("大屏预测版本已变化，请重新载入后校验。")
    if binding or (current and view):
        bind_reply(result, binding)
    if current and result["outcome"] in ("error", "limit", "refused"):
        result["context"] = original
    if result.get("clarification"):
        result["resume_context"] = original
        if (
            current
            and not result["effective_scope"]
            and result["clarification"]["kind"] == "rephrase"
        ):
            result["context"] = original
        offer(result)
    return result


@app.post("/api/chat/stream")
async def chat_stream(body: Question | Confirmation):
    """Run the same graph once, relaying live lifecycle events, then one verified answer."""

    return EventSourceResponse(
        chat_events(body), headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )


async def chat_events(body, *, ndjson=False):
    """Run one turn for either the dashboard NDJSON or the public SSE protocol."""
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    stopped = Event()
    start = perf_counter()
    sequence = 0

    class Disconnected(asyncio.CancelledError):
        pass

    def push(kind, payload):
        nonlocal sequence
        if stopped.is_set():
            raise Disconnected
        sequence += 1
        packet = dict(payload, seq=sequence, elapsed_ms=round((perf_counter() - start) * 1000, 2))
        loop.call_soon_threadsafe(queue.put_nowait, (kind, packet))

    # Keep the terminal review until the answer and its trace are finalized.
    # Otherwise serialization races final_answer and the last row can differ
    # between the NDJSON review event and the completed response.
    pending_review = []

    def flush_review(final=None):
        for packet in pending_review:
            kind = packet.pop("type")
            if final is not None and kind == "review":
                packet["row"] = final["trace"][-1]
            push(kind, packet)
        pending_review.clear()

    def dashboard_event(packet):
        if packet["type"] == "review" or (pending_review and packet["type"] == "answering"):
            pending_review.append(packet)
            return
        flush_review()
        kind = packet.pop("type")
        push(kind, packet)

    def run():
        try:
            try:
                result = (
                    respond(body, emit=dashboard_event) if ndjson else respond(body, progress=push)
                )
            except (DataError, ToolInputError) as exc:
                push("error", {"error": str(exc)})
            except Exception:
                push("error", {"error": "问答处理失败，请检查本地服务和数据配置。"})
            else:
                flush_review(result)
                push("final", {"result": result})
        except Disconnected:
            return

    worker = asyncio.create_task(asyncio.to_thread(run))
    try:
        while True:
            kind, payload = await queue.get()
            if ndjson:
                yield (
                    json.dumps(dict(type=kind, **payload), ensure_ascii=False, allow_nan=False)
                    + "\n"
                )
            else:
                yield event(kind, payload)
            if kind in ("final", "error"):
                break
    finally:
        stopped.set()
        worker.cancel()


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
    request: Request, source, day: str, start: int, speed: float, loop: bool, selection=None
):
    """Independent cursors for the #36 observation and #21 combined streams."""
    index = start
    mode = "observation_replay" if selection is None else "historical_replay"
    clear = dict(clear_observation=True, observation=None)
    if selection is not None:
        clear.update(clear_forecast=True, forecast=None, current_frame=None)
    pending_end = None
    while not await request.is_disconnected():
        try:
            if pending_end:
                # Only the combined stream waits here. The page clears both layers on end.
                await asyncio.to_thread(source.check_snapshot)
                yield pending_end
                return
            frame, fields = await asyncio.to_thread(assemble, source, day, index, selection)
        except ObservationDataError:
            yield event(
                "end",
                dict(
                    mode=mode,
                    status="source_changed",
                    **clear,
                    error="观测源已变更或不可用，请清空当前观测，重新校验后再连接。",
                ),
            )
            return
        common = dict(
            mode=mode,
            is_mock=False,
            source_kind="csv_historical_observation",
            frame_index=index,
            frame_count=96,
            frame_time=frame["frame_time"],
            progress=(index + 1) / 96,
            replay_ts=datetime.now(timezone.utc).isoformat(),
        )
        yield event("frame", dict(common, status="playing", observation=frame, **fields))
        index = (index + 1) % 96
        if not index and not loop:
            pending_end = event("end", dict(common, status="ended", **clear))
            if selection is None:
                yield pending_end
                return
        await asyncio.sleep(0.8 / speed)


@app.get("/api/replay", response_class=EventSourceResponse)
async def replay(
    request: Request,
    speed: float = Query(1, ge=0.1, le=100, allow_inf_nan=False),
    start: int = Query(0, ge=0, lt=COUNT),
    loop: int = Query(0, ge=0, le=1),
    day: str | None = None,
    product: Product | None = None,
    head: int | None = Query(None, ge=1, le=24),
):
    if data_source() == "local":
        if (product is None) != (head is None):
            raise ToolInputError("产品和预测头须同时指定。")
        selection = dict(product=product or "1h_3h", head=head or 2)
        if selection["head"] > HEAD_COUNTS[selection["product"]]:
            raise ToolInputError("预测头超出该产品范围。")
        return await historical_stream(
            request, "2026-06-15" if day is None else day, start, speed, loop, selection
        )
    if any(value is not None for value in (day, product, head)):
        raise ToolInputError("指定历史日或预测产品需要 local 模式，不允许回退到模拟数据。")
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
    return await historical_stream(request, day, start, speed, loop)


async def historical_stream(request, day, start, speed, loop, selection=None):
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
        observation_replay_events(request, source, day, start, speed, bool(loop), selection),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        send_timeout=15,
    )
