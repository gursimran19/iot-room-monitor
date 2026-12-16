"""Database helpers: schema setup and batched, idempotent inserts."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from pathlib import Path

import psycopg

from .validation import Event, Reading

log = logging.getLogger(__name__)

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
SCHEMA_LOCK_ID = 727001  # arbitrary advisory-lock key so services don't race on startup


def connect(dsn: str, retries: int = 30, delay_s: float = 2.0) -> psycopg.Connection:
    """Connect with retries, since Postgres may still be starting in Docker."""
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            # autocommit + explicit conn.transaction() blocks = clear transaction boundaries
            return psycopg.connect(dsn, autocommit=True)
        except psycopg.OperationalError as exc:
            last_exc = exc
            log.warning("Postgres not ready (attempt %d/%d): %s", attempt, retries, exc)
            time.sleep(delay_s)
    raise last_exc


def apply_schema(conn: psycopg.Connection) -> None:
    sql = (SQL_DIR / "schema.sql").read_text()
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK_ID,))
        conn.execute(sql)
    log.info("Schema is up to date")


def insert_readings(conn: psycopg.Connection, readings: Iterable[Reading]) -> int:
    rows = [(r.device_id, r.ts, r.seq, r.temperature_c, r.humidity_pct, r.motion, r.rssi) for r in readings]
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO raw.sensor_readings
                (device_id, ts, seq, temperature_c, humidity_pct, motion, rssi)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT ON CONSTRAINT uq_sensor_readings DO NOTHING
            """,
            rows,
        )
    return len(rows)


def insert_events(conn: psycopg.Connection, events: Iterable[Event]) -> int:
    rows = [(e.device_id, e.ts, e.seq, e.event_type) for e in events]
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO raw.device_events (device_id, ts, seq, event_type)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT ON CONSTRAINT uq_device_events DO NOTHING
            """,
            rows,
        )
    return len(rows)


def insert_rejected(conn: psycopg.Connection, rejected: Iterable[tuple]) -> int:
    """rejected: (topic, device_id or None, payload_text, reason)"""
    rows = list(rejected)
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO raw.rejected_messages (topic, device_id, payload, reason) VALUES (%s, %s, %s, %s)",
            rows,
        )
    return len(rows)
