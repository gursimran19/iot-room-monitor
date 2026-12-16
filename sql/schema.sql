-- Schema for the Smart Room Monitor pipeline.
-- Idempotent: safe to run on every service start.

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS analytics;

-- ---------------------------------------------------------------
-- RAW LAYER: validated messages exactly as the devices sent them
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.sensor_readings (
    id             BIGSERIAL PRIMARY KEY,
    device_id      TEXT        NOT NULL,
    ts             TIMESTAMPTZ NOT NULL,
    seq            BIGINT      NOT NULL,
    temperature_c  REAL,                 -- NULL when the DHT read failed
    humidity_pct   REAL,
    motion         BOOLEAN     NOT NULL,
    rssi           SMALLINT,
    ingested_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- seq restarts when the device reboots, so (device, ts, seq) is the natural key.
    -- It makes ingestion idempotent: replayed MQTT messages are ignored.
    CONSTRAINT uq_sensor_readings UNIQUE (device_id, ts, seq)
);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_device_ts ON raw.sensor_readings (device_id, ts);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_ts ON raw.sensor_readings (ts);

CREATE TABLE IF NOT EXISTS raw.device_events (
    id           BIGSERIAL PRIMARY KEY,
    device_id    TEXT        NOT NULL,
    ts           TIMESTAMPTZ NOT NULL,
    seq          BIGINT      NOT NULL,
    event_type   TEXT        NOT NULL,
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_device_events UNIQUE (device_id, ts, seq)
);
CREATE INDEX IF NOT EXISTS ix_device_events_device_ts ON raw.device_events (device_id, ts);

-- Dead-letter table: every message that failed validation, with the reason
CREATE TABLE IF NOT EXISTS raw.rejected_messages (
    id           BIGSERIAL PRIMARY KEY,
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    topic        TEXT        NOT NULL,
    device_id    TEXT,
    payload      TEXT        NOT NULL,
    reason       TEXT        NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rejected_received ON raw.rejected_messages (received_at);

-- ---------------------------------------------------------------
-- ANALYTICS LAYER: built by the transform job (sql/transforms/*.sql)
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analytics.hourly_climate (
    device_id      TEXT        NOT NULL,
    hour           TIMESTAMPTZ NOT NULL,
    reading_count  INTEGER     NOT NULL,
    valid_climate_readings INTEGER NOT NULL,
    temp_avg       NUMERIC(5,2),
    temp_min       REAL,
    temp_max       REAL,
    humidity_avg   NUMERIC(5,2),
    motion_pct     NUMERIC(5,1)  NOT NULL,  -- % of readings in the hour with motion
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (device_id, hour)
);

CREATE TABLE IF NOT EXISTS analytics.occupancy_sessions (
    device_id         TEXT        NOT NULL,
    session_start     TIMESTAMPTZ NOT NULL,
    session_end       TIMESTAMPTZ NOT NULL,
    duration_seconds  INTEGER     NOT NULL,
    readings          INTEGER     NOT NULL,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (device_id, session_start)
);

CREATE TABLE IF NOT EXISTS analytics.transform_runs (
    id           BIGSERIAL PRIMARY KEY,
    started_at   TIMESTAMPTZ NOT NULL,
    finished_at  TIMESTAMPTZ NOT NULL,
    since        TIMESTAMPTZ NOT NULL,
    status       TEXT        NOT NULL,
    error        TEXT
);

-- Always-fresh device health view (expects one reading every 10 s = 360 per hour)
CREATE OR REPLACE VIEW analytics.device_health AS
WITH last_hour AS (
    SELECT device_id,
           max(ts)  AS last_seen,
           count(*) AS readings_last_hour,
           count(*) FILTER (WHERE temperature_c IS NULL OR humidity_pct IS NULL) AS sensor_failures_last_hour,
           avg(rssi)::INT AS avg_rssi
    FROM raw.sensor_readings
    WHERE ts >= now() - INTERVAL '1 hour'
    GROUP BY device_id
),
ever AS (
    SELECT device_id, max(ts) AS last_seen FROM raw.sensor_readings GROUP BY device_id
),
rejects AS (
    SELECT device_id, count(*) AS rejected_last_hour
    FROM raw.rejected_messages
    WHERE received_at >= now() - INTERVAL '1 hour' AND device_id IS NOT NULL
    GROUP BY device_id
)
SELECT e.device_id,
       e.last_seen,
       CASE WHEN e.last_seen >= now() - INTERVAL '1 minute' THEN 'online' ELSE 'offline' END AS status,
       COALESCE(l.readings_last_hour, 0)                                    AS readings_last_hour,
       LEAST(100, ROUND(100.0 * COALESCE(l.readings_last_hour, 0) / 360, 1)) AS completeness_pct,
       COALESCE(l.sensor_failures_last_hour, 0)                             AS sensor_failures_last_hour,
       COALESCE(r.rejected_last_hour, 0)                                    AS rejected_last_hour,
       l.avg_rssi
FROM ever e
LEFT JOIN last_hour l USING (device_id)
LEFT JOIN rejects   r USING (device_id);
