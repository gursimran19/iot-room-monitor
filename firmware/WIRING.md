# Wiring

| Part | Part pin | ESP32 pin |
|---|---|---|
| DHT11 / DHT22 | VCC | 3V3 |
| | DATA | GPIO 4 (add a 10 kΩ pull-up to 3V3 if your module has no resistor) |
| | GND | GND |
| PIR (HC-SR501) | VCC | 5V (VIN) |
| | OUT | GPIO 27 (HC-SR501 output is 3.3 V, safe for the ESP32) |
| | GND | GND |
| Push button | one leg | GPIO 14 |
| | other leg | GND (internal pull-up is used) |
| Green LED | anode (+) via 220 Ω | GPIO 25 |
| Red LED | anode (+) via 220 Ω | GPIO 26 |
| Both LEDs | cathode (−) | GND |

Notes
- The PIR needs about 30–60 s after power-up to settle. Early readings may show false motion.
- Turn the PIR's "time" potentiometer fully counter-clockwise for the shortest hold time. The firmware does its own latching.
- Pins can be changed at the top of `room_monitor.ino`.

## Flashing (Arduino IDE)
1. Install the ESP32 board package (Boards Manager → "esp32" by Espressif).
2. Install the libraries listed at the top of `room_monitor.ino`.
3. Copy `config.example.h` to `config.h` and fill it in.
4. Select your board (e.g. "ESP32 Dev Module"), upload, and open Serial Monitor at 115200 baud.

## Flashing (VS Code + PlatformIO)
```bash
cd firmware
cp room_monitor/config.example.h room_monitor/config.h   # then edit it
pio run -t upload && pio device monitor
```
