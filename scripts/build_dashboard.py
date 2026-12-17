"""Generates grafana/dashboards/room_monitor.json (keeps the dashboard reviewable as code)."""

import json
from pathlib import Path

DS = {"type": "grafana-postgresql-datasource", "uid": "room-monitor-pg"}
panels = []
_next_id = [1]


def target(sql, fmt="table"):
    return {
        "refId": "A",
        "datasource": DS,
        "rawQuery": True,
        "editorMode": "code",
        "format": fmt,
        "rawSql": sql.strip(),
    }


def panel(kind, title, sql, x, y, w, h, fmt="table", unit=None, extra=None, description=None):
    p = {
        "id": _next_id[0],
        "type": kind,
        "title": title,
        "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [target(sql, fmt)],
        "fieldConfig": {"defaults": {}, "overrides": []},
        "options": {},
    }
    if unit:
        p["fieldConfig"]["defaults"]["unit"] = unit
    if description:
        p["description"] = description
    if extra:
        for k, v in extra.items():
            p[k] = v if not isinstance(v, dict) else {**p.get(k, {}), **v}
    _next_id[0] += 1
    panels.append(p)


stat_opts = {
    "options": {
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        "colorMode": "value",
        "graphMode": "none",
        "textMode": "value",
    }
}

panel(
    "stat",
    "Devices online",
    "SELECT count(*) FILTER (WHERE status = 'online') AS online FROM analytics.device_health",
    0,
    0,
    6,
    4,
    extra=stat_opts,
)
panel(
    "stat",
    "Readings (last hour)",
    "SELECT coalesce(sum(readings_last_hour), 0) AS readings FROM analytics.device_health",
    6,
    0,
    6,
    4,
    extra=stat_opts,
)
panel(
    "stat",
    "Rejected messages (last hour)",
    "SELECT count(*) AS rejected FROM raw.rejected_messages WHERE received_at >= now() - interval '1 hour'",
    12,
    0,
    6,
    4,
    extra=stat_opts,
    description="Messages that failed validation (dead-letter table)",
)
panel(
    "stat",
    "Occupied time in range",
    """SELECT coalesce(sum(duration_seconds), 0) AS occupied
         FROM analytics.occupancy_sessions WHERE $__timeFilter(session_start)""",
    18,
    0,
    6,
    4,
    unit="s",
    extra=stat_opts,
)

ts_opts = {"fieldConfig": {"defaults": {"custom": {"lineWidth": 2, "fillOpacity": 8, "spanNulls": False}}}}
panel(
    "timeseries",
    "Temperature",
    """SELECT ts AS time, device_id AS metric, temperature_c AS value
         FROM raw.sensor_readings WHERE $__timeFilter(ts) ORDER BY 1""",
    0,
    4,
    12,
    8,
    fmt="time_series",
    unit="celsius",
    extra=ts_opts,
)
panel(
    "timeseries",
    "Humidity",
    """SELECT ts AS time, device_id AS metric, humidity_pct AS value
         FROM raw.sensor_readings WHERE $__timeFilter(ts) ORDER BY 1""",
    12,
    4,
    12,
    8,
    fmt="time_series",
    unit="humidity",
    extra=ts_opts,
)
panel(
    "timeseries",
    "Room activity by hour (% of readings with motion)",
    """SELECT hour AS time, device_id AS metric, motion_pct AS value
         FROM analytics.hourly_climate WHERE hour > $__timeFrom()::timestamptz - interval '1 hour'
           AND hour <= $__timeTo()::timestamptz
         ORDER BY 1""",
    0,
    12,
    12,
    8,
    fmt="time_series",
    unit="percent",
    extra={
        "fieldConfig": {
            "defaults": {"custom": {"drawStyle": "bars", "fillOpacity": 60, "lineWidth": 1}, "max": 100, "min": 0}
        }
    },
)
panel(
    "timeseries",
    "Hourly average temperature",
    """SELECT hour AS time, device_id AS metric, temp_avg AS value
         FROM analytics.hourly_climate WHERE hour > $__timeFrom()::timestamptz - interval '1 hour'
           AND hour <= $__timeTo()::timestamptz
         ORDER BY 1""",
    12,
    12,
    12,
    8,
    fmt="time_series",
    unit="celsius",
    extra={"fieldConfig": {"defaults": {"custom": {"lineWidth": 2, "showPoints": "always"}}}},
)
panel(
    "table",
    "Recent occupancy sessions",
    """SELECT device_id AS "Device", session_start AS "Start", session_end AS "End",
                round(duration_seconds / 60.0, 1) AS "Minutes"
         FROM analytics.occupancy_sessions WHERE $__timeFilter(session_start)
         ORDER BY session_start DESC LIMIT 50""",
    0,
    20,
    12,
    9,
)
panel(
    "table",
    "Device health",
    """SELECT device_id AS "Device", status AS "Status", last_seen AS "Last seen",
                completeness_pct AS "Data completeness %", sensor_failures_last_hour AS "Sensor failures (1h)",
                rejected_last_hour AS "Rejected (1h)", avg_rssi AS "Wi-Fi RSSI"
         FROM analytics.device_health ORDER BY device_id""",
    12,
    20,
    12,
    5,
)
panel(
    "table",
    "Latest rejected messages",
    """SELECT received_at AS "Received", device_id AS "Device", reason AS "Reason", payload AS "Payload"
         FROM raw.rejected_messages ORDER BY received_at DESC LIMIT 20""",
    12,
    25,
    12,
    4,
)

dashboard = {
    "uid": "room-monitor",
    "title": "Smart Room Monitor",
    "tags": ["iot", "esp32"],
    "timezone": "browser",
    "schemaVersion": 39,
    "refresh": "30s",
    "time": {"from": "now-24h", "to": "now"},
    "panels": panels,
    "editable": True,
}
out = Path(__file__).resolve().parent.parent / "grafana" / "dashboards" / "room_monitor.json"
out.write_text(json.dumps(dashboard, indent=2) + "\n")
print(f"Wrote {out} ({len(panels)} panels)")
