"""Step 6 isolated Kafka/Flink acceptance using authentic June 15 records."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from realtime.kafka_producer import iter_events, verify_source  # noqa: E402

JM, TM, KAFKA = "lightning-flink-jm", "lightning-flink-tm", "lightning-kafka"
REST = "http://127.0.0.1:28081"
JAR = ROOT / "realtime/flink_job/target/lightning-flink-window-job.jar"
BASELINE = ROOT / "model_training/local_outputs/issue6/lightning/date=2026-06-15/points.parquet"
START, STOP = "2026-06-15T00:00:00+08:00", "2026-06-16T00:00:00+08:00"


def command(*args, payload=None, timeout=120):
    p = subprocess.run(
        args,
        input=payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        cwd=ROOT,
    )
    if p.returncode:
        raise RuntimeError(f"Command failed {args}: {p.stderr[-5000:]} {p.stdout[-2000:]}")
    return p.stdout


def docker(*args, **kwargs):
    return command("docker", *args, **kwargs)


def rest(path):
    with urllib.request.urlopen(REST + path, timeout=10) as response:
        return json.load(response)


def wait_for(probe, description, seconds=180):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(2)
    raise TimeoutError(description)


def offset(topic, when="latest"):
    raw = docker(
        "exec",
        KAFKA,
        "/opt/kafka/bin/kafka-get-offsets.sh",
        "--bootstrap-server",
        "localhost:9092",
        "--topic",
        topic,
        "--time",
        when,
    )
    entries = [line.rsplit(":", 2) for line in raw.splitlines() if line.startswith(topic + ":")]
    if len(entries) != 1 or entries[0][1] != "0":
        raise ValueError(f"Expected one partition for {topic}: {raw}")
    return int(entries[0][2])


def consume(topic):
    if offset(topic, "earliest") != 0:
        raise ValueError(f"Expired Kafka prefix in {topic}; cannot reconstruct complete evidence")
    count = offset(topic)
    if not count:
        return []
    raw = docker(
        "exec",
        KAFKA,
        "/opt/kafka/bin/kafka-console-consumer.sh",
        "--bootstrap-server",
        "localhost:9092",
        "--topic",
        topic,
        "--partition",
        "0",
        "--offset",
        "0",
        "--max-messages",
        str(count),
        "--timeout-ms",
        "15000",
        "--property",
        "print.key=true",
        "--property",
        "key.separator=|",
        timeout=90,
    )
    rows = []
    for line in raw.splitlines():
        if "|" in line:
            key, value = line.split("|", 1)
            item = json.loads(value)
            if key != item["key"]:
                raise AssertionError("Kafka key/payload mismatch")
            rows.append(item)
    if len(rows) != count:
        raise AssertionError(f"Incomplete read {topic}: {len(rows)} != {count}")
    return rows


def logical(rows):
    result = {}
    for row in rows:
        previous = result.get(row["key"])
        if (
            previous is not None
            and previous != row
            and row["type"] in {"CELL", "WINDOW_COMPLETE", "RUN_COMPLETE"}
        ):
            raise AssertionError("Conflicting output for stable key")
        result[row["key"]] = row
    return list(result.values())


def publish(topic, rows):
    if not topic.startswith("lightning-events-step6-"):
        raise ValueError("Only isolated step6 topics may be written")
    payload = "".join(
        f"{r.get('event_id', r.get('record_type', 'control'))}\t"
        + json.dumps(r, separators=(",", ":"), allow_nan=False)
        + "\n"
        for r in rows
    )
    docker(
        "exec",
        "-i",
        KAFKA,
        "/opt/kafka/bin/kafka-console-producer.sh",
        "--bootstrap-server",
        "localhost:9092",
        "--topic",
        topic,
        "--property",
        "parse.key=true",
        "--property",
        "key.separator=\t",
        "--producer-property",
        "acks=all",
        "--producer-property",
        "enable.idempotence=true",
        payload=payload,
    )


def inspect(name):
    return json.loads(docker("inspect", name))[0]


def safety_snapshot():
    all_containers = [
        json.loads(line) for line in docker("ps", "-a", "--format", "json").splitlines()
    ]
    other = {}
    for entry in all_containers:
        name = entry["Names"]
        if name.startswith("cpw-"):
            item = inspect(name)
            other[name] = dict(
                id=item["Id"],
                started_at=item["State"]["StartedAt"],
                running=item["State"]["Running"],
                restarts=item["RestartCount"],
            )
    for name in (JM, TM, KAFKA):
        item = inspect(name)
        if item["Config"]["Labels"].get("com.docker.compose.project") != "lightning-stream":
            raise AssertionError(f"Wrong compose owner {name}")
    protected = {}
    files = command(
        "git", "ls-files", "dashboard", "agent", "scripts", "start-dashboard.cmd"
    ).splitlines()
    for name in files:
        path = ROOT / name
        if "node_modules/" not in name and path.is_file() and path.stat().st_size < 2_000_000:
            protected[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    with urllib.request.urlopen("http://127.0.0.1:8876/api/tools", timeout=15) as response:
        health = json.load(response)
    return dict(
        other_containers=other,
        protected_files=protected,
        protected_topic_offsets={
            t: offset(t) for t in ("lightning-events", "risk-predictions", "lightning-windows")
        },
        dashboard={k: health.get(k) for k in ("data_source", "planner")},
    )


def prepare_events(source_sha, run_id):
    events = [r for _, r in iter_events(source_sha, date(2026, 6, 15), run_id)]
    first = [r for r in events if datetime.fromisoformat(r["event_time"]).hour < 12]
    second = events[len(first) :]
    pair = None
    for i in range(len(first) - 1):
        a, b = first[i : i + 2]
        ta, tb = [datetime.fromisoformat(r["event_time"]) for r in (a, b)]
        if (
            a["in_grid"]
            and b["in_grid"]
            and 0 < (tb - ta).total_seconds() < 5
            and (ta.hour, ta.minute // 15) == (tb.hour, tb.minute // 15)
        ):
            first[i], first[i + 1] = b, a
            pair = [a["event_id"], b["event_id"]]
            break
    if pair is None:
        raise AssertionError("No authentic within-tolerance disorder pair")
    return events, first, second, pair


def assemble(rows, source_sha, expected_version="csv-v2-202606"):
    """Require matching markers and hashes before filling zeros."""
    rows = logical(rows)
    if any(r["type"] not in {"CELL", "WINDOW_COMPLETE", "RUN_COMPLETE"} for r in rows):
        raise ValueError("Unknown window record type")
    cells = {(r["window_index"], r["cell_id"]): r for r in rows if r["type"] == "CELL"}
    markers = {r["window_index"]: r for r in rows if r["type"] == "WINDOW_COMPLETE"}
    runs = [r for r in rows if r["type"] == "RUN_COMPLETE"]
    if set(markers) != set(range(96)) or len(runs) != 1 or runs[0]["windows"] != 96:
        raise ValueError("Missing daily completion evidence")
    run_id = runs[0]["run_id"]
    if runs[0]["key"] != f"{run_id}/run-complete":
        raise ValueError("Invalid completion key")
    base = datetime.fromisoformat(START).timestamp()
    dense = {}
    for i, marker in markers.items():
        if marker["key"] != f"{run_id}/complete/{i}":
            raise ValueError("Invalid marker key")
        subset = sorted((cell, r) for (w, cell), r in cells.items() if w == i)
        for r in [marker, *(r for _, r in subset)]:
            if (
                r["source_sha256"] != source_sha
                or r["data_version"] != expected_version
                or r["run_id"] != run_id
            ):
                raise ValueError("Source/run identity mismatch")
            if (
                datetime.fromisoformat(r["window_start"]).timestamp() != base + i * 900
                or datetime.fromisoformat(r["window_end"]).timestamp() != base + (i + 1) * 900
            ):
                raise ValueError("Window bounds mismatch")
        canon = "".join(
            f"{cell},{r['event_count']},{'null' if r['max_abs_current_ka'] is None else str(float(r['max_abs_current_ka']))}\n"
            for cell, r in subset
        )
        if (
            not marker["window_complete"]
            or marker["nonempty_cells"] != len(subset)
            or marker["event_count"] != sum(r["event_count"] for _, r in subset)
            or marker["cells_sha256"] != hashlib.sha256(canon.encode()).hexdigest()
            or marker["zero_cell_count"] != 4615 - len(subset)
            or marker["grid_rows"] != 65
            or marker["grid_cols"] != 71
            or marker["zero_cell_peak"] != "null"
        ):
            raise ValueError("Incomplete or corrupt window")
        for cell, r in subset:
            peak = r["max_abs_current_ka"]
            if (
                not 0 <= cell < 4615
                or r["event_count"] <= 0
                or r["window_complete"]
                or r["key"] != f"{run_id}/{i}/{cell}/{r['data_version']}"
                or peak is not None
                and (not math.isfinite(peak) or peak < 0)
            ):
                raise ValueError("Invalid sparse cell")
        for cell in range(4615):
            r = cells.get((i, cell))
            dense[i, cell] = (r["event_count"], r["max_abs_current_ka"]) if r else (0, None)
    if len(dense) != 96 * 4615 or any(w not in markers for w, _ in cells):
        raise ValueError("Unexpected cells")
    return dense, runs[0]


def verify(rows, audits, source_sha):
    import duckdb

    dense, done = assemble(rows, source_sha)
    conn = duckdb.connect()
    truth = conn.execute(
        "SELECT date_diff('minute', TIMESTAMP '2026-06-15', time_bucket(INTERVAL '15 minutes', time))//15, cell_id, count(*), max(abs(current_ka)) FROM read_parquet(?) WHERE in_grid=1 GROUP BY 1,2",
        [str(BASELINE)],
    ).fetchall()
    expected = {(int(w), int(c)): (n, peak) for w, c, n, peak in truth}
    count_diff = peak_diff = 0
    for key, (count, peak) in dense.items():
        n, p = expected.get(key, (0, None))
        count_diff += count != n
        peak_diff += peak != p
    if count_diff or peak_diff:
        raise AssertionError(f"Offline differences: count={count_diff}, peak={peak_diff}")
    counters = done["counters"]
    wanted = dict(unique=12169, accepted=12076, outside=92, duplicate=2, conflict=1, late=1)
    if any(counters[k] != v for k, v in wanted.items()) or counters["disorderAccepted"] < 1:
        raise AssertionError(counters)
    types = Counter(r["type"] for r in logical(audits))
    if types["DUPLICATE_EVENT"] != 2 or types["CONFLICT_EVENT"] != 1 or types["LATE_EVENT"] != 1:
        raise AssertionError(types)
    return dict(
        dense_cells_compared=len(dense),
        nonempty_cells=len(truth),
        nonempty_windows=len({w for w, *_ in truth}),
        count_differences=count_diff,
        peak_differences=peak_diff,
        counters=counters,
        audit_counts=dict(types),
        physical_output_records=len(rows),
        logical_output_records=len(logical(rows)),
    )


def run(report_path):
    report_path = report_path.resolve()
    source_sha = verify_source()
    suffix = datetime.now().strftime("%Y%m%d%H%M%S")
    run_id = f"step6-real-recovery-{suffix}"
    report = dict(
        run_id=run_id,
        source_sha256=source_sha,
        started_at=datetime.now().isoformat(),
        all_checks_passed=False,
        checkpoint_interval_ms=2000,
        watermark_delay_ms=900000,
        sink_semantics="at-least-once with stable keys",
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)

    def save():
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    job_id = None
    try:
        report["before"] = safety_snapshot()
        events, first, second, pair = prepare_events(source_sha, run_id)
        report.update(real_records=len(events), disorder_pair=pair)
        topics = [
            f"{prefix}-step6-{suffix}"
            for prefix in ("lightning-events", "lightning-windows", "lightning-audit")
        ]
        report["topics"] = topics
        report["kafka_timestamp_type"] = "LogAppendTime"
        report["flink_version"] = "1.20.2"
        report["kafka_connector_version"] = "3.3.0-1.20"
        report["parallelism"] = 1
        for name in topics:
            docker(
                "exec",
                KAFKA,
                "/opt/kafka/bin/kafka-topics.sh",
                "--bootstrap-server",
                "localhost:9092",
                "--create",
                "--topic",
                name,
                "--partitions",
                "1",
                "--replication-factor",
                "1",
                "--config",
                "retention.ms=86400000",
                "--config",
                "message.timestamp.type=LogAppendTime",
            )
        docker("cp", str(JAR), f"{JM}:/tmp/lightning-step6.jar")
        raw = docker(
            "exec",
            JM,
            "/opt/flink/bin/flink",
            "run",
            "-d",
            "-c",
            "local.lightning.LightningWindowJob",
            "/tmp/lightning-step6.jar",
            "--input-topic",
            topics[0],
            "--output-topic",
            topics[1],
            "--audit-topic",
            topics[2],
            "--group",
            run_id,
            "--watermark-ms",
            "900000",
            timeout=180,
        )
        job_id = re.search(r"JobID\s+([0-9a-f]{32})", raw).group(1)
        report["job_id"] = job_id
        save()
        print(f"Submitted {job_id}; publishing {len(first)} authentic pre-noon records", flush=True)
        first_real = events[0]
        conflict = dict(
            first_real,
            current_ka=(first_real["current_ka"] or 0) + 1,
            fault_injection="same-id-conflicting-current",
        )
        begin = dict(
            record_type="BEGIN",
            run_id=run_id,
            event_time=START,
            end_exclusive=STOP,
            data_version="csv-v2-202606",
            source_sha256=source_sha,
        )
        barrier = dict(
            record_type="BARRIER",
            run_id=run_id,
            event_time=first[-1]["event_time"],
            phase="pre-restart",
        )
        publish(
            topics[0],
            [
                begin,
                *first,
                dict(first_real, fault_injection="exact-duplicate-before-restart"),
                conflict,
                barrier,
            ],
        )

        def barrier_ack():
            return next((r for r in consume(topics[2]) if r["type"] == "BARRIER_ACK"), None)

        ack = wait_for(barrier_ack, "Pre-restart barrier not acknowledged")
        if ack["unique"] != len(first):
            raise AssertionError(ack)
        barrier_ms = int(time.time() * 1000)

        def fresh_checkpoint():
            cp = rest(f"/jobs/{job_id}/checkpoints").get("latest", {}).get("completed")
            return cp if cp and cp["trigger_timestamp"] > barrier_ms else None

        checkpoint = wait_for(fresh_checkpoint, "No checkpoint completed after barrier")
        report["barrier_ack"] = ack
        report["checkpoint_before_restart"] = checkpoint
        report["checkpoint_details"] = rest(
            f"/jobs/{job_id}/checkpoints/details/{checkpoint['id']}"
        )
        report["input_offset_before_restart"] = offset(topics[0])
        report["consumer_offsets_before_restart"] = docker(
            "exec",
            KAFKA,
            "/opt/kafka/bin/kafka-consumer-groups.sh",
            "--bootstrap-server",
            "localhost:9092",
            "--describe",
            "--group",
            run_id,
        )
        tm_before = inspect(TM)
        if tm_before["Config"]["Labels"].get("com.docker.compose.project") != "lightning-stream":
            raise AssertionError("Taskmanager owner mismatch")
        save()
        print(f"Checkpoint {checkpoint['id']} complete; restarting only {TM}", flush=True)
        clock = time.monotonic()
        docker("restart", TM)

        def recovered():
            detail = rest(f"/jobs/{job_id}")
            cp = rest(f"/jobs/{job_id}/checkpoints").get("latest", {}).get("restored")
            if detail["state"] == "FAILED":
                raise RuntimeError(rest(f"/jobs/{job_id}/exceptions"))
            return (
                cp if detail["state"] == "RUNNING" and cp and cp["id"] >= checkpoint["id"] else None
            )

        restored = wait_for(recovered, "Checkpoint recovery failed", seconds=240)
        report["recovery"] = dict(
            restored_checkpoint=restored,
            elapsed_seconds=round(time.monotonic() - clock, 3),
            taskmanager_started_before=tm_before["State"]["StartedAt"],
            taskmanager_started_after=inspect(TM)["State"]["StartedAt"],
        )
        print(
            f"Restored checkpoint {restored['id']}; publishing remaining {len(second)} real events",
            flush=True,
        )
        late = dict(
            first_real,
            event_id=first_real["event_id"] + "-test-late",
            fault_injection="explicit-copy-with-new-test-id-for-closed-window",
        )
        end = dict(
            record_type="END",
            run_id=run_id,
            event_time=STOP,
            expected_unique=12169,
            expected_accepted=12076,
            expected_outside=92,
            expected_duplicate=2,
            expected_conflict=1,
            expected_late=1,
        )
        publish(
            topics[0],
            [dict(first_real, fault_injection="exact-duplicate-after-restart"), late, *second, end],
        )

        def finished():
            detail = rest(f"/jobs/{job_id}")
            if detail["state"] == "FAILED":
                raise RuntimeError(rest(f"/jobs/{job_id}/exceptions"))
            rows = consume(topics[1])
            return rows if any(r["type"] == "RUN_COMPLETE" for r in rows) else None

        rows = wait_for(finished, "No complete day output")
        audits = consume(topics[2])
        report["verification"] = verify(rows, audits, source_sha)
        barrier_ms = int(time.time() * 1000)
        report["final_checkpoint"] = wait_for(fresh_checkpoint, "No final checkpoint")
        report["consumer_offsets_final"] = docker(
            "exec",
            KAFKA,
            "/opt/kafka/bin/kafka-consumer-groups.sh",
            "--bootstrap-server",
            "localhost:9092",
            "--describe",
            "--group",
            run_id,
        )
        report["jar_sha256"] = hashlib.sha256(JAR.read_bytes()).hexdigest()
        report["source_files_sha256"] = {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (
                Path(__file__).resolve(),
                ROOT / "realtime/flink_job/src/main/java/local/lightning/LightningWindowJob.java",
            )
        }
        report["git_head"] = command("git", "rev-parse", "HEAD").strip()
        report["recovery_exceptions"] = rest(f"/jobs/{job_id}/exceptions")
        report["audit_records"] = logical(audits)
        evidence = report_path.with_name(report_path.stem + "_output.jsonl")
        evidence.write_text(
            "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows), encoding="utf-8"
        )
        report["output_evidence"] = str(evidence.relative_to(ROOT))
        report["output_evidence_sha256"] = hashlib.sha256(evidence.read_bytes()).hexdigest()
        report["all_checks_passed"] = True
    except Exception as exc:
        report["error"] = repr(exc)
        if job_id:
            try:
                report["job_exceptions"] = rest(f"/jobs/{job_id}/exceptions")
            except Exception:
                pass
        raise
    finally:
        try:
            if job_id:
                docker("exec", JM, "/opt/flink/bin/flink", "cancel", job_id)
                wait_for(
                    lambda: rest(f"/jobs/{job_id}")["state"] in {"CANCELED", "FAILED"},
                    "Job did not stop",
                )
                report["final_job_state"] = rest(f"/jobs/{job_id}")["state"]
                if "final_checkpoint" in report:
                    retained = rest(f"/jobs/{job_id}/checkpoints")["latest"]["completed"]
                    report["retained_checkpoint"] = retained
                    path = retained["external_path"].removeprefix("file:")
                    docker("exec", JM, "test", "-f", path + "/_metadata")
                    report["checkpoint_retained_after_cancel"] = True
        except Exception as cleanup_error:
            report["cleanup_error"] = repr(cleanup_error)
            report["all_checks_passed"] = False
        try:
            if "before" in report:
                report["after"] = safety_snapshot()
                report["protection_checks_passed"] = report["before"] == report["after"]
                report["all_checks_passed"] &= report["protection_checks_passed"]
        finally:
            report["finished_at"] = datetime.now().isoformat()
            save()
    if not report["all_checks_passed"]:
        raise AssertionError("Acceptance/protection failed; read report")
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "all_checks_passed",
                    "job_id",
                    "recovery",
                    "verification",
                    "protection_checks_passed",
                )
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results/realtime_step6_report.json")
    run(parser.parse_args().output)
