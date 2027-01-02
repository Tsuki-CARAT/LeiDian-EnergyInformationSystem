"""Recover only the bounded June 15 Atlas stream. Never truncate or append to old topics."""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import uuid

from realtime import kafka_producer as producer
from realtime.flink_job import step6_scenarios as flink
from realtime.kafka_gateway import GatewayConfig, GatewayState, ConsoleTopicReader

STATE = Path(__file__).resolve().parents[1] / "results/atlas_kafka_batch.json"
DEFAULT = "20261229175029"


def topics(batch):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", batch):
        raise ValueError("无效的 Kafka 批次名")
    return dict(events=f"lightning-events-step6-{batch}", windows=f"lightning-windows-step6-{batch}",
                audit=f"lightning-audit-step6-{batch}",
                prediction=f"risk-predictions-step6-{batch}" if batch.startswith("atlas-") else "risk-predictions")


def selected():
    if STATE.is_file():
        return json.loads(STATE.read_text("utf8"))["batch"]
    return DEFAULT


@contextmanager
def startup_lock():
    # A process exiting unexpectedly also releases this lock.
    import socket
    with socket.socket() as lock:
        try:
            lock.bind(("127.0.0.1", 28879))
            lock.listen(1)
        except OSError as exc:
            raise RuntimeError("另一启动器正在校验 Kafka，或 28879 已被占用。请稍后再试。") from exc
        yield


def offsets(names, when):
    pattern = "^(" + "|".join(names) + ")$"
    raw = flink.docker("exec", flink.KAFKA, "/opt/kafka/bin/kafka-get-offsets.sh",
                       "--bootstrap-server", "localhost:9092", "--topic", pattern, "--time", when)
    result = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        name, part, offset = line.rsplit(":", 2)
        if name not in names or part != "0" or name in result:
            raise RuntimeError(f"Kafka 分区异常 {line}")
        result[name] = int(offset)
    return result


def available(batch):
    t = topics(batch)
    names = [t[k] for k in ("events", "windows", "prediction")]
    listed = flink.docker("exec", flink.KAFKA, "/opt/kafka/bin/kafka-topics.sh",
                          "--bootstrap-server", "localhost:9092", "--list").splitlines()
    if not set(names).issubset(listed):
        return False
    first, last = offsets(names, "earliest"), offsets(names, "latest")
    if set(first) != set(names) or set(last) != set(names):
        raise RuntimeError("Kafka 位点查询不完整，暂不发布新批次。")
    return all(first[name] == 0 and last[name] > 0 for name in names)


def owner_check():
    for name in (flink.KAFKA, flink.JM, flink.TM):
        labels = flink.inspect(name)["Config"]["Labels"]
        if labels.get("com.docker.compose.project") != "lightning-stream":
            raise RuntimeError(f"容器归属不匹配 {name}")


def build():
    if not flink.JAR.is_file():
        raise RuntimeError("缺少 Flink 作业 JAR，请按 realtime/flink_job/README.md 构建。")
    if flink.rest("/overview")["slots-available"] < 1:
        raise RuntimeError("Flink 暂无空闲槽位，请稍后再试。")
    sha = producer.verify_source()
    total, inside = producer.validate_day(sha, producer.PREDICTION_DATE)
    prediction = producer.load_prediction_frame()
    batch = "atlas-" + uuid.uuid4().hex
    t = topics(batch)
    rows = [r for _, r in producer.iter_events(sha, producer.PREDICTION_DATE, batch)]
    rows.sort(key=lambda r: r["event_time"])
    if len(rows) != total or sum(r["in_grid"] for r in rows) != inside:
        raise ValueError("源文件计数变化，停止恢复。")
    begin = dict(record_type="BEGIN", run_id=batch, event_time=flink.START, end_exclusive=flink.STOP,
                 data_version=producer.DATA_VERSION, source_sha256=sha)
    end = dict(record_type="END", run_id=batch, event_time=flink.STOP, expected_unique=total,
               expected_accepted=inside, expected_outside=total-inside, expected_duplicate=0,
               expected_conflict=0, expected_late=0)
    print(f"重建 6 月 15 日独立批次 {batch}，共 {total} 条原始观测。", flush=True)
    for name in t.values():
        flink.docker("exec", flink.KAFKA, "/opt/kafka/bin/kafka-topics.sh", "--bootstrap-server",
                     "localhost:9092", "--create", "--topic", name, "--partitions", "1",
                     "--replication-factor", "1", "--config", "message.timestamp.type=LogAppendTime",
                     "--config", "retention.ms=86400000")
    flink.publish(t["events"], [begin, *rows, end])
    producer.console_producer(flink.KAFKA, t["prediction"], [prediction])
    if flink.offset(t["events"]) != total+2 or flink.offset(t["prediction"]) != 1:
        raise RuntimeError("Kafka 入站计数错误。")
    jar = "/tmp/" + batch + ".jar"
    flink.docker("cp", str(flink.JAR), f"{flink.JM}:{jar}")
    raw = flink.docker("exec", flink.JM, "/opt/flink/bin/flink", "run", "-d",
                       "-c", "local.lightning.LightningWindowJob", jar,
                       "--input-topic", t["events"], "--output-topic", t["windows"],
                       "--audit-topic", t["audit"], "--group", batch, "--watermark-ms", "900000",
                       timeout=180)
    match = re.search(r"JobID\s+([0-9a-f]{32})", raw)
    if not match:
        raise RuntimeError(f"无法识别新 Flink 作业编号，请检查 {batch}")
    job = match[1]
    print(f"等待 Flink 作业 {job} 输出完整窗口和检查点…", flush=True)
    expected = len({(r["event_time"][:13], int(r["event_time"][14:16])//15, r["cell_id"])
                    for r in rows if r["in_grid"]}) + 97
    def finished():
        state = flink.rest("/jobs/" + job)["state"]
        if state in {"FAILED", "CANCELED"}:
            raise RuntimeError(f"Flink 作业 {job} 失败，状态 {state}")
        return flink.offset(t["windows"]) >= expected
    def checkpoint():
        cp = flink.rest(f"/jobs/{job}/checkpoints")["latest"].get("completed")
        return cp if cp and cp["id"] > previous else None
    try:
        flink.wait_for(finished, f"Flink {job} 窗口未完成")
        last = flink.rest(f"/jobs/{job}/checkpoints")["latest"].get("completed")
        previous = last["id"] if last else -1
        cp = flink.wait_for(checkpoint, "缺少窗口完成后的检查点", seconds=90)
    finally:
        flink.docker("exec", flink.JM, "/opt/flink/bin/flink", "cancel", job)
    reader = ConsoleTopicReader()
    state = GatewayState(GatewayConfig(t["windows"], prediction_topic=t["prediction"],
                                       events_topic=t["events"]), reader)
    snap = state.refresh(force=True)
    if snap["status"] != "ready" or snap["run_id"] != batch or snap["observation_count"] != 96:
        raise RuntimeError(snap.get("reason", "新批次验证失败"))
    # Compare the actual transmitted arrays too, not just their declared hashes.
    _, predictions = reader.read(t["prediction"])
    if len(predictions) != 1 or any(predictions[0].get(k) != v for k,v in prediction[1].items()):
        raise RuntimeError("预测帧与本地冻结输出不一致。")
    for i, msg in enumerate(state.observation_frames):
        frame = state.public_frame(i)
        counts, peaks = [0]*4615, [None]*4615
        for r in msg["observation"]["events"]:
            k = r["cell_id"]
            counts[k] += 1
            peaks[k] = max(peaks[k] or 0, abs(r["current_ka"]))
        if frame["count_grid"] != counts or frame["peak_grid"] != peaks:
            raise RuntimeError(f"第 {i} 窗观测与 Flink 输出不一致。")
    return dict(batch=batch, topics=t, job=job, checkpoint=cp["id"], source_sha256=sha,
                generated=datetime.now().astimezone().isoformat(), events=total, in_grid=inside,
                outside=total-inside, windows=96, checked_cells=96*4615,
                prediction_sha256=prediction[1]["frame_sha256"], window_offset=snap["window_offset"])


def ensure_batch(requested=None):
    owner_check()
    old = requested or selected()
    if available(old):
        if requested and requested != selected():
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(batch=old, topics=topics(old))), encoding="utf8")
            os.replace(tmp, STATE)
        return old
    if requested and requested != selected() and selected().startswith("atlas-") and available(selected()):
        return selected()
    print(f"批次 {old} 已缺失或过期，开始自动恢复。", flush=True)
    result = build()
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    os.replace(tmp, STATE)
    print("已完成 96 窗对账并保存新批次。", flush=True)
    return result["batch"]
