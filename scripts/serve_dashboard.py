"""Serve the built Vue dashboard and verified local API on one loopback port."""

import argparse
import os
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    os.environ["LIGHTNING_DATA_SOURCE"] = "local"
    os.environ.setdefault("LIGHTNING_DATA_DIR", "02_原始数据")
    monthly = ROOT / "results/forecast_history/june-2026"
    # A fresh clone contains the lossless LFS parts, not multi-GiB Git blobs.
    if ("LIGHTNING_FORECAST_DIR" not in os.environ
            and (ROOT / "june_artifacts/manifest.json").is_file()
            and any(not (monthly / f"{key}.f32").is_file() for key in ("1h_24", "1h_3h", "3h_8"))):
        from scripts.june_artifacts import restore

        restore(dashboard=True)
    default = monthly if (monthly / "month.json").is_file() else monthly.parent / "2026-06-23"
    os.environ.setdefault("LIGHTNING_FORECAST_DIR", str(default))
    os.environ["LIGHTNING_DASHBOARD"] = "1"
    from realtime.replay_gateway import app

    dist = ROOT / "dashboard/dist"
    if not (dist / "index.html").exists():
        parser.error("请在 dashboard 目录执行 npm ci 和 npm run build。")

    @app.get("/dashboard", include_in_schema=False)
    def dashboard():
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/assets", StaticFiles(directory=dist / "assets"))
    print(f"雷电风险大屏 http://127.0.0.1:{args.port}/dashboard", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
