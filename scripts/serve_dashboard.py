"""Serve the built Vue dashboard and verified local API on one loopback port."""

import argparse
import json
import os
import sys
import webbrowser
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import uvicorn
from dotenv import dotenv_values
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def configure_planner(override=None):
    """Load credentials only in this server process, never into Vite or test runners."""
    values = dotenv_values(ROOT / ".env", interpolate=False)
    key = "LIGHTNING_AGENT_PLANNER"
    mode = (override or os.getenv(key) or values.get(key) or "rule").strip().lower()
    if mode not in ("deepseek", "rule"):
        raise SystemExit("本地大屏仅支持 rule 或 deepseek。")
    os.environ[key] = mode
    if mode == "deepseek":
        os.environ.update(LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
        keys = ["LIGHTNING_AGENT_" + suffix for suffix in ("MODEL", "BASE_URL", "API_KEY")]
        # Never combine credentials and endpoints from different configuration sources.
        if not any(k in os.environ for k in keys):
            os.environ.update({k: values.get(k) or "" for k in keys})
        from agent.deepseek_planner import PlannerError, deepseek_settings

        try:
            deepseek_settings()
        except (PlannerError, ValueError):
            raise SystemExit("请核对同一组 DeepSeek 模型、官方地址与密钥配置。") from None
    return mode


def protect_browser(app, port):
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    origin = f"http://127.0.0.1:{port}"

    @app.middleware("http")
    async def local_browser(request, call_next):
        if request.method == "POST" and (
            request.headers.get("origin", origin) != origin
            or request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none")
            or request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            return JSONResponse({"error": "请从本机问答页面发起请求。"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response


def running_dashboard(url, mode):
    """Reuse a matching local dashboard when the Windows launcher is clicked twice."""
    client = build_opener(ProxyHandler({}))
    try:
        with client.open(url + "api/tools", timeout=3) as response:
            info = json.load(response)
        with client.open(url, timeout=3) as response:
            page = response.read()
    except (OSError, ValueError):
        return False
    return (
        isinstance(info, dict)
        and info.get("data_source") == "local"
        and info.get("planner") == mode
        and page == (ROOT / "dashboard/dist/index.html").read_bytes()
    )


class DashboardServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            webbrowser.open(self.open_url)


def main(*, default_port=8876, planner=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument("--planner", choices=("rule", "deepseek"), default=planner)
    parser.add_argument(
        "--data-source",
        choices=("local", "kafka_flink"),
        default="local",
        help="Atlas 展示数据源。Agent 始终使用本地数据源。",
    )
    parser.add_argument(
        "--kafka-gateway-url",
        default="http://127.0.0.1:28877",
        help="kafka_flink 模式使用的独立网关地址。",
    )
    parser.add_argument("--open", action="store_true", help="就绪后打开完整大屏，已启动则复用")
    args = parser.parse_args()
    mode = configure_planner(args.planner)
    url = f"http://127.0.0.1:{args.port}/"
    if args.open and args.data_source == "local" and running_dashboard(url, mode):
        webbrowser.open(url)
        return
    os.environ["LIGHTNING_ATLAS_DATA_SOURCE"] = args.data_source
    os.environ["LIGHTNING_KAFKA_GATEWAY_URL"] = args.kafka_gateway_url.rstrip("/")
    # Agent tools and chat remain on the verified local source in both modes.
    os.environ["LIGHTNING_DATA_SOURCE"] = "local"
    os.environ.setdefault("LIGHTNING_DATA_DIR", "02_原始数据")
    monthly = ROOT / "results/forecast_history/june-2026"
    key = "LIGHTNING_FORECAST_DIR"
    configured = (os.getenv(key) or dotenv_values(ROOT / ".env", interpolate=False).get(key) or "").strip()
    # The bundled Agent sample index contains just two origins. Both Atlas launchers
    # should use the full published month when it is available.
    if (not configured or (ROOT / configured).resolve() == (ROOT / "results/forecast_exports").resolve()) and (
        (monthly / "month.json").is_file() or (ROOT / "june_artifacts/manifest.json").is_file()
    ):
        os.environ.pop(key, None)
    elif configured:
        os.environ[key] = configured
    # A fresh clone contains the lossless LFS parts, not multi-GiB Git blobs.
    if (
        "LIGHTNING_FORECAST_DIR" not in os.environ
        and (ROOT / "june_artifacts/manifest.json").is_file()
        and any(not (monthly / f"{key}.f32").is_file() for key in ("1h_24", "1h_3h", "3h_8"))
    ):
        from scripts.june_artifacts import restore

        restore(dashboard=True)
    default = monthly if (monthly / "month.json").is_file() else monthly.parent / "2026-06-23"
    os.environ.setdefault("LIGHTNING_FORECAST_DIR", str(default))
    print(f"大屏预测目录 {os.environ[key]}", flush=True)
    os.environ["LIGHTNING_DASHBOARD"] = "1"
    from realtime.replay_gateway import app

    if args.data_source == "kafka_flink":
        from realtime.atlas_kafka import install

        install(app, os.environ["LIGHTNING_KAFKA_GATEWAY_URL"])

    if mode == "deepseek":
        protect_browser(app, args.port)
        from scripts.agent_tools import execute_tool

        # Validate the publication locally. No model request is needed at startup.
        caps = execute_tool("get_data_capabilities", {})
        data = caps.get("data", {})
        ranges = data.get("forecast_ranges", [])
        if (
            not caps["ok"]
            or data.get("forecast_errors")
            or not ranges
            or any(r["stage"] != "frozen" for r in ranges)
        ):
            raise SystemExit("教学数据或冻结预测不可用，请检查 CSV、预测文件和索引。")
        print(
            f"DeepSeek · 本地教学数据 · {sum(r['frames'] for r in ranges)} 组冻结预测", flush=True
        )

    dist = ROOT / "dashboard/dist"
    if not (dist / "index.html").exists():
        parser.error("请在 dashboard 目录执行 npm ci 和 npm run build。")

    @app.get("/dashboard", include_in_schema=False)
    def dashboard():
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/ask", include_in_schema=False)
    def ask():
        return RedirectResponse("/#ask")

    app.mount("/assets", StaticFiles(directory=dist / "assets"))
    print(f"雷迹 · 完整大屏 {url}", flush=True)
    config = uvicorn.Config(app, host="127.0.0.1", port=args.port, access_log=mode != "deepseek")
    server = DashboardServer(config) if args.open else uvicorn.Server(config)
    if args.open:
        server.open_url = url + (
            "?source=kafka_flink&live=1#atlas" if args.data_source == "kafka_flink" else ""
        )
    server.run()


if __name__ == "__main__":
    main()
