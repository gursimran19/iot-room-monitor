-- Occupancy sessions: periods when someone was in the room.
--
-- A "gaps and islands" query over the motion readings. PIR sensors miss people
-- who sit still, so one reading without motion does not end a session. The room
-- is treated as empty once there has been no motion for more than 90 seconds.

-- A session may have started before `pipeline.since`. Move the cutoff back to the
-- start of any such session so it is rebuilt whole instead of split in two.
SELECT set_config(
    'pipeline.occ_cutoff',
    LEAST(
        current_setting('pipeline.since')::timestamptz,
        COALESCE(
            (SELECT min(session_start)
               FROM analytics.occupancy_sessions
              WHERE session_end >= current_setting('pipeline.since')::timestamptz - INTERVAL '90 seconds'),
            current_setting('pipeline.since')::timestamptz
        )
    )::text,
    true
);

DELETE FROM analytics.occupancy_sessions
WHERE session_start >= current_setting('pipeline.occ_cutoff')::timestamptz;

INSERT INTO analytics.occupancy_sessions (
    device_id, session_start, session_end, duration_seconds, readings, updated_at
)
WITH motion_readings AS (
    SELECT device_id, ts,
           lag(ts) OVER (PARTITION BY device_id ORDER BY ts) AS prev_motion_ts
    FROM raw.sensor_readings
    WHERE motion
      AND ts >= current_setting('pipeline.occ_cutoff')::timestamptz
),
flagged AS (
    SELECT device_id, ts,
           CASE WHEN prev_motion_ts IS NULL
                  OR ts - prev_motion_ts > INTERVAL '90 seconds'
                THEN 1 ELSE 0 END AS is_new_session
    FROM motion_readings
),
islands AS (
    SELECT device_id, ts,
           sum(is_new_session) OVER (PARTITION BY device_id ORDER BY ts) AS session_no
    FROM flagged
)
SELECT device_id,
       min(ts)                                     AS session_start,
       max(ts)                                     AS session_end,
       extract(epoch FROM max(ts) - min(ts))::int  AS duration_seconds,
       count(*)                                    AS readings,
       now()
FROM islands
GROUP BY device_id, session_no;
