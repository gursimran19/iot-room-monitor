"""MQTT -> validate -> Postgres ingestion service.

The MQTT client runs on a background thread and only puts raw messages on a queue.
The main thread validates them and writes to Postgres in batches, so a slow
database never blocks the MQTT connection.
"""

from __future__ import annotations

import logging
import queue
import signal
import time
from dataclasses import dataclass, field

import paho.mqtt.client as mqtt

from . import db
from .config import Settings
from .validation import Event, Reading, ValidationError, parse_message

log = logging.getLogger("ingest")


@dataclass
class Batch:
    readings: list = field(default_factory=list)
    events: list = field(default_factory=list)
    rejected: list = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.readings) + len(self.events) + len(self.rejected)

    def add(self, topic: str, payload: bytes) -> None:
        try:
            msg = parse_message(topic, payload)
        except ValidationError as exc:
            text = payload.decode("utf-8", errors="replace")
            self.rejected.append((topic, exc.device_id, text, exc.reason))
            return
        if isinstance(msg, Reading):
            self.readings.append(msg)
        elif isinstance(msg, Event):
            self.events.append(msg)


def write_batch(conn, batch: Batch) -> None:
    """Write one batch in a single transaction (all or nothing)."""
    with conn.transaction():
        db.insert_readings(conn, batch.readings)
        db.insert_events(conn, batch.events)
        db.insert_rejected(conn, batch.rejected)
    log.info(
        "Flushed %d readings, %d events, %d rejected",
        len(batch.readings),
        len(batch.events),
        len(batch.rejected),
    )


class Ingestor:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.inbox: queue.Queue[tuple[str, bytes]] = queue.Queue(maxsize=100_000)
        self.running = True
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id="room-monitor-ingestor", clean_session=False
        )
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.on_disconnect = self._on_disconnect

    # --- MQTT callbacks (background thread) ---
    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("MQTT connect failed: %s", reason_code)
            return
        for topic in self.settings.mqtt_topics:
            client.subscribe(topic.strip(), qos=1)
        log.info("Connected to MQTT, subscribed to %s", ", ".join(self.settings.mqtt_topics))

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        log.warning("MQTT disconnected (%s); paho will reconnect", reason_code)

    def _on_message(self, client, userdata, msg):
        self.inbox.put((msg.topic, msg.payload))

    # --- main loop ---
    def run(self) -> None:
        conn = db.connect(self.settings.pg_dsn)
        db.apply_schema(conn)

        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.client.connect_async(self.settings.mqtt_host, self.settings.mqtt_port, keepalive=30)
        self.client.loop_start()

        batch = Batch()
        last_flush = time.monotonic()
        try:
            while self.running:
                try:
                    topic, payload = self.inbox.get(timeout=0.5)
                    batch.add(topic, payload)
                except queue.Empty:
                    pass
                due = time.monotonic() - last_flush >= self.settings.flush_interval_s
                if len(batch) >= self.settings.batch_size or (due and len(batch)):
                    conn = self._flush_with_retry(conn, batch)
                    batch = Batch()
                if due:
                    last_flush = time.monotonic()
            if len(batch):
                self._flush_with_retry(conn, batch)
        finally:
            self.client.loop_stop()
            self.client.disconnect()
            conn.close()

    def _flush_with_retry(self, conn, batch: Batch):
        while True:
            try:
                write_batch(conn, batch)
                return conn
            except Exception:  # connection lost, DB restart, etc.
                log.exception("Write failed; reconnecting to Postgres and retrying")
                try:
                    conn.close()
                except Exception:
                    pass
                time.sleep(2)
                conn = db.connect(self.settings.pg_dsn)

    def stop(self, *_):
        log.info("Shutting down...")
        self.running = False


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ingestor = Ingestor(Settings())
    signal.signal(signal.SIGTERM, ingestor.stop)
    signal.signal(signal.SIGINT, ingestor.stop)
    ingestor.run()


if __name__ == "__main__":
    main()
