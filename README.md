# Smart Room Monitor: ESP32 → MQTT → PostgreSQL data pipeline

An end-to-end IoT data pipeline. An ESP32 with a temperature/humidity sensor and a
PIR motion sensor streams readings over MQTT. A Python service validates every
message and loads it into PostgreSQL, scheduled SQL transforms turn the raw data
into hourly climate stats and room-occupancy sessions, and Grafana shows it all on
a live dashboard.

It runs with real hardware or with the built-in device simulator, so anyone can
start the whole stack with one command.

![24 hours of data through the pipeline](docs/pipeline-preview.png)

## Architecture

```mermaid
flowchart LR
    subgraph Device
        S[DHT11 + PIR + button] --> E[ESP32 firmware]
    end
    SIM[Device simulator] -.-> M
    E -- "JSON over MQTT<br/>home/&lt;id&gt;/telemetry, /event" --> M[(Mosquitto broker)]
    M --> I[Ingestor<br/>validate + batch]
    I -- valid --> R[(raw.sensor_readings<br/>raw.device_events)]
    I -- invalid --> D[(raw.rejected_messages<br/>dead-letter)]
    R --> T[Transformer<br/>scheduled SQL]
    T --> A[(analytics.hourly_climate<br/>analytics.occupancy_sessions)]
    R --> H[analytics.device_health view]
    A --> G[Grafana dashboard]
    H --> G
    D --> G
```

| Layer | Tech | What it does |
|---|---|---|
| Device | ESP32, C++ (Arduino) | Reads sensors, timestamps with NTP, publishes JSON every 10 s, motion and button events instantly, LED status, MQTT last-will for offline detection |
| Transport | MQTT (Mosquitto) | Decouples devices from the pipeline; QoS 1 delivery |
| Ingestion | Python, paho-mqtt, psycopg 3 | Schema and range validation, dead-letter table for bad messages, batched writes in one transaction, idempotent inserts, auto-reconnect |
| Storage | PostgreSQL 16 | `raw` layer (data as received) and `analytics` layer (modelled data) |
| Transform | SQL, run by a Python scheduler | Incremental upserts, gaps-and-islands sessionization, run log |
| Serving | Grafana (provisioned as code) | Live dashboard with climate, occupancy, device health and data quality |
| Quality | pytest, GitHub Actions | Unit tests plus integration tests against a real Postgres in CI |

## Data engineering details

- **Validation and dead-lettering.** Each message is checked for topic format, matching device ID, types, physical sensor ranges (a DHT "327.6 °C" glitch is rejected), and clock skew (future timestamps, or 1970 timestamps from a device that hasn't synced NTP yet). Bad messages are never dropped silently: they go to `raw.rejected_messages` with the reason.
- **Idempotent ingestion.** `(device_id, ts, seq)` is the natural key, so MQTT redeliveries and replays don't create duplicates.
- **Non-blocking design.** The MQTT client thread only puts messages on a queue. The main thread validates and writes in batches, so a slow database never drops the broker connection.
- **Incremental transforms.** Each run recomputes only a lookback window and upserts the results. Late-arriving data is picked up, and re-running a transform always gives the same result. The first run does a full rebuild automatically.
- **Sessionization.** `occupancy_sessions` is a gaps-and-islands query with window functions. PIR sensors miss people who sit still, so the room only counts as empty after 90 s with no motion. Sessions that cross the run window are rebuilt whole, not split.
- **Observability.** `analytics.device_health` shows online/offline status, data completeness, sensor read failures, rejected messages and Wi-Fi signal per device. Every transform run is logged in `analytics.transform_runs`.

## Quick start (no hardware needed)

Requires Docker.

```bash
git clone https://github.com/gursimran19/iot-room-monitor.git
cd iot-room-monitor
cp .env.example .env
docker compose --profile sim up -d --build
```

Open **http://localhost:3000**. The *Smart Room Monitor* dashboard loads with 24 hours of
simulated history from two rooms, and live data keeps arriving every 10 seconds.

Explore the data directly:

```bash
docker compose exec postgres psql -U iot -d iot
```
```sql
SELECT * FROM analytics.device_health;
SELECT * FROM analytics.hourly_climate ORDER BY hour DESC LIMIT 10;
SELECT reason, count(*) FROM raw.rejected_messages GROUP BY 1;
```

## Running it with a real ESP32

1. Wire the sensors as shown in [`firmware/WIRING.md`](firmware/WIRING.md).
2. Copy `firmware/room_monitor/config.example.h` to `config.h` and set your Wi-Fi, the IP of the computer running Docker, and a device ID.
3. Flash with the Arduino IDE or VS Code + PlatformIO (steps in `WIRING.md`).
4. Start the stack without the simulator: `docker compose up -d --build`.

The device shows up on the dashboard within a few seconds. The green LED blinks on every publish, and the red LED means Wi-Fi or MQTT is down.

### Message format

```jsonc
// home/esp32-bedroom/telemetry  (every 10 s)
{"device_id": "esp32-bedroom", "ts": 1765900800, "seq": 1042,
 "temperature_c": 21.4, "humidity_pct": 38.0, "motion": true, "rssi": -61}

// home/esp32-bedroom/event  (immediately)
{"device_id": "esp32-bedroom", "ts": 1765900803, "seq": 1043, "type": "motion_start"}
```

`temperature_c` / `humidity_pct` are `null` when a sensor read fails, so motion data is still kept.

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

pytest tests/test_validation.py                      # unit tests, no database needed
# Integration tests drop and recreate their schemas, so give them their own database
docker compose up -d postgres
docker compose exec postgres createdb -U iot iot_test
TEST_DATABASE_URL=postgresql://iot:change-me@localhost:5432/iot_test pytest
```

`make help` lists shortcuts. The Grafana dashboard is generated from
`scripts/build_dashboard.py`, so it can be reviewed as code, and the chart at the top
of this README comes from `scripts/make_preview.py`.

## Project structure

```
firmware/            ESP32 sketch, PlatformIO config, wiring guide
pipeline/
  validation.py      message parsing and validation rules
  ingest.py          MQTT → Postgres ingestion service
  transform.py       scheduled transform runner
  db.py              connection, schema, batched inserts
sql/
  schema.sql         raw + analytics schemas, device_health view
  transforms/        incremental SQL models, run in order
simulator/           fake devices that send the same messages as the firmware
grafana/             provisioned datasource + dashboard
tests/               unit + Postgres integration tests
```

## Security

This is a home-lab setup: the broker allows anonymous connections and Grafana allows
anonymous read-only viewing. Before exposing it beyond your local network, enable
Mosquitto password auth (and TLS), change every password in `.env`, and turn off
anonymous Grafana access.

## Ideas for next steps

- Swap the scheduler for Airflow or Dagster, and the SQL files for dbt models
- Alerts when a device goes offline or humidity leaves a comfort range
- Move raw data to Parquet in object storage for long-term retention
- Partition `raw.sensor_readings` by month, or use TimescaleDB hypertables

## License

MIT
