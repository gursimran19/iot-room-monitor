"""Device simulator: publishes realistic Smart Room Monitor data to MQTT.

Lets anyone run the whole pipeline without hardware. It sends exactly the same
messages as the ESP32 firmware, plus a small share of bad messages so you can see
the validation / dead-letter path working.

    python -m simulator.simulator --devices 3 --backfill-hours 24
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import random
import time
from dataclasses import dataclass, field

import paho.mqtt.client as mqtt

log = logging.getLogger("simulator")


@dataclass
class SimDevice:
    device_id: str
    base_temp: float
    base_humidity: float
    rng: random.Random
    seq: int = 0
    occupied: bool = False
    temp_drift: float = 0.0
    pending_events: list = field(default_factory=list)

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq

    def step(self, ts: float, interval_s: float) -> dict:
        lt = time.localtime(ts)  # local time, so "evening" means your evening
        hour = lt.tm_hour + lt.tm_min / 60
        daily = math.sin((hour - 9) / 24 * 2 * math.pi)  # warmest mid-afternoon
        self.temp_drift = max(-1.0, min(1.0, self.temp_drift + self.rng.gauss(0, 0.03)))

        # Occupancy as a two-state Markov chain; more likely during the evening
        evening = 1.0 if 17 <= hour or hour < 1 else 0.3
        p_enter = 0.01 * evening * (interval_s / 10)
        p_leave = 0.03 * (interval_s / 10)
        was_occupied = self.occupied
        if self.occupied and self.rng.random() < p_leave:
            self.occupied = False
        elif not self.occupied and self.rng.random() < p_enter:
            self.occupied = True
        if self.occupied != was_occupied:
            self.pending_events.append("motion_start" if self.occupied else "motion_end")

        # People warm the room and add humidity
        temp = self.base_temp + 1.8 * daily + self.temp_drift + (0.6 if self.occupied else 0)
        hum = self.base_humidity - 4 * daily + (3 if self.occupied else 0) + self.rng.gauss(0, 0.8)

        failed = self.rng.random() < 0.01  # occasional DHT read failure
        return {
            "device_id": self.device_id,
            "ts": int(ts),
            "seq": self.next_seq(),
            "temperature_c": None if failed else round(temp + self.rng.gauss(0, 0.15), 1),
            "humidity_pct": None if failed else round(max(0, min(100, hum)), 1),
            # PIR misses a stationary person sometimes
            "motion": self.occupied and self.rng.random() < 0.9,
            "rssi": int(-55 + self.rng.gauss(0, 4)),
        }


def bad_message(dev: SimDevice, ts: float) -> tuple[str, bytes]:
    """Return one of several kinds of invalid message, for the dead-letter demo."""
    kind = dev.rng.choice(["range", "json", "type", "future"])
    topic = f"home/{dev.device_id}/telemetry"
    body = {
        "device_id": dev.device_id,
        "ts": int(ts),
        "seq": dev.next_seq(),
        "temperature_c": 21.0,
        "humidity_pct": 40.0,
        "motion": False,
        "rssi": -60,
    }
    if kind == "range":
        body["temperature_c"] = 327.6  # classic glitch value
    elif kind == "type":
        body["motion"] = "yes"
    elif kind == "future":
        body["ts"] = int(time.time()) + 3600  # device clock an hour ahead
    else:
        return topic, b'{"device_id": "' + dev.device_id.encode() + b'", "ts": '
    return topic, json.dumps(body).encode()


def publish(client: mqtt.Client, topic: str, payload: bytes) -> None:
    client.publish(topic, payload, qos=1).wait_for_publish(timeout=10)


def run(args) -> None:
    rng = random.Random(args.seed)
    devices = [
        SimDevice(
            f"sim-room-{i + 1}",
            base_temp=rng.uniform(19.5, 22.5),
            base_humidity=rng.uniform(32, 45),
            rng=random.Random(rng.random()),
        )
        for i in range(args.devices)
    ]

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"simulator-{rng.randint(0, 99999)}")
    client.connect(args.host, args.port, keepalive=30)
    client.loop_start()

    def emit(dev: SimDevice, ts: float, interval_s: float) -> None:
        reading = dev.step(ts, interval_s)
        for ev in dev.pending_events:
            publish(
                client,
                f"home/{dev.device_id}/event",
                json.dumps({"device_id": dev.device_id, "ts": int(ts), "seq": dev.next_seq(), "type": ev}).encode(),
            )
        dev.pending_events.clear()
        if rng.random() < 0.002:
            publish(
                client,
                f"home/{dev.device_id}/event",
                json.dumps(
                    {"device_id": dev.device_id, "ts": int(ts), "seq": dev.next_seq(), "type": "button"}
                ).encode(),
            )
        if rng.random() < args.bad_rate:
            publish(client, *bad_message(dev, ts))
        publish(client, f"home/{dev.device_id}/telemetry", json.dumps(reading).encode())

    now = time.time()
    if args.backfill_hours:
        start = now - args.backfill_hours * 3600
        steps = int(args.backfill_hours * 3600 / args.interval)
        log.info("Backfilling %d hours (%d messages per device)...", args.backfill_hours, steps)
        for i in range(steps):
            ts = start + i * args.interval
            for dev in devices:
                emit(dev, ts, args.interval)
        log.info("Backfill done")

    if args.no_live:
        client.loop_stop()
        client.disconnect()
        return

    log.info("Publishing live data every %ss for %d devices (Ctrl+C to stop)", args.interval, len(devices))
    try:
        while True:
            ts = time.time()
            for dev in devices:
                emit(dev, ts, args.interval)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        client.disconnect()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default=os.environ.get("MQTT_HOST", "localhost"))
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--devices", type=int, default=2)
    p.add_argument("--interval", type=float, default=10, help="seconds between readings")
    p.add_argument("--backfill-hours", type=float, default=0, help="first publish this much history")
    p.add_argument("--no-live", action="store_true", help="exit after the backfill")
    p.add_argument("--bad-rate", type=float, default=0.005, help="share of invalid messages")
    p.add_argument("--seed", type=int, default=None)
    args = p.parse_args()
    run(args)


if __name__ == "__main__":
    main()
