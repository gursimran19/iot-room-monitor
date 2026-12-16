import json
from datetime import UTC, datetime, timedelta

import pytest

from pipeline.validation import Event, Reading, ValidationError, parse_message

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
TOPIC = "home/esp32-bedroom/telemetry"


def telemetry(**overrides):
    body = {
        "device_id": "esp32-bedroom",
        "ts": int(NOW.timestamp()),
        "seq": 42,
        "temperature_c": 21.4,
        "humidity_pct": 38.0,
        "motion": True,
        "rssi": -61,
    }
    body.update(overrides)
    return json.dumps(body).encode()


def test_valid_reading():
    r = parse_message(TOPIC, telemetry(), now=NOW)
    assert isinstance(r, Reading)
    assert r.device_id == "esp32-bedroom"
    assert r.ts == NOW
    assert r.temperature_c == pytest.approx(21.4)
    assert r.motion is True


def test_failed_sensor_read_is_allowed_as_null():
    r = parse_message(TOPIC, telemetry(temperature_c=None, humidity_pct=None), now=NOW)
    assert r.temperature_c is None and r.humidity_pct is None


def test_valid_event():
    payload = json.dumps({"device_id": "esp32-bedroom", "ts": int(NOW.timestamp()), "seq": 1, "type": "button"})
    e = parse_message("home/esp32-bedroom/event", payload.encode(), now=NOW)
    assert isinstance(e, Event) and e.event_type == "button"


@pytest.mark.parametrize(
    "overrides, reason_part",
    [
        ({"temperature_c": 327.6}, "outside range"),
        ({"humidity_pct": -3}, "outside range"),
        ({"temperature_c": "21"}, "must be a number"),
        ({"temperature_c": True}, "must be a number"),
        ({"motion": "yes"}, "motion must be true or false"),
        ({"seq": -1}, "seq"),
        ({"seq": 1.5}, "seq"),
        ({"ts": int((NOW + timedelta(hours=1)).timestamp())}, "future"),
        ({"ts": 1000}, "older than"),  # ESP32 clock not synced yet (1970)
        ({"ts": 10**20}, "not a valid timestamp"),
        ({"device_id": "someone-else"}, "does not match topic"),
        ({"rssi": 20}, "rssi"),
    ],
)
def test_invalid_readings(overrides, reason_part):
    with pytest.raises(ValidationError) as exc:
        parse_message(TOPIC, telemetry(**overrides), now=NOW)
    assert reason_part in exc.value.reason
    assert exc.value.device_id == "esp32-bedroom"


def test_missing_field():
    body = json.loads(telemetry())
    del body["humidity_pct"]
    with pytest.raises(ValidationError, match="missing field 'humidity_pct'"):
        parse_message(TOPIC, json.dumps(body).encode(), now=NOW)


def test_malformed_json():
    with pytest.raises(ValidationError, match="invalid JSON"):
        parse_message(TOPIC, b'{"device_id": "esp32-bedroom", "ts": ', now=NOW)


@pytest.mark.parametrize("topic", ["home/esp32/status", "office/esp32/telemetry", "home/BAD ID/telemetry", "home/x"])
def test_bad_topics(topic):
    with pytest.raises(ValidationError):
        parse_message(topic, telemetry(), now=NOW)


def test_unknown_event_type():
    payload = json.dumps({"device_id": "esp32-bedroom", "ts": int(NOW.timestamp()), "seq": 1, "type": "explode"})
    with pytest.raises(ValidationError, match="unknown event type"):
        parse_message("home/esp32-bedroom/event", payload.encode(), now=NOW)
