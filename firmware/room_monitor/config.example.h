// Copy this file to config.h and fill in your values.
// config.h is in .gitignore so your Wi-Fi password never ends up on GitHub.
#pragma once

#define WIFI_SSID      "your-wifi-name"
#define WIFI_PASSWORD  "your-wifi-password"

// IP address of the computer running `docker compose up` (same network as the ESP32)
#define MQTT_HOST      "192.168.1.50"
#define MQTT_PORT      1883
#define MQTT_USER      nullptr   // or "user" if you enable broker auth
#define MQTT_PASSWORD  nullptr

// Lowercase letters, digits, '-' or '_' only
#define DEVICE_ID      "esp32-sim"

#define SIMULATE_SENSORS 1