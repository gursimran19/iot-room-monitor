/*
 * Smart Room Monitor - ESP32 firmware
 *
 * Reads a DHT11/DHT22 (temperature + humidity) and a PIR motion sensor,
 * and publishes JSON telemetry to an MQTT broker every PUBLISH_INTERVAL_MS.
 * Motion changes and button presses are published immediately as events.
 *
 * LEDs:  green = blinks on every successful publish
 *        red   = on while Wi-Fi or MQTT is disconnected
 * Button: publishes a "button" event (use it to mark something, e.g. "window opened")
 *
 * Libraries (Arduino Library Manager):
 *   - DHT sensor library (Adafruit) + Adafruit Unified Sensor
 *   - PubSubClient (Nick O'Leary)
 *   - ArduinoJson (Benoit Blanchon) v7
 *
 * Copy config.example.h to config.h and fill in your Wi-Fi and broker details.
 *
 * Set SIMULATE_SENSORS to 1 in config.h to send realistic fake readings instead of
 * reading the sensors (for testing Wi-Fi, MQTT and the pipeline without them).
 */

#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <time.h>
#include "config.h"

#ifndef SIMULATE_SENSORS
#define SIMULATE_SENSORS 0
#endif

// ---------- Pins (change to match your wiring) ----------
#define DHT_PIN        4
#define DHT_TYPE       DHT11   // change to DHT22 if you have one
#define PIR_PIN        27
#define BUTTON_PIN     14      // button between pin and GND (internal pull-up)
#define LED_GREEN_PIN  25
#define LED_RED_PIN    26

// ---------- Timing ----------
const unsigned long PUBLISH_INTERVAL_MS = 10000;  // telemetry every 10 s
const unsigned long BUTTON_DEBOUNCE_MS  = 50;
const unsigned long GREEN_BLINK_MS      = 80;
const unsigned long RECONNECT_DELAY_MS  = 5000;

DHT dht(DHT_PIN, DHT_TYPE);
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

char topicTelemetry[64];
char topicEvent[64];
char topicStatus[64];

uint32_t seq = 0;
unsigned long lastPublish = 0;
unsigned long lastReconnectAttempt = 0;
unsigned long greenOnSince = 0;

bool lastPir = false;
bool motionSinceLastPublish = false;

bool buttonStable = HIGH;
bool buttonLastRead = HIGH;
unsigned long buttonChangedAt = 0;

// ---------- Simulated sensors (SIMULATE_SENSORS = 1) ----------
// Daily temperature/humidity cycle plus noise, and occupancy that comes and goes.
float simHourOfDay() {
  // configTime() runs in UTC; shift by -6 h so the cycle follows Winnipeg time (CST)
  float h = fmodf((float)(time(nullptr) % 86400) / 3600.0f - 6.0f, 24.0f);
  return h < 0 ? h + 24.0f : h;
}

float simTemperature() {
  float h = simHourOfDay();
  return 21.0f + 1.5f * sinf((h - 9.0f) / 24.0f * 2.0f * PI) + random(-10, 11) / 40.0f;
}

float simHumidity() {
  float h = simHourOfDay();
  return 38.0f - 4.0f * sinf((h - 9.0f) / 24.0f * 2.0f * PI) + random(-10, 11) / 20.0f;
}

bool simMotion(unsigned long nowMs) {
  // Called on every loop(), so the state only changes once every 10 s.
  static bool occupied = false;
  static bool detected = false;
  static unsigned long lastStep = 0;
  if (nowMs - lastStep >= 10000) {
    lastStep = nowMs;
    float h = simHourOfDay();
    int enterChance = (h >= 17 || h < 1) ? 8 : 2;   // busier in the evening (%)
    if (occupied && random(100) < 5) occupied = false;
    else if (!occupied && random(100) < enterChance) occupied = true;
    detected = occupied && random(100) < 90;  // a PIR misses a still person sometimes
  }
  return detected;
}

// ---------- Helpers ----------
bool timeIsSynced() {
  // Anything before 2024-01-01 means NTP has not synced yet
  return time(nullptr) > 1704067200;
}

void blinkGreen() {
  digitalWrite(LED_GREEN_PIN, HIGH);
  greenOnSince = millis();
}

bool publishJson(const char* topic, JsonDocument& doc, bool retained = false) {
  char buf[256];
  size_t n = serializeJson(doc, buf, sizeof(buf));
  bool ok = mqtt.publish(topic, (const uint8_t*)buf, n, retained);
  if (ok) blinkGreen();
  Serial.printf("[%s] %s %s\n", ok ? "OK" : "FAIL", topic, buf);
  return ok;
}

void publishEvent(const char* type) {
  if (!mqtt.connected() || !timeIsSynced()) return;
  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["ts"] = (uint32_t)time(nullptr);
  doc["seq"] = seq++;
  doc["type"] = type;
  publishJson(topicEvent, doc);
}

void publishTelemetry() {
  if (!mqtt.connected() || !timeIsSynced()) return;

#if SIMULATE_SENSORS
  float t = simTemperature();
  float h = simHumidity();
#else
  float t = dht.readTemperature();
  float h = dht.readHumidity();
#endif

  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["ts"] = (uint32_t)time(nullptr);
  doc["seq"] = seq++;
  // A failed DHT read returns NaN; send null so the pipeline can still use the motion data
  if (isnan(t)) doc["temperature_c"] = nullptr; else doc["temperature_c"] = roundf(t * 10) / 10.0;
  if (isnan(h)) doc["humidity_pct"]  = nullptr; else doc["humidity_pct"]  = roundf(h * 10) / 10.0;
  doc["motion"] = motionSinceLastPublish || lastPir;
  doc["rssi"] = WiFi.RSSI();

  if (publishJson(topicTelemetry, doc)) {
    motionSinceLastPublish = false;
  }
}

// ---------- Connectivity ----------
void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("Connecting to Wi-Fi %s", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(250);
    Serial.print(".");
  }
  Serial.println(WiFi.status() == WL_CONNECTED ? " connected" : " failed");
}

bool connectMqtt() {
  // Last will: broker marks the device offline if it drops off
  bool ok = mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASSWORD,
                         topicStatus, 1, true, "offline");
  if (ok) {
    mqtt.publish(topicStatus, "online", true);
    Serial.println("MQTT connected");
  } else {
    Serial.printf("MQTT connect failed, state=%d\n", mqtt.state());
  }
  return ok;
}

// ---------- Arduino ----------
void setup() {
  Serial.begin(115200);
  pinMode(PIR_PIN, INPUT_PULLDOWN);  // reads "no motion" if the sensor is unplugged
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(LED_GREEN_PIN, OUTPUT);
  pinMode(LED_RED_PIN, OUTPUT);
  digitalWrite(LED_RED_PIN, HIGH);

  snprintf(topicTelemetry, sizeof(topicTelemetry), "home/%s/telemetry", DEVICE_ID);
  snprintf(topicEvent,     sizeof(topicEvent),     "home/%s/event",     DEVICE_ID);
  snprintf(topicStatus,    sizeof(topicStatus),    "home/%s/status",    DEVICE_ID);

  dht.begin();
  randomSeed(esp_random());
  if (SIMULATE_SENSORS) Serial.println("SIMULATE_SENSORS is on: sending fake sensor values");
  connectWiFi();
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");  // timestamps are sent in UTC
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
}

void loop() {
  unsigned long now = millis();

  // Keep Wi-Fi and MQTT alive without blocking the loop for long
  if (WiFi.status() != WL_CONNECTED || !mqtt.connected()) {
    digitalWrite(LED_RED_PIN, HIGH);
    if (now - lastReconnectAttempt > RECONNECT_DELAY_MS) {
      lastReconnectAttempt = now;
      connectWiFi();
      if (WiFi.status() == WL_CONNECTED) connectMqtt();
    }
  } else {
    digitalWrite(LED_RED_PIN, LOW);
    mqtt.loop();
    // Announce the boot once the clock is synced (NTP can take a few seconds)
    static bool bootSent = false;
    if (!bootSent && timeIsSynced()) { publishEvent("boot"); bootSent = true; }
  }

  // PIR: publish motion edges immediately, and latch motion for the next telemetry
#if SIMULATE_SENSORS
  bool pir = simMotion(now);
#else
  bool pir = digitalRead(PIR_PIN) == HIGH;
#endif
  if (pir != lastPir) {
    lastPir = pir;
    publishEvent(pir ? "motion_start" : "motion_end");
  }
  if (pir) motionSinceLastPublish = true;

  // Button with debounce
  bool reading = digitalRead(BUTTON_PIN);
  if (reading != buttonLastRead) {
    buttonChangedAt = now;
    buttonLastRead = reading;
  }
  if (now - buttonChangedAt > BUTTON_DEBOUNCE_MS && reading != buttonStable) {
    buttonStable = reading;
    if (buttonStable == LOW) publishEvent("button");
  }

  // Periodic telemetry
  if (now - lastPublish >= PUBLISH_INTERVAL_MS) {
    lastPublish = now;
    publishTelemetry();
  }

  // Turn the green LED off after a short blink
  if (greenOnSince && now - greenOnSince > GREEN_BLINK_MS) {
    digitalWrite(LED_GREEN_PIN, LOW);
    greenOnSince = 0;
  }
}