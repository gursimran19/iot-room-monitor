-- Hourly climate + activity summary per device.
-- Incremental: only hours touched since `pipeline.since` are recomputed (upsert),
-- so late-arriving data is picked up and re-running gives the same result.

INSERT INTO analytics.hourly_climate AS hc (
    device_id, hour, reading_count, valid_climate_readings,
    temp_avg, temp_min, temp_max, humidity_avg, motion_pct, updated_at
)
SELECT
    device_id,
    date_trunc('hour', ts)                                         AS hour,
    count(*)                                                       AS reading_count,
    count(*) FILTER (WHERE temperature_c IS NOT NULL AND humidity_pct IS NOT NULL),
    round(avg(temperature_c)::numeric, 2)                          AS temp_avg,
    min(temperature_c)                                             AS temp_min,
    max(temperature_c)                                             AS temp_max,
    round(avg(humidity_pct)::numeric, 2)                           AS humidity_avg,
    round(100.0 * avg(motion::int), 1)                             AS motion_pct,
    now()
FROM raw.sensor_readings
WHERE ts >= date_trunc('hour', current_setting('pipeline.since')::timestamptz)
GROUP BY device_id, date_trunc('hour', ts)
ON CONFLICT (device_id, hour) DO UPDATE SET
    reading_count          = EXCLUDED.reading_count,
    valid_climate_readings = EXCLUDED.valid_climate_readings,
    temp_avg               = EXCLUDED.temp_avg,
    temp_min               = EXCLUDED.temp_min,
    temp_max               = EXCLUDED.temp_max,
    humidity_avg           = EXCLUDED.humidity_avg,
    motion_pct             = EXCLUDED.motion_pct,
    updated_at             = now();
