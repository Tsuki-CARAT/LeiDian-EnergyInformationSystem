"""Monthly historical replay. One isolated Flink job, one keyed run per Beijing day."""
from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from realtime import kafka_producer as producer
from realtime import kafka_recovery as recovery
from realtime.flink_job import step6_scenarios as flink
from realtime.kafka_gateway import GatewayConfig, assemble_observation_frames, assemble_windows

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "results/atlas_june"
INDEX = STORE / "current.json"
DAYS = tuple(f"2026-06-{i:02}" for i in range(1, 31))


def bounds(day):
    if day not in DAYS:
        raise ValueError("日期必须在 2026 年 6 月内")
    start = datetime.fromisoformat(day + "T00:00:00+08:00")
    return start, start + timedelta(days=1)


def packets(batch, sha, counts):
    # Source is sorted. Keep only a single day's observations in memory.
    import itertools
    records = (r for _, r in producer.iter_events(sha, None, batch))
    groups = itertools.groupby(records, lambda r: r["event_time"][:10])
    for expected, (day, group) in itertools.zip_longest(DAYS, groups, fillvalue=(None, [])):
        if day != expected:
            raise ValueError(f"原始 CSV 日期缺失或乱序 {day} / {expected}")
        start, stop = bounds(day)
        run = batch + "-" + day
        rows = sorted(group, key=lambda r: r["event_time"])
        inside = sum(r["in_grid"] for r in rows)
        counts[day] = dict(events=len(rows), in_grid=inside, outside=len(rows)-inside,
                           cells=len({(r["event_time"][:13], int(r["event_time"][14:16])//15, r["cell_id"])
                                      for r in rows if r["in_grid"]}))
        yield run, dict(record_type="BEGIN", run_id=run, event_time=start.isoformat(),
                        end_exclusive=stop.isoformat(), data_version=producer.DATA_VERSION, source_sha256=sha)
        for r in rows:
            r["run_id"] = run
            yield r["event_id"], r
        yield run, dict(record_type="END", run_id=run, event_time=stop.isoformat(),
                        expected_unique=len(rows), expected_accepted=inside, expected_outside=len(rows)-inside,
                        expected_duplicate=0, expected_conflict=0, expected_late=0)


def publish():
    recovery.owner_check()
    if flink.rest("/overview")["slots-available"] < 1:
        raise RuntimeError("Flink 暂无空闲槽位")
    sha = producer.verify_source()
    batch = "atlas-june-" + uuid.uuid4().hex
    directory = STORE / batch
    directory.mkdir(parents=True)
    topics = recovery.topics(batch)
    counts = {}
    print("准备独立全月批次", batch, flush=True)
    for name in topics.values():
        flink.docker("exec", flink.KAFKA, "/opt/kafka/bin/kafka-topics.sh",
                     "--bootstrap-server", "localhost:9092", "--create", "--topic", name,
                     "--partitions", "1", "--replication-factor", "1", "--config",
                     "message.timestamp.type=LogAppendTime", "--config", "retention.ms=86400000")
    producer.console_producer(flink.KAFKA, topics["events"], packets(batch, sha, counts))
    producer.console_producer(flink.KAFKA, topics["prediction"], [producer.load_prediction_frame()])
    n = sum(c["events"] for c in counts.values())
    if n != producer.EXPECTED_SOURCE_ROWS or flink.offset(topics["events"]) != n + 60:
        raise ValueError("全月事件数量不符")
    print("已发布", n, "条原始记录", flush=True)
    jar = f"/tmp/{batch}.jar"
    flink.docker("cp", str(flink.JAR), f"{flink.JM}:{jar}")
    raw = flink.docker("exec", flink.JM, "/opt/flink/bin/flink", "run", "-d", "-c",
                       "local.lightning.LightningWindowJob", jar, "--input-topic", topics["events"],
                       "--output-topic", topics["windows"], "--audit-topic", topics["audit"],
                       "--group", batch, "--watermark-ms", "900000", "--daily-end", "true", timeout=180)
    job = re.search(r"JobID\s+([0-9a-f]{32})", raw)[1]
    target = sum(c["cells"] + 97 for c in counts.values())
    print("Flink", job, "预期输出", target, flush=True)
    def done():
        info = flink.rest("/jobs/" + job)
        if info["state"] in ("FAILED", "CANCELED", "RESTARTING"):
            raise RuntimeError(str(flink.rest(f"/jobs/{job}/exceptions").get("root-exception"))[:1400])
        nout = flink.offset(topics["windows"])
        print("已输出", nout, flush=True)
        return nout >= target
    def checkpoint():
        cp = flink.rest(f"/jobs/{job}/checkpoints")["latest"].get("completed")
        return cp if cp and cp["id"] > previous else None
    try:
        flink.wait_for(done, "全月关窗超时", seconds=480)
        last = flink.rest(f"/jobs/{job}/checkpoints")["latest"].get("completed")
        previous = last["id"] if last else -1
        cp = flink.wait_for(checkpoint, "检查点超时", seconds=120)
    finally:
        flink.docker("exec", flink.JM, "/opt/flink/bin/flink", "cancel", job)
    info = dict(batch=batch, source_sha256=sha, days=counts, job=job, checkpoint=cp["id"],
                generated=datetime.now().astimezone().isoformat(), topics=topics)
    (directory / "published.json").write_text(json.dumps(info, indent=2), encoding="utf8")
    print("全月窗口已完成", batch, flush=True)
    return info


def split_topic(info, key):
    """Stream Kafka back once, bounded in memory by one day. Keep original records."""
    import gzip
    batch = info["batch"]
    topic = info["topics"][key]
    count = flink.offset(topic)
    if flink.offset(topic, "earliest") != 0 or not count:
        raise ValueError("Kafka 记录不完整")
    cmd = ["docker", "exec", flink.KAFKA, "/opt/kafka/bin/kafka-console-consumer.sh",
           "--bootstrap-server", "localhost:9092", "--topic", topic, "--partition", "0",
           "--offset", "0", "--max-messages", str(count), "--timeout-ms", "60000",
           "--property", "print.key=true", "--property", "key.separator=|"]
    files = {}
    seen = 0
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            for line in proc.stdout:
                kafka_key, raw = line.split(b"|", 1)
                row = json.loads(raw)
                day = row["run_id"][-10:]
                if day not in DAYS or row["run_id"] != batch + "-" + day:
                    raise ValueError("跨批次 Kafka 消息")
                if key == "windows" and kafka_key.decode() != row["key"]:
                    raise ValueError("窗口 key 不一致")
                if day not in files:
                    files[day] = gzip.open(STORE / batch / f"{day}.{key}.gz", "wb", compresslevel=1)
                files[day].write(raw)
                seen += 1
        except BaseException:
            proc.kill()
            raise
        finally:
            for handle in files.values():
                handle.close()
    if seen != count or proc.returncode or set(files) != set(DAYS):
        raise RuntimeError(f"Kafka 消费不完整 {topic} {seen}/{count}")
    info[key + "_offset"] = count


def day_records(info, day):
    import gzip
    start, stop = bounds(day)
    batch = info["batch"]
    if not re.fullmatch("atlas-june-[a-f0-9]{32}", batch):
        raise ValueError("批次无效")
    def rows(key):
        path = STORE / batch / f"{day}.{key}.gz"
        if producer.sha256_file(path) != info["days"][day][key + "_sha256"]:
            raise ValueError(f"{day} Kafka 缓存损坏")
        with gzip.open(path, "rb") as f:
            return [json.loads(line) for line in f]
    events = rows("events")
    if events[0].get("event_time") != start.isoformat() or events[-1].get("event_time") != stop.isoformat():
        raise ValueError("Kafka 事件日界错误")
    return rows("windows"), events


def read_day(info, day):
    windows, events = day_records(info, day)
    config = GatewayConfig(info["topics"]["windows"], window_start=bounds(day)[0])
    assembled = assemble_windows(windows, config)
    run = info["batch"] + "-" + day
    if assembled["run_id"] != run or events[0]["run_id"] != run:
        raise ValueError("事件与窗口批次不一致")
    observations = assemble_observation_frames(events, config)
    return assembled["windows"], observations


def finalize(info):
    from realtime.kafka_gateway import ConsoleTopicReader
    from realtime.observations import observation_provider
    from realtime.atlas_kafka import signatures
    directory = STORE / info["batch"]
    reader = ConsoleTopicReader()
    n, rows = reader.read(info["topics"]["prediction"])
    key, frame = producer.load_prediction_frame()
    if n != 1 or rows[0]["_kafka_key"] != key or any(rows[0].get(k) != v for k,v in frame.items()):
        raise ValueError("冻结预测校验失败")
    info["prediction_offset"] = n
    for key in ("events", "windows"):
        split_topic(info, key)
        for day in DAYS:
            info["days"][day][key + "_sha256"] = producer.sha256_file(directory / f"{day}.{key}.gz")
    source = observation_provider()
    for day in DAYS:
        windows, observations = read_day(info, day)
        for i, msg in enumerate(observations):
            local = source.day_frame(day, i)
            obs = msg["observation"]
            if (signatures(obs["events"]) != signatures(local["events"]) or
                    obs["summary"]["out_of_grid_count"] != local["summary"]["out_of_grid_count"]):
                raise ValueError(f"原始观测不一致 {day} {i}")
            counts, peaks = [0]*4615, [None]*4615
            for r in obs["events"]:
                c = r["cell_id"]
                counts[c] += 1
                peaks[c] = max(peaks[c] or 0, abs(r["current_ka"]))
            if counts != windows[i]["count_grid"] or peaks != windows[i]["peak_grid"]:
                raise ValueError(f"Flink 格点不一致 {day} {i}")
        print(day, "96 窗核对完成", flush=True)
    source.check_snapshot()
    if not topics_match(info):
        raise ValueError("全月核验期间 Kafka 位点改变")
    info.update(checked_windows=len(DAYS)*96, checked_cells=len(DAYS)*96*4615)
    temp = directory / "verified.json"
    temp.write_text(json.dumps(info, indent=2), encoding="utf8")
    os.replace(temp, INDEX)
    return info


def current():
    info = json.loads(INDEX.read_text("utf8"))
    batch = info["batch"]
    if (not re.fullmatch(r"atlas-june-[a-f0-9]{32}", batch)
            or info["topics"] != recovery.topics(batch)
            or set(info["days"]) != set(DAYS)
            or info["checked_windows"] != 2880 or info["checked_cells"] != 2880 * 4615
            or info["events_offset"] != producer.EXPECTED_SOURCE_ROWS + 60
            or info["windows_offset"] != sum(d["cells"] + 97 for d in info["days"].values())
            or info["prediction_offset"] != 1):
        raise ValueError("全月批次索引无效")
    return info


def intact(info):
    for day in DAYS:
        for key in ("events", "windows"):
            path = STORE / info["batch"] / f"{day}.{key}.gz"
            if producer.sha256_file(path) != info["days"][day][key + "_sha256"]:
                return False
    return True


def topics_match(info):
    names = {info["topics"][k]: info[k + "_offset"] for k in ("events", "windows", "prediction")}
    listed = flink.docker("exec", flink.KAFKA, "/opt/kafka/bin/kafka-topics.sh",
                          "--bootstrap-server", "localhost:9092", "--list").splitlines()
    if not set(names).issubset(listed):
        return False
    first = recovery.offsets(list(names), "earliest")
    last = recovery.offsets(list(names), "latest")
    if set(first) != set(names) or set(last) != set(names):
        raise RuntimeError("位点检查不完整，已停止自动发布")
    return not any(first.values()) and last == names


def ensure_month():
    """Called under startup_lock. Never switch to an unverified batch."""
    recovery.owner_check()
    sha = producer.verify_source()
    producer.load_prediction_frame()
    try:
        info = current()
        valid = info["source_sha256"] == sha and intact(info)
    except (FileNotFoundError, KeyError, ValueError, TypeError, AttributeError):
        valid = False
    if valid and topics_match(info):
        return info["batch"]
    if not flink.JAR.is_file():
        raise RuntimeError("需先构建支持 --daily-end 的 Flink 作业，请查看 realtime/flink_job/README.md")
    return finalize(publish())["batch"]


def day_stream(day):
    """Each response is pinned to one verified Kafka export."""
    info = current()
    windows, observations = read_day(info, day)
    def emit(kind, obj):
        return f"event: {kind}\ndata: {json.dumps(obj, separators=(',', ':'), allow_nan=False)}\n\n"
    yield emit("status", dict(status="ready", day=day, run_id=info["batch"] + "-" + day,
                              source_sha256=info["source_sha256"], data_version=producer.DATA_VERSION,
                              window_count=len(windows), storage="verified_kafka_export"))
    for frame, obs in zip(windows, observations, strict=True):
        yield emit("frame", frame)
        yield emit("observation", obs)
    yield emit("complete", dict(status="complete", window_count=len(windows)))
