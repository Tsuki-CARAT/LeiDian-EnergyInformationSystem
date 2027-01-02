-- Finite validation job for the already-published historical sample.
-- Read the Kafka offsets available when this job starts, aggregate event-time
-- 15-minute tumbling windows, and emit sparse non-empty cells. Missing cells
-- are deliberately not filled with zero and no window-complete marker is sent.

SET 'pipeline.name' = 'lightning-15m-eventtime-validation';
SET 'execution.runtime-mode' = 'STREAMING';
SET 'table.local-time-zone' = 'Asia/Shanghai';
SET 'parallelism.default' = '1';
SET 'execution.checkpointing.interval' = '30 s';
SET 'execution.checkpointing.timeout' = '2 min';
SET 'execution.checkpointing.min-pause' = '10 s';
SET 'execution.checkpointing.max-concurrent-checkpoints' = '1';

CREATE TEMPORARY TABLE lightning_events (
    schema_version STRING,
    event_id STRING,
    event_time STRING,
    replay_ts STRING,
    `row` INT,
    `col` INT,
    cell_id INT,
    current_ka DOUBLE,
    stroke_type STRING,
    in_grid BOOLEAN,
    data_version STRING,
    source_sha256 STRING,
    source_row BIGINT,
    run_id STRING,
    event_ts AS CAST(REPLACE(SUBSTRING(event_time, 1, 23), 'T', ' ') AS TIMESTAMP(3)),
    WATERMARK FOR event_ts AS event_ts
) WITH (
    'connector' = 'kafka',
    'topic' = 'lightning-events',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'lightning-flink-15m-validation-v1',
    'scan.startup.mode' = 'earliest-offset',
    'scan.bounded.mode' = 'latest-offset',
    'format' = 'json',
    'json.ignore-parse-errors' = 'false',
    'json.fail-on-missing-field' = 'true'
);

CREATE TEMPORARY TABLE lightning_windows (
    run_id STRING,
    window_start TIMESTAMP(3),
    window_end TIMESTAMP(3),
    cell_id INT,
    data_version STRING,
    source_sha256 STRING,
    event_count BIGINT,
    max_abs_current_ka DOUBLE,
    window_complete BOOLEAN,
    PRIMARY KEY (run_id, window_start, cell_id, data_version) NOT ENFORCED
) WITH (
    'connector' = 'upsert-kafka',
    'topic' = 'lightning-windows',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.transaction.timeout.ms' = '900000',
    'sink.delivery-guarantee' = 'at-least-once',
    'sink.parallelism' = '1',
    'key.format' = 'json',
    'value.format' = 'json',
    'value.fields-include' = 'EXCEPT_KEY'
);

INSERT INTO lightning_windows
SELECT
    run_id,
    TUMBLE_START(event_ts, INTERVAL '15' MINUTES) AS window_start,
    TUMBLE_END(event_ts, INTERVAL '15' MINUTES) AS window_end,
    cell_id,
    data_version,
    source_sha256,
    COUNT(*) AS event_count,
    MAX(ABS(current_ka)) AS max_abs_current_ka,
    FALSE AS window_complete
FROM lightning_events
WHERE in_grid = TRUE
GROUP BY run_id, cell_id, data_version, source_sha256,
         TUMBLE(event_ts, INTERVAL '15' MINUTES);
