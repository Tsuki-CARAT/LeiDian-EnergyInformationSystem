"""Collect Flink REST metrics alongside the proven isolated Step 8 replay."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from realtime.flink_job import step6_scenarios as base  # noqa: E402
from realtime.flink_job.step8_metrics import (  # noqa: E402
    checkpoint_samples,
    collect_sample,
    summarize_samples,
)


def run(report_path):
    report_path = report_path.resolve()
    base_report_path = report_path.with_name(report_path.stem + "_base.json")
    report = {
        "phase": "step8-phase3-rest-metrics-monitor",
        "started_at": datetime.now().isoformat(),
        "base_report": str(base_report_path.relative_to(ROOT)),
        "all_checks_passed": False,
    }
    lines = []
    process_holder = {}

    def run_base():
        process = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "realtime/flink_job/step6_scenarios.py"),
                "--output",
                str(base_report_path),
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        process_holder["process"] = process
        for line in process.stdout:
            lines.append(line.rstrip())
            print(line.rstrip(), flush=True)
        process_holder["returncode"] = process.wait()

    thread = threading.Thread(target=run_base, daemon=True)
    thread.start()
    samples = []
    last_sample = 0.0
    try:
        while thread.is_alive():
            if base_report_path.exists():
                try:
                    current = json.loads(base_report_path.read_text(encoding="utf-8"))
                    job_id = current.get("job_id")
                    topics = current.get("topics") or []
                    run_id = current.get("run_id")
                    if job_id and len(topics) >= 1 and run_id and time.monotonic() - last_sample >= 1.0:
                        taskmanagers = base.rest("/taskmanagers").get("taskmanagers", [])
                        if taskmanagers:
                            try:
                                samples.append(
                                    collect_sample(
                                        job_id,
                                        run_id,
                                        taskmanagers[0]["id"],
                                        topics[0],
                                    )
                                )
                                last_sample = time.monotonic()
                            except Exception:
                                pass
                except Exception:
                    pass
            time.sleep(0.25)
    finally:
        thread.join()

    if not base_report_path.exists():
        raise RuntimeError("Base Step 8 report was not created")
    base_report = json.loads(base_report_path.read_text(encoding="utf-8"))
    report["base_job_id"] = base_report.get("job_id")
    report["base_run_id"] = base_report.get("run_id")
    report["base_topics"] = base_report.get("topics")
    report["base_returncode"] = process_holder.get("returncode")
    report["base_all_checks_passed"] = base_report.get("all_checks_passed")
    report["base_verification"] = base_report.get("verification")
    report["base_protection_checks_passed"] = base_report.get("protection_checks_passed")
    report["sample_count"] = len(samples)
    report["samples"] = samples
    report["metric_summary"] = summarize_samples(samples)
    report["checkpoint_samples"] = checkpoint_samples(samples)
    report["kafka_lag_samples"] = [
        sample["kafka"] for sample in samples if sample.get("kafka") is not None
    ]
    report["metrics_collected"] = bool(report["metric_summary"])
    report["collection_metric_names"] = sorted(report["metric_summary"])
    report["all_checks_passed"] = bool(
        base_report.get("all_checks_passed")
        and base_report.get("protection_checks_passed")
        and report["metrics_collected"]
    )
    report["finished_at"] = datetime.now().isoformat()
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if not report["all_checks_passed"]:
        raise AssertionError("Base replay or metrics collection failed; read report")
    print(
        json.dumps(
            {
                "all_checks_passed": report["all_checks_passed"],
                "base_job_id": report["base_job_id"],
                "sample_count": report["sample_count"],
                "metric_names": report["collection_metric_names"],
                "protection_checks_passed": report["base_protection_checks_passed"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results/realtime_step8_phase3_metrics_monitor.json")
    run(parser.parse_args().output)
