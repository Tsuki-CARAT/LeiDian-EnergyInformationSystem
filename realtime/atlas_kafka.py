"""Same-origin adapter for the bounded, verified June Kafka/Flink runs."""
import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
import re

import httpx
from fastapi import Query, Request
from sse_starlette.sse import EventSourceResponse

from realtime.observations import observation_provider
from realtime.kafka_producer import sha256_file

from realtime.kafka_month import DAYS


def require(ok):
    if not ok:
        raise ValueError("Kafka/Flink 窗口与本地观测不一致")


def signatures(events):
    return Counter((datetime.fromisoformat(e["event_time"]), e["cell_id"], e["current_ka"],
                    e.get("stroke_type")) for e in events if e["in_grid"])


def validated_frames(body, provider, day):
    """Reject partial batches, including identical totals with different individual events."""
    provider.check_snapshot()
    source = provider.capabilities()
    packets = []
    for block in body.replace("\r\n", "\n").strip().split("\n\n"):
        kind, payload = block.split("\n", 1)
        require(kind.startswith("event: ") and payload.startswith("data: "))
        packets.append((kind[7:], json.loads(payload[6:])))
    require(len(packets) == 194 and packets[0][0] == "status" and packets[-1][0] == "complete")
    meta = packets[0][1]
    require(day in DAYS and meta["day"] == day and meta["storage"] == "verified_kafka_export"
            and re.fullmatch(r"atlas-june-[a-f0-9]{32}-" + day, meta["run_id"]))
    # observation_provider verifies the normalized file, Kafka hashes its original bytes.
    require(meta["status"] == "ready" and meta["source_sha256"] == sha256_file(provider.path)
            and meta["data_version"] == source["data_version"] and meta["window_count"] == 96
            and packets[-1][1] == {"status": "complete", "window_count": 96})
    frames = []
    for i in range(96):
        (kind, grid), (tag, msg) = packets[2*i+1:2*i+3]
        local = provider.day_frame(day, i)
        obs = msg["observation"]
        require(kind == "frame" and tag == "observation" and grid["window_complete"] is True
                and grid["run_id"] == meta["run_id"] and grid["window_index"] == msg["frame_index"] == i
                and msg["is_mock"] is False and msg["frame_time"] == obs["frame_time"]
                and datetime.fromisoformat(grid["window_start"]) == datetime.fromisoformat(msg["frame_time"])
                == datetime.fromisoformat(local["frame_time"])
                and datetime.fromisoformat(grid["window_end"]) == datetime.fromisoformat(local["window_end"]))
        require(signatures(obs["events"]) == signatures(local["events"])
                and all(obs["summary"][key] == local["summary"][key]
                        for key in ("in_grid_count", "out_of_grid_count", "positive_count", "negative_count",
                                    "max_abs_current_ka")))
        counts, peaks = [0]*4615, [None]*4615
        for e in obs["events"]:
            cell = e["cell_id"]
            require(e["in_grid"] is True and 0 <= cell < 4615)
            counts[cell] += 1
            peaks[cell] = max(peaks[cell] or 0, abs(e["current_ka"]))
        require(grid["count_grid"] == counts and grid["peak_grid"] == peaks
                and grid["event_count"] == len(obs["events"]))
        frames.append(dict(msg, transport="kafka_flink", run_id=meta["run_id"]))
    provider.check_snapshot()
    return frames


def install(app, gateway):
    @app.get("/api/dashboard/stream-source")
    def stream_source():
        return {"mode": "kafka_flink", "day": "2026-06-15", "days": DAYS, "storage": "verified_kafka_export"}

    @app.get("/api/dashboard/kafka-replay")
    async def replay(request: Request, day: str, start: int = Query(0, ge=0, lt=96),
                     speed: float = Query(1, ge=.1, le=100, allow_inf_nan=False),
                     loop: int = Query(0, ge=0, le=1)):
        async def events():
            from realtime.replay_gateway import event
            cursor = start
            try:
                require(day in DAYS)
                async with httpx.AsyncClient(timeout=100, trust_env=False) as client:
                    while True:
                        response = await client.get(gateway + "/june/sse", params={"day": day})
                        response.raise_for_status()
                        source = await asyncio.to_thread(observation_provider)
                        frames = await asyncio.to_thread(validated_frames, response.text, source, day)
                        for msg in frames[cursor:]:
                            if await request.is_disconnected():
                                return
                            source.check_snapshot()
                            yield event("frame", dict(msg, replay_ts=datetime.now(timezone.utc).isoformat()))
                            await asyncio.sleep(.8 / speed)
                        if not loop:
                            yield event("end", {"status": "ended", "clear_observation": True})
                            return
                        cursor = 0
            except Exception:
                import logging
                logging.getLogger("uvicorn.error").exception("Kafka replay unavailable")
                yield event("end", {"status": "source_changed", "clear_observation": True})
        return EventSourceResponse(events(), headers={"Cache-Control": "no-store"}, send_timeout=15)
