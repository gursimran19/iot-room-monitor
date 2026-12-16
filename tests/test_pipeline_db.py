"""Integration tests against a real Postgres.

Set TEST_DATABASE_URL to run them (CI does this with a Postgres service container).
The tests create and drop their own schemas, so use a throwaway database.
"""

import json
import os
from datetime import UTC, datetime, timedelta

import pytest

psycopg = pytest.importorskip("psycopg")

from pipeline import db  # noqa: E402
from pipeline.ingest import Batch, write_batch  # noqa: E402
from pipeline.transform import run_transforms  # noqa: E402

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")

T0 = (datetime.now(UTC) - timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)


@pytest.fixture
def conn():
    c = db.connect(DSN, retries=3, delay_s=1)
    c.execute("DROP SCHEMA IF EXISTS raw CASCADE; DROP SCHEMA IF EXISTS analytics CASCADE;")
    db.apply_schema(c)
    yield c
    c.close()


def msg(device, i, motion, temp=21.0, hum=40.0, offset_s=None):
    ts = T0 + timedelta(seconds=offset_s if offset_s is not None else i * 10)
    body = {
        "device_id": device,
        "ts": int(ts.timestamp()),
        "seq": i,
        "temperature_c": temp,
        "humidity_pct": hum,
        "motion": motion,
        "rssi": -60,
    }
    return f"home/{device}/telemetry", json.dumps(body).encode()


def load(conn, messages):
    batch = Batch()
    for topic, payload in messages:
        batch.add(topic, payload)
    write_batch(conn, batch)


def scalar(conn, sql):
    return conn.execute(sql).fetchone()[0]


def test_ingest_is_idempotent_and_rejects_bad_messages(conn):
    good = [msg("dev-a", i, False) for i in range(5)]
    bad = [("home/dev-a/telemetry", b"not json"), msg("dev-a", 99, False, temp=500)]
    load(conn, good + bad)
    load(conn, good)  # MQTT redelivery of the same messages
    assert scalar(conn, "SELECT count(*) FROM raw.sensor_readings") == 5
    assert scalar(conn, "SELECT count(*) FROM raw.rejected_messages") == 2
    reasons = [r[0] for r in conn.execute("SELECT reason FROM raw.rejected_messages ORDER BY id")]
    assert "invalid JSON" in reasons[0] and "outside range" in reasons[1]


def test_hourly_climate(conn):
    # 360 readings = one hour at 10 s; motion in the first 90 readings (25 %)
    load(conn, [msg("dev-a", i, i < 90, temp=20.0 + (i % 2)) for i in range(360)])
    run_transforms(conn, since=T0 - timedelta(hours=1))
    row = conn.execute(
        "SELECT reading_count, temp_avg, temp_min, temp_max, motion_pct FROM analytics.hourly_climate"
    ).fetchone()
    assert row[0] == 360
    assert float(row[1]) == pytest.approx(20.5)
    assert (row[2], row[3]) == (20.0, 21.0)
    assert float(row[4]) == pytest.approx(25.0)


def test_occupancy_sessions_gaps_and_islands(conn):
    pattern = (
        [False] * 3
        + [True] * 6
        + [False] * 4
        + [True] * 2  # 40 s without motion: same session
        + [False] * 12  # 130 s without motion: room empty
        + [True] * 3
    )
    load(conn, [msg("dev-a", i, m) for i, m in enumerate(pattern)])
    # Motion again after a 5-minute data gap (device offline) starts a new session
    load(
        conn,
        [
            msg("dev-a", 100, True, offset_s=len(pattern) * 10 + 300),
            msg("dev-a", 101, True, offset_s=len(pattern) * 10 + 310),
        ],
    )
    run_transforms(conn, since=T0 - timedelta(hours=1))
    sessions = conn.execute(
        "SELECT readings, duration_seconds FROM analytics.occupancy_sessions ORDER BY session_start"
    ).fetchall()
    assert sessions == [(8, 110), (3, 20), (2, 10)]


def test_transforms_are_idempotent_and_handle_boundary_sessions(conn):
    pattern = [True] * 30 + [False] * 10 + [True] * 5  # 110 s gap -> two sessions
    load(conn, [msg("dev-a", i, m) for i, m in enumerate(pattern)])
    run_transforms(conn, since=T0 - timedelta(hours=1))
    first = conn.execute("SELECT session_start, readings FROM analytics.occupancy_sessions ORDER BY 1").fetchall()
    # Re-run with a cutoff in the middle of the first session: it must not be split or duplicated
    run_transforms(conn, since=T0 + timedelta(seconds=100))
    run_transforms(conn, since=T0 + timedelta(seconds=100))
    second = conn.execute("SELECT session_start, readings FROM analytics.occupancy_sessions ORDER BY 1").fetchall()
    assert first == second == [(T0, 30), (T0 + timedelta(seconds=400), 5)]
    assert scalar(conn, "SELECT count(*) FROM analytics.hourly_climate") == 1
    assert scalar(conn, "SELECT count(*) FROM analytics.transform_runs WHERE status = 'success'") == 3


def test_late_data_updates_hourly_summary(conn):
    load(conn, [msg("dev-a", i, False) for i in range(10)])
    run_transforms(conn, since=T0 - timedelta(hours=1))
    load(conn, [msg("dev-a", i, True) for i in range(10, 20)])  # arrives late
    run_transforms(conn, since=T0 - timedelta(hours=1))
    count, motion = conn.execute("SELECT reading_count, motion_pct FROM analytics.hourly_climate").fetchone()
    assert count == 20 and float(motion) == pytest.approx(50.0)


def test_device_health_view(conn):
    now = datetime.now(UTC)
    body = {
        "device_id": "dev-b",
        "ts": int(now.timestamp()),
        "seq": 1,
        "temperature_c": None,
        "humidity_pct": None,
        "motion": False,
        "rssi": -70,
    }
    load(conn, [("home/dev-b/telemetry", json.dumps(body).encode())])
    row = conn.execute(
        "SELECT status, readings_last_hour, sensor_failures_last_hour "
        "FROM analytics.device_health WHERE device_id = 'dev-b'"
    ).fetchone()
    assert row == ("online", 1, 1)
