"""Windows double-click entry points. Only the Kafka profile touches Docker."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
HTTP = build_opener(ProxyHandler({}))
GATEWAY = "http://127.0.0.1:28877"
COMPOSE = ["docker", "compose", "-p", "lightning-stream", "-f", "realtime/kafka-flink/compose.yaml"]
PORTS = {"local": 8876, "kafka_flink": 8877}


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def read_json(url, timeout=5):
    with HTTP.open(url, timeout=timeout) as response:
        return json.load(response)


def wait_ready(check, label, child=None, limit=120):
    until = time.monotonic() + limit
    while time.monotonic() < until:
        if child and child.poll() is not None:
            raise RuntimeError(f"{label} 提前退出，请查看上方错误。")
        try:
            if check():
                return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError(f"等待 {label} 就绪超时，请检查上方日志。")


def ensure_build(kafka):
    dist = ROOT / "dashboard/dist"
    index = dist / "index.html"
    if index.is_file() and (not kafka or index.stat().st_mtime_ns >= (ROOT / "dashboard/src/atlas/Atlas.vue").stat().st_mtime_ns):
        assets = [dist / p for p in re.findall(r'(?:src|href)="/(assets/[^"]+)"', index.read_text("utf8"))]
        if assets and all(p.is_file() for p in assets) and (
            not kafka or any(p.suffix == ".js" and b"kafka-replay" in p.read_bytes() for p in assets)
        ):
            return
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise RuntimeError("大屏需要构建，请安装 Node.js 和 npm。")
    if not (ROOT / "dashboard/node_modules/vite/bin/vite.js").is_file():
        subprocess.run([npm, "--prefix", "dashboard", "ci"], check=True)
    subprocess.run([npm, "--prefix", "dashboard", "run", "build", "--", "--emptyOutDir=false"], check=True)


def ensure_stack():
    if not shutil.which("docker"):
        raise RuntimeError("Kafka 版需要 Docker Desktop，请安装并启动。")
    print("检查 Docker Desktop 和 lightning-stream 容器…", flush=True)
    def docker_ready():
        return subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                              capture_output=True, timeout=15).returncode == 0
    if not docker_ready():
        desktop = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker/Docker/Docker Desktop.exe"
        if not desktop.is_file():
            raise RuntimeError("请先启动 Docker Desktop，再双击 Kafka 版。")
        os.startfile(str(desktop))
        wait_ready(docker_ready, "Docker Desktop", limit=180)
    services = subprocess.check_output([*COMPOSE, "ps", "--status", "running", "--services"], text=True)
    if not {"kafka", "jobmanager", "taskmanager"}.issubset(services.split()):
        subprocess.run([*COMPOSE, "up", "-d", "--no-recreate", "--wait", "--wait-timeout", "150"], check=True)
    wait_ready(lambda: read_json("http://127.0.0.1:28081/overview").get("taskmanagers", 0) > 0,
               "Flink TaskManager")


def check_gateway(batch):
    from realtime.kafka_recovery import topics
    print("核对 Kafka/Flink 观测与窗口，请稍候…", flush=True)
    try:
        snap = read_json(GATEWAY + "/snapshot", 100)
    except OSError as error:
        raise RuntimeError(f"28877 网关不可用，请检查 Docker 和 Kafka 历史批次是否已过期。{error}") from error
    if not (snap.get("run_id") == batch + "-2026-06-15" and snap.get("status") == "ready" and snap.get("observation_count") == 96
            and snap.get("window_count") == 96 and snap.get("prediction", {}).get("is_mock") is False
            and snap.get("prediction_topic") == topics(batch)["prediction"]
            and snap.get("events_topic") == "lightning-events-step6-" + batch
            and snap.get("window_topic") == "lightning-windows-step6-" + batch):
        raise RuntimeError("28877 网关批次或数据不匹配，请检查 topic 和 --events-topic。")
    print("Kafka/Flink 历史回放就绪，6 月 1 日至 30 日，每日 96 帧。", flush=True)


def monthly_dashboard(url):
    from realtime.kafka_month import DAYS
    source = read_json(url + "api/dashboard/stream-source")
    return source.get("mode") == "kafka_flink" and source.get("days") == list(DAYS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=PORTS)
    parser.add_argument("--no-open", action="store_true", help="仅启动或复用服务")
    args = parser.parse_args()
    os.chdir(ROOT)
    port = PORTS[args.mode]
    kafka = args.mode == "kafka_flink"
    url = f"http://127.0.0.1:{port}/"
    target = url + ("?source=kafka_flink&live=1#atlas" if kafka else "")
    ensure_build(kafka)
    from scripts.serve_dashboard import running_dashboard
    occupied = listening(port)
    if occupied:
        # Read the planner name only. Keep agent credentials out of Docker and the gateway.
        from dotenv import dotenv_values
        key = "LIGHTNING_AGENT_PLANNER"
        planner = (os.getenv(key) or dotenv_values(ROOT / ".env", interpolate=False).get(key) or "rule").strip().lower()
        if not running_dashboard(url, planner) or (kafka and
                not monthly_dashboard(url)):
            raise RuntimeError(f"{port} 已占用且与当前配置不符。请关闭该端口上的旧服务后重试。")
        month = ROOT / "results/forecast_history/june-2026/month.json"
        if month.is_file():
            published = json.loads(month.read_text(encoding="utf8"))
            expected = (published["stop"] - published["start"]) * sum(
                item["heads"] for item in published["products"].values()
            )
            catalog = read_json(url + "api/dashboard/catalog", timeout=30)["data"]
            total = sum(row["frames"] for row in catalog["forecast_ranges"])
            if total != expected:
                raise RuntimeError(
                    f"{port} 的旧服务只加载了 {total} 组预测，应为 {expected} 组。"
                    "请关闭对应的大屏服务后重新启动。"
                )
    gateway = None
    try:
        if kafka:
            from realtime.kafka_recovery import startup_lock, topics
            from realtime.kafka_month import ensure_month
            ensure_stack()
            with startup_lock():
                if listening(28877) and read_json(GATEWAY + "/atlas-managed").get("version") != 2:
                    raise RuntimeError("28877 已被其他服务占用，请检查原网关。")
                batch = ensure_month()
                names = topics(batch)
                if not listening(28877):
                    gateway = subprocess.Popen([
                        sys.executable, "-m", "realtime.kafka_gateway", "--atlas-managed",
                        "--window-topic", names["windows"], "--events-topic", names["events"],
                        "--prediction-topic", names["prediction"], "--port", "28877",
                    ])
                    wait_ready(lambda: listening(28877), "Kafka 网关", gateway, 180)
                check_gateway(batch)
        print(f"雷迹 {args.mode}  {target}", flush=True)
        if occupied:
            if not args.no_open:
                webbrowser.open(target)
            if gateway:
                print("此窗口正在提供网关服务，请保持开启。")
                gateway.wait()
            return
        from scripts import serve_dashboard
        sys.argv = ["serve_dashboard", "--port", str(port), "--data-source", args.mode]
        if not args.no_open:
            sys.argv.append("--open")
        serve_dashboard.main()
    finally:
        if gateway and gateway.poll() is None:
            gateway.terminate()
            gateway.wait(timeout=10)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(f"启动失败，{error}") from None
