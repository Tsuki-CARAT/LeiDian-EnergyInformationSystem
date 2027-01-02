"""Explicitly synthetic, isolated window-edge integration tests. Never observation data."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

from step6_scenarios import (
    JAR,
    JM,
    KAFKA,
    ROOT,
    START,
    STOP,
    assemble,
    consume,
    docker,
    logical,
    publish,
    rest,
    safety_snapshot,
    wait_for,
)


def run():
    path = ROOT / "results/realtime_step6_boundaries.json"
    suffix = "boundaries-" + datetime.now().strftime("%Y%m%d%H%M%S")
    topics = [
        f"{prefix}-step6-{suffix}"
        for prefix in ("lightning-events", "lightning-windows", "lightning-audit")
    ]
    run_id = "step6-" + suffix
    sha = hashlib.sha256(b"EXPLICIT SYNTHETIC BOUNDARY FIXTURE - NOT OBSERVATIONS").hexdigest()
    version = "step6-synthetic-boundary-fixture"
    report = dict(
        all_checks_passed=False,
        synthetic_test_only=True,
        watermark_delay_ms=900000,
        source_description="Synthetic boundary cases, isolated from observations and dashboards",
        source_sha256=sha,
        topics=topics,
        run_id=run_id,
    )
    job_id = None
    before = safety_snapshot()
    try:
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
        docker("cp", str(JAR), f"{JM}:/tmp/lightning-step6-boundaries.jar")
        raw = docker(
            "exec",
            JM,
            "/opt/flink/bin/flink",
            "run",
            "-d",
            "-c",
            "local.lightning.LightningWindowJob",
            "/tmp/lightning-step6-boundaries.jar",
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
        )
        job_id = re.search(r"JobID\s+([0-9a-f]{32})", raw).group(1)
        report["job_id"] = job_id
        cases = [
            ("00:00:00.000", 0, None),
            ("00:14:59.999", 0, -10.0),
            ("00:15:00.000", 1, None),
            ("00:20:00.000", 2, 5.0),
            ("00:14:59.500", 3, -12.0),
            ("00:35:00.000", 4, -7.0),
            ("00:14:59.800", 5, -99.0),
            ("23:45:00.000", 4614, -18.0),
            ("23:59:59.999", 4614, 3.0),
        ]
        events = [
            dict(
                record_type="EVENT",
                event_id=f"boundary-{i}",
                event_time=f"2026-06-15T{at}+08:00",
                row=cell // 71,
                col=cell % 71,
                cell_id=cell,
                current_ka=peak,
                in_grid=True,
                data_version=version,
                source_sha256=sha,
                run_id=run_id,
                fault_injection="synthetic-boundary-test-only",
            )
            for i, (at, cell, peak) in enumerate(cases)
        ]
        begin = dict(
            record_type="BEGIN",
            run_id=run_id,
            event_time=START,
            end_exclusive=STOP,
            data_version=version,
            source_sha256=sha,
        )
        barrier = dict(
            record_type="BARRIER",
            run_id=run_id,
            event_time=events[-1]["event_time"],
            phase="before-end",
        )
        publish(topics[0], [begin, *events, barrier])
        wait_for(
            lambda: any(r["type"] == "BARRIER_ACK" for r in consume(topics[2])),
            "No boundary barrier ACK",
        )
        partial = consume(topics[1])
        assert not any(r["type"] in {"WINDOW_COMPLETE", "RUN_COMPLETE"} for r in partial)
        try:
            assemble(partial, sha, version)
        except ValueError:
            report["incomplete_day_rejected_before_end"] = True
        else:
            raise AssertionError("Incomplete day accepted")
        end = dict(
            record_type="END",
            run_id=run_id,
            event_time=STOP,
            expected_unique=9,
            expected_accepted=8,
            expected_outside=0,
            expected_duplicate=0,
            expected_conflict=0,
            expected_late=1,
        )
        publish(topics[0], [end])

        def completed():
            rows = consume(topics[1])
            return rows if any(r["type"] == "RUN_COMPLETE" for r in rows) else None

        rows = wait_for(completed, "No complete boundary run")
        dense, done = assemble(rows, sha, version)
        expected = {
            (0, 0): (2, 10.0),
            (0, 3): (1, 12.0),
            (1, 1): (1, None),
            (1, 2): (1, 5.0),
            (2, 4): (1, 7.0),
            (95, 4614): (2, 18.0),
        }
        assert {k: v for k, v in dense.items() if v[0]} == expected
        assert sum(v[0] for v in dense.values()) == 8
        assert done["counters"]["late"] == 1 and done["counters"]["disorderAccepted"] == 1
        report.update(
            input_cases=events,
            expected_cells=[
                dict(window=w, cell=c, count=n, peak=p) for (w, c), (n, p) in expected.items()
            ],
            counters=done["counters"],
            dense_cells_compared=len(dense),
            logical_output_records=len(logical(rows)),
            jar_sha256=hashlib.sha256(JAR.read_bytes()).hexdigest(),
            all_checks_passed=True,
        )
        evidence = path.with_suffix(".jsonl")
        evidence.write_text(
            "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows), encoding="utf-8"
        )
        report["output_evidence_sha256"] = hashlib.sha256(evidence.read_bytes()).hexdigest()
    except Exception as exc:
        report["error"] = repr(exc)
        raise
    finally:
        if job_id:
            docker("exec", JM, "/opt/flink/bin/flink", "cancel", job_id)
            wait_for(
                lambda: rest(f"/jobs/{job_id}")["state"] in {"CANCELED", "FAILED"},
                "Boundary job did not stop",
            )
            report["final_job_state"] = rest(f"/jobs/{job_id}")["state"]
        after = safety_snapshot()
        report["protection_checks_passed"] = before == after
        report["all_checks_passed"] &= report["protection_checks_passed"]
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert report["all_checks_passed"]
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "all_checks_passed",
                    "job_id",
                    "dense_cells_compared",
                    "incomplete_day_rejected_before_end",
                    "protection_checks_passed",
                )
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    run()
