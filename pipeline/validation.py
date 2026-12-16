"""Parse and validate MQTT messages from the devices.

Every message either becomes a Reading / Event, or raises ValidationError with a
human-readable reason that is stored in raw.rejected_messages.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

DEVICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# Physical limits of DHT22 (DHT11 is a subset). Values outside are sensor glitches.
LIMITS = {
    "temperature_c": (-40.0, 80.0),
    "humidity_pct": (0.0, 100.0),
}
RSSI_LIMITS = (-120, 0)
MAX_CLOCK_SKEW = timedelta(minutes=5)  # device clock ahead of the server
MAX_AGE = timedelta(days=7)  # reject stale replays / unsynced clocks
EVENT_TYPES = {"boot", "motion_start", "motion_end", "button"}
MAX_PAYLOAD_BYTES = 2048


class ValidationError(ValueError):
    def __init__(self, reason: str, device_id: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.device_id = device_id


@dataclass(frozen=True)
class Reading:
    device_id: str
    ts: datetime
    seq: int
    temperature_c: float | None
    humidity_pct: float | None
    motion: bool
    rssi: int | None


@dataclass(frozen=True)
class Event:
    device_id: str
    ts: datetime
    seq: int
    event_type: str


Message = Reading | Event


def _is_number(v) -> bool:
    # bool is a subclass of int in Python; a JSON true is not a valid number here
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def parse_topic(topic: str) -> tuple[str, str]:
    parts = topic.split("/")
    if len(parts) != 3 or parts[0] != "home":
        raise ValidationError(f"unexpected topic '{topic}'")
    _, device_id, kind = parts
    if not DEVICE_ID_RE.match(device_id):
        raise ValidationError(f"invalid device_id in topic '{device_id}'")
    if kind not in ("telemetry", "event"):
        raise ValidationError(f"unexpected message kind '{kind}'", device_id)
    return device_id, kind


def _parse_ts(value, device_id: str, now: datetime) -> datetime:
    if not _is_number(value) or not math.isfinite(value):
        raise ValidationError("ts must be a unix timestamp (seconds)", device_id)
    try:
        ts = datetime.fromtimestamp(value, tz=UTC)
    except (OverflowError, OSError, ValueError):
        raise ValidationError(f"ts {value!r} is not a valid timestamp", device_id) from None
    if ts > now + MAX_CLOCK_SKEW:
        raise ValidationError(f"ts {ts.isoformat()} is in the future", device_id)
    if ts < now - MAX_AGE:
        raise ValidationError(f"ts {ts.isoformat()} is older than {MAX_AGE.days} days", device_id)
    return ts


def _parse_seq(value, device_id: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValidationError("seq must be a non-negative integer", device_id)
    return value


def _parse_measurement(body: dict, name: str, device_id: str) -> float | None:
    if name not in body:
        raise ValidationError(f"missing field '{name}'", device_id)
    value = body[name]
    if value is None:  # sensor read failed on the device; allowed
        return None
    if not _is_number(value) or not math.isfinite(value):
        raise ValidationError(f"{name} must be a number or null", device_id)
    lo, hi = LIMITS[name]
    if not lo <= value <= hi:
        raise ValidationError(f"{name}={value} outside range [{lo}, {hi}]", device_id)
    return float(value)


def parse_message(topic: str, payload: bytes, now: datetime | None = None) -> Message:
    now = now or datetime.now(UTC)
    device_id, kind = parse_topic(topic)

    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ValidationError("payload too large", device_id)
    try:
        body = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"invalid JSON: {exc}", device_id) from None
    if not isinstance(body, dict):
        raise ValidationError("payload must be a JSON object", device_id)

    if body.get("device_id") != device_id:
        raise ValidationError(f"device_id in payload ({body.get('device_id')!r}) does not match topic", device_id)
    for required in ("ts", "seq"):
        if required not in body:
            raise ValidationError(f"missing field '{required}'", device_id)

    ts = _parse_ts(body["ts"], device_id, now)
    seq = _parse_seq(body["seq"], device_id)

    if kind == "event":
        event_type = body.get("type")
        if event_type not in EVENT_TYPES:
            raise ValidationError(f"unknown event type {event_type!r}", device_id)
        return Event(device_id, ts, seq, event_type)

    temperature = _parse_measurement(body, "temperature_c", device_id)
    humidity = _parse_measurement(body, "humidity_pct", device_id)

    motion = body.get("motion")
    if not isinstance(motion, bool):
        raise ValidationError("motion must be true or false", device_id)

    rssi = body.get("rssi")
    if rssi is not None:
        if not isinstance(rssi, int) or isinstance(rssi, bool) or not RSSI_LIMITS[0] <= rssi <= RSSI_LIMITS[1]:
            raise ValidationError(f"rssi={rssi!r} is not a valid dBm value", device_id)

    return Reading(device_id, ts, seq, temperature, humidity, motion, rssi)
