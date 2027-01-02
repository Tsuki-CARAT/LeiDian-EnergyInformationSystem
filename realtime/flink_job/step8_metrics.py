"""Step 8 phase 3 isolated Flink REST metrics and backpressure collection."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from realtime.flink_job import step6_scenarios as base  # noqa: E402


REST_METRICS = (
    "busyTimeMsPerSecond",
    "backPressuredTimeMsPerSecond",
    "idleTimeMsPerSecond",
    "numRecordsInPerSecond",
    "numRecordsOutPerSecond",
)
TM_METRICS = (
    "Status.JVM.CPU.Load",
    "Status.JVM.Memory.Heap.Used",
    "Status.JVM.Memory.Heap.Max",
    "Status.JVM.Memory.NonHeap.Used",
    "Status.Flink.Memory.Managed.Used",
)


def rest_optional(path):
    try:
        return base.rest(path)
    except Exception:
        return None


def to_number(value):
    try:
        number = float(value)
        return number if number == number else None
    except (TypeError, ValueError):
        return None


def metric_map(rows):
    return {
        row["id"]: to_number(row.get("value"))
        for row in rows or []
        if row.get("id") and to_number(row.get("value")) is not None
    }


def kafka_group_lag(group):
    raw = base.docker(
        "exec",
        base.KAFKA,
        "/opt/kafka/bin/kafka-consumer-groups.sh",
        "--bootstrap-server",
        "localhost:9092",
        "--describe",
        "--group",
        group,
    )
    for line in raw.splitlines():
        fields = line.split()
        if fields and fields[0] == group and len(fields) >= 6:
            return {
                "current_offset": int(fields[3]),
                "log_end_offset": int(fields[4]),
                "lag": int(fields[5]),
            }
    return None


def collect_sample(job_id, group, tm_id, input_topic):
    sample = {"timestamp": datetime.now().isoformat(), "vertices": [], "taskmanagers": []}
    vertices = rest_optional(f"/jobs/{job_id}/vertices")
    job_detail = rest_optional(f"/jobs/{job_id}") or {}
    vertex_rows = (vertices or {}).get("vertices", []) or job_detail.get("vertices", [])
    for vertex in vertex_rows:
        vertex_id = vertex["id"]
        rows = rest_optional(
            f"/jobs/{job_id}/vertices/{vertex_id}/metrics?get={','.join(REST_METRICS)}"
        )
        static_metrics = {
            key: to_number(value)
            for key, value in (vertex.get("metrics") or {}).items()
            if to_number(value) is not None
        }
        sample["vertices"].append(
            {
                "id": vertex_id,
                "name": vertex.get("name"),
                "metrics": metric_map(rows) or static_metrics,
            }
        )
    taskmanagers = rest_optional("/taskmanagers") or {}
    for tm in taskmanagers.get("taskmanagers", []):
        tm_id_current = tm["id"]
        rows = rest_optional(
            f"/taskmanagers/{tm_id_current}/metrics?get={','.join(TM_METRICS)}"
        )
        sample["taskmanagers"].append(
            {"id": tm_id_current, "metrics": metric_map(rows)}
        )
    sample["kafka"] = kafka_group_lag(group)
    checkpoints = rest_optional(f"/jobs/{job_id}/checkpoints") or {}
    completed = (checkpoints.get("latest") or {}).get("completed")
    if completed:
        sample["checkpoint"] = {
            "id": completed.get("id"),
            "end_to_end_duration_ms": completed.get("end_to_end_duration"),
            "state_size_bytes": completed.get("state_size"),
        }
    return sample


def summarize_samples(samples):
    values = {}
    for sample in samples:
        for vertex in sample.get("vertices", []):
            for name, value in vertex.get("metrics", {}).items():
                values.setdefault(f"vertex.{name}", []).append(value)
        for taskmanager in sample.get("taskmanagers", []):
            for name, value in taskmanager.get("metrics", {}).items():
                values.setdefault(f"taskmanager.{name}", []).append(value)
    result = {}
    for name, numbers in values.items():
        numbers = sorted(numbers)
        index = lambda q: numbers[min(len(numbers) - 1, int(round(q * (len(numbers) - 1))))]
        result[name] = {
            "samples": len(numbers),
            "min": numbers[0],
            "max": numbers[-1],
            "mean": sum(numbers) / len(numbers),
            "p50": index(0.50),
            "p95": index(0.95),
        }
    return result


def checkpoint_samples(samples):
    result = {}
    for sample in samples:
        checkpoint = sample.get("checkpoint")
        if checkpoint and checkpoint.get("id") is not None:
            result[str(checkpoint["id"])] = checkpoint
    return [result[key] for key in sorted(result, key=int)]


def publish_chunk(topic, rows):
    base.publish(topic, rows)


def run(report_path):
    report_path = report_path.resolve()
    source_sha = base.verify_source()
    suffix = datetime.now().strftime("%Y%m%d%H%M%S")
    run_id = f"step8-phase3-metrics-{suffix}"
    report = {
        "run_id": run_id,
        "source_sha256": source_sha,
        "started_at": datetime.now().isoformat(),
        "all_checks_passed": False,
        "metrics_collected": False,
        "rest_metric_names": list(REST_METRICS),
        "taskmanager_metric_names": list(TM_METRICS),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)

    def save():
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    job_id = None
    samples = []
    started = time.monotonic()
    try:
        report["before"] = base.safety_snapshot()
        events, first, second, _ = base.prepare_events(source_sha, run_id)
        report["real_records"] = len(events)
        topics = [
            f"{prefix}-step6-phase3-{suffix}"
            for prefix in ("lightning-events", "lightning-windows", "lightning-audit")
        ]
        report["topics"] = topics
        for topic in topics:
            base.docker(
                "exec",
                base.KAFKA,
                "/opt/kafka/bin/kafka-topics.sh",
                "--bootstrap-server",
                "localhost:9092",
                "--create",
                "--topic",
                topic,
                "--partitions",
                "1",
                "--replication-factor",
                "1",
                "--config",
                "retention.ms=86400000",
                "--config",
                "message.timestamp.type=LogAppendTime",
            )
        base.docker("exec", base.JM, "test", "-f", "/tmp/lightning-step6.jar")
        raw = base.docker(
            "exec",
            base.JM,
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
        taskmanagers = base.rest("/taskmanagers").get("taskmanagers", [])
        if not taskmanagers:
            raise AssertionError("No TaskManager available")
        tm_id = taskmanagers[0]["id"]
        report["taskmanager_id"] = tm_id
        save()
        print(f"Submitted {job_id}; collecting REST metrics while publishing {len(events)} real records", flush=True)

        first_real = events[0]
        conflict = dict(
            first_real,
            current_ka=(first_real["current_ka"] or 0) + 1,
            fault_injection="same-id-conflicting-current",
        )
        late = dict(
            first_real,
            event_id=first_real["event_id"] + "-test-late",
            fault_injection="explicit-copy-with-new-test-id-for-closed-window",
        )
        begin = {
            "record_type": "BEGIN",
            "run_id": run_id,
            "event_time": base.START,
            "end_exclusive": base.STOP,
            "data_version": "csv-v2-202606",
            "source_sha256": source_sha,
        }
        end = {
            "record_type": "END",
            "run_id": run_id,
            "event_time": base.STOP,
            "expected_unique": 12169,
            "expected_accepted": 12076,
            "expected_outside": 92,
            "expected_duplicate": 2,
            "expected_conflict": 1,
            "expected_late": 1,
        }
        rows = [
            begin,
            *first,
            dict(first_real, fault_injection="exact-duplicate-before-end"),
            conflict,
            *second,
            late,
            end,
        ]
        chunk_size = 256
        for start in range(0, len(rows), chunk_size):
            publish_chunk(topics[0], rows[start : start + chunk_size])
            samples.append(collect_sample(job_id, run_id, tm_id, topics[0]))
            time.sleep(0.25)

        deadline = time.monotonic() + 180
        output_rows = []
        while time.monotonic() < deadline:
            samples.append(collect_sample(job_id, run_id, tm_id, topics[0]))
            output_rows = base.consume(topics[1])
            if any(row.get("type") == "RUN_COMPLETE" for row in output_rows):
                break
            time.sleep(2)
        else:
            raise TimeoutError("No complete day output")
        samples.append(collect_sample(job_id, run_id, tm_id, topics[0]))
        audits = base.consume(topics[2])
        report["verification"] = base.verify(output_rows, audits, source_sha)
        report["audit_records"] = base.logical(audits)
        report["output_evidence"] = str(
            report_path.with_name(report_path.stem + "_output.jsonl").relative_to(ROOT)
        )
        evidence = ROOT / report["output_evidence"]
        evidence.write_text(
            "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in output_rows),
            encoding="utf-8",
        )
        report["output_evidence_sha256"] = hashlib.sha256(evidence.read_bytes()).hexdigest()
        report["samples"] = samples
        report["sample_count"] = len(samples)
        report["metric_summary"] = summarize_samples(samples)
        report["checkpoint_samples"] = checkpoint_samples(samples)
        report["kafka_lag_samples"] = [
            item["kafka"] for item in samples if item.get("kafka") is not None
        ]
        report["metrics_collected"] = bool(report["metric_summary"])
        report["all_checks_passed"] = report["metrics_collected"]
        report["source_files_sha256"] = {
            str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (Path(__file__).resolve(), ROOT / "realtime/flink_job/src/main/java/local/lightning/LightningWindowJob.java")
        }
    except Exception as exc:
        report["error"] = repr(exc)
        if job_id:
            report["job_exceptions"] = rest_optional(f"/jobs/{job_id}/exceptions")
        raise
    finally:
        try:
            if job_id:
                base.docker("exec", base.JM, "/opt/flink/bin/flink", "cancel", job_id)
                base.wait_for(
                    lambda: base.rest(f"/jobs/{job_id}")["state"] in {"CANCELED", "FAILED"},
                    "Job did not stop",
                )
                report["final_job_state"] = base.rest(f"/jobs/{job_id}")["state"]
        except Exception as cleanup_error:
            report["cleanup_error"] = repr(cleanup_error)
            report["all_checks_passed"] = False
        try:
            if "before" in report:
                report["after"] = base.safety_snapshot()
                report["protection_checks_passed"] = report["before"] == report["after"]
                report["all_checks_passed"] &= report["protection_checks_passed"]
        finally:
            report["wall_clock_seconds"] = round(time.monotonic() - started, 3)
            report["finished_at"] = datetime.now().isoformat()
            save()
    if not report["all_checks_passed"]:
        raise AssertionError("Metrics/protection acceptance failed; read report")
    print(
        json.dumps(
            {
                "all_checks_passed": report["all_checks_passed"],
                "metrics_collected": report["metrics_collected"],
                "job_id": report["job_id"],
                "sample_count": report["sample_count"],
                "metric_names": sorted(report["metric_summary"]),
                "protection_checks_passed": report["protection_checks_passed"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results/realtime_step8_phase3_metrics.json")
    run(parser.parse_args().output)
