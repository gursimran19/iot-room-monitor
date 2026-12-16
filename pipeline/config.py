"""Settings, read from environment variables (see .env.example)."""

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    mqtt_host: str = field(default_factory=lambda: os.environ.get("MQTT_HOST", "localhost"))
    mqtt_port: int = field(default_factory=lambda: _int("MQTT_PORT", 1883))
    mqtt_topics: tuple = field(
        default_factory=lambda: tuple(os.environ.get("MQTT_TOPICS", "home/+/telemetry,home/+/event").split(","))
    )
    pg_dsn: str = field(
        default_factory=lambda: os.environ.get(
            "DATABASE_URL",
            "postgresql://{u}:{p}@{h}:{port}/{db}".format(
                u=os.environ.get("POSTGRES_USER", "iot"),
                p=os.environ.get("POSTGRES_PASSWORD", "iot"),
                h=os.environ.get("POSTGRES_HOST", "localhost"),
                port=os.environ.get("POSTGRES_PORT", "5432"),
                db=os.environ.get("POSTGRES_DB", "iot"),
            ),
        )
    )
    batch_size: int = field(default_factory=lambda: _int("BATCH_SIZE", 200))
    flush_interval_s: int = field(default_factory=lambda: _int("FLUSH_INTERVAL_S", 2))
    transform_interval_s: int = field(default_factory=lambda: _int("TRANSFORM_INTERVAL_S", 60))
    transform_lookback_hours: int = field(default_factory=lambda: _int("TRANSFORM_LOOKBACK_HOURS", 6))
