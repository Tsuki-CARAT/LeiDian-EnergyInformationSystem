# Flink 15-minute event-time validation

This job implements the M5 aggregation core in Flink SQL. It is a finite
validation run over Kafka offsets available when the job starts. It reads only
`lightning-events`, filters `in_grid=false`, and writes sparse non-empty cell aggregates to
`lightning-windows`.

Each output is keyed by `run_id/window_start/cell_id/data_version` and carries
event count, maximum absolute current, source SHA-256 and
`window_complete=false`. Missing cells are not emitted as observed zeros. This
step does not produce complete 65x71 frames, completion markers, late-event
side outputs, fault-injection tests, checkpoint recovery evidence or SSE. Those
belong to later approved steps.

The finite Kafka source uses `scan.bounded.mode=latest-offset`. Event timestamps
are parsed from the source ISO string without replacing the source event time.
The June 15 sample was verified in source order and aggregated against the
existing DuckDB/Parquet batch. The expected output has 4,751 non-empty
15-minute/cell keys across 92 non-empty 15-minute windows. The separate
minute-microbatch count is 566 and is reported only as source-arrival grouping.
The currently published sample has 12,168 unique event IDs. Duplicate-ID and
conflicting-payload failure injection is explicitly reserved for step 6, so
this SQL does not claim to have tested deduplication behavior yet.

After verifying that `lightning-windows` is empty, submit the SQL from the
project root to the current isolated JobManager.

```powershell
docker cp realtime/flink_sql/15m_window.sql lightning-flink-jm:/tmp/lightning-15m-window.sql
docker exec lightning-flink-jm /opt/flink/bin/sql-client.sh embedded `
  -D execution.target=remote -D rest.address=jobmanager -D rest.port=8081 `
  -f /tmp/lightning-15m-window.sql
python realtime/flink_sql/verify_15m_output.py --output results/realtime_flink_step5.json
```

The current validation finished successfully with 4,751 output records and
zero key, count, peak, or interval-end differences. The result JSON is saved at
`results/realtime_flink_step5.json`. The logical output contract is documented
in `realtime/kafka-flink/schemas/lightning-window-cell.schema.json`. The
checkpoint directory must be writable by the Flink service account.

Run from the project root after checking that `lightning-windows` is empty.
The SQL file is copied into the JobManager container and submitted to the
existing isolated JobManager. Do not run another Compose project for this job.

## Step 6 follow-up

The separate DataStream job in `../flink_job/` now validates deduplication, conflicts, late side outputs, checkpoint recovery and 96 completion markers. Its formal watermark delay is 15 minutes. This SQL remains the original bounded sparse baseline. Step-6 fault injections use isolated topics and leave the three accepted topics unchanged. See `../../docs/kafka-flink-step6-report.md`.
