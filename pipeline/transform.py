"""Scheduled transform job: builds the analytics tables from raw data.

Runs every SQL file in sql/transforms/ in order, inside one transaction, for the
last TRANSFORM_LOOKBACK_HOURS of data. Every transform is idempotent, so a run
can be repeated or overlap with the previous one safely.

    python -m pipeline.transform            # run forever on a schedule
    python -m pipeline.transform --once     # run once (e.g. from cron or CI)
    python -m pipeline.transform --full     # rebuild everything from all raw data
"""

from __future__ import annotations

import argparse
import logging
import signal
import time
from datetime import UTC, datetime, timedelta

from . import db
from .config import Settings

log = logging.getLogger("transform")
TRANSFORM_DIR = db.SQL_DIR / "transforms"


def run_transforms(conn, since: datetime | None) -> None:
    """since=None means a full rebuild."""
    started = datetime.now(UTC)
    since_text = "-infinity" if since is None else since.isoformat()
    files = sorted(TRANSFORM_DIR.glob("*.sql"))
    try:
        with conn.transaction():
            conn.execute("SELECT set_config('pipeline.since', %s, true)", (since_text,))
            for path in files:
                t0 = time.monotonic()
                conn.execute(path.read_text())
                log.info("  %-32s %6.0f ms", path.name, (time.monotonic() - t0) * 1000)
        status, error = "success", None
    except Exception as exc:
        status, error = "failed", str(exc)
        log.exception("Transform run failed")
    with conn.transaction():
        conn.execute(
            """INSERT INTO analytics.transform_runs (started_at, finished_at, since, status, error)
               VALUES (%s, now(), %s::timestamptz, %s, %s)""",
            (started, since_text, status, error),
        )
    if error:
        raise RuntimeError(error)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="run once and exit")
    parser.add_argument("--full", action="store_true", help="rebuild from all raw data, then exit")
    args = parser.parse_args()

    settings = Settings()
    conn = db.connect(settings.pg_dsn)
    db.apply_schema(conn)

    first_run = conn.execute(
        "SELECT NOT EXISTS (SELECT 1 FROM analytics.transform_runs WHERE status = 'success')"
    ).fetchone()[0]
    if args.full or first_run:
        log.info("Full rebuild%s", " (first run)" if first_run and not args.full else "")
        run_transforms(conn, since=None)
        if args.full or args.once:
            return

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    while running:
        since = datetime.now(UTC) - timedelta(hours=settings.transform_lookback_hours)
        log.info("Transform run (since %s)", since.isoformat(timespec="seconds"))
        try:
            run_transforms(conn, since)
        except Exception:
            if args.once:
                raise
            # Reconnect in case the connection itself was the problem
            try:
                conn.close()
            except Exception:
                pass
            conn = db.connect(settings.pg_dsn)
        if args.once:
            return
        for _ in range(settings.transform_interval_s):
            if not running:
                break
            time.sleep(1)


if __name__ == "__main__":
    main()
