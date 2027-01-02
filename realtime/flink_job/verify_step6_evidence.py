"""Revalidate saved step-6 evidence locally, without Docker, Kafka or network access."""

from __future__ import annotations

import hashlib
import json

from jsonschema import Draft202012Validator, FormatChecker
from step6_scenarios import JAR, ROOT, assemble, verify, verify_source


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    report = json.loads((ROOT / "results/realtime_step6_report.json").read_text(encoding="utf-8"))
    boundary = json.loads(
        (ROOT / "results/realtime_step6_boundaries.json").read_text(encoding="utf-8")
    )
    for item in (report, boundary):
        assert item["all_checks_passed"] and item["protection_checks_passed"]
        assert item["final_job_state"] == "CANCELED"
        assert item["watermark_delay_ms"] == 900000
        assert item["jar_sha256"] == sha(JAR)
    assert report["checkpoint_retained_after_cancel"]
    assert report["kafka_timestamp_type"] == "LogAppendTime"
    assert report["source_sha256"] == verify_source()
    for path, digest in report["source_files_sha256"].items():
        assert sha(ROOT / path) == digest, f"Source changed after acceptance: {path}"
    output = ROOT / report["output_evidence"]
    assert sha(output) == report["output_evidence_sha256"]
    rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    actual = verify(rows, report["audit_records"], report["source_sha256"])
    assert actual == report["verification"]
    late = [r for r in report["audit_records"] if r["type"] == "LATE_EVENT"]
    assert len(late) == 1 and late[0]["accepted"] == report["barrier_ack"]["accepted"]
    path = ROOT / "results/realtime_step6_boundaries.jsonl"
    assert sha(path) == boundary["output_evidence_sha256"]
    b_rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    dense, done = assemble(b_rows, boundary["source_sha256"], "step6-synthetic-boundary-fixture")
    expected = {
        (r["window"], r["cell"]): (r["count"], r["peak"]) for r in boundary["expected_cells"]
    }
    assert {k: v for k, v in dense.items() if v[0]} == expected
    assert sum(v[0] for v in dense.values()) == 8
    assert done["counters"] == boundary["counters"]
    assert boundary["synthetic_test_only"] and boundary["incomplete_day_rejected_before_end"]
    schema = json.loads(
        (ROOT / "realtime/kafka-flink/schemas/lightning-window-step6.schema.json").read_text(
            encoding="utf-8-sig"
        )
    )
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    for row in [*rows, *b_rows]:
        validator.validate(row)
    result = dict(
        all_checks_passed=True,
        real_output_records=len(rows),
        boundary_output_records=len(b_rows),
        dense_cells_compared=actual["dense_cells_compared"],
        count_differences=actual["count_differences"],
        peak_differences=actual["peak_differences"],
        source_hashes_match=True,
        late_before_fresh_post_restart_traffic=True,
        schemas_valid=True,
    )
    (ROOT / "results/realtime_step6_final_checks.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    run()
