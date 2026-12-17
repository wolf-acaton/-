// Aklima room controller (issue #5)
//
// Reads three kinds of sensors in one room and reports them to the server:
//   1. presence      - LD2410 mmWave radar (also sees students sitting still)
//   2. room_temp     - DS18B20 somewhere in the room, away from the ACs
//   3. temp_near_ac  - one DS18B20 in front of each AC's air outlet:
//                      cold air = the AC is cooling, even if it was turned on by remote
//
// The message is exactly the one the simulator sends (hardware/simulator/model.py,
// readings()), so the server cannot tell a real room from a simulated one:
//   POST SERVER_URL
//   {"controller_id": "esp32-101", "room_id": "101", "timestamp": "2026-12-17T09:30:00",
//    "presence": true, "room_temp": 25.4,
//    "acs": [{"ac_id": "101-A", "temp_near_ac": 14.2}, {"ac_id": "101-B", "temp_near_ac": 26.0}]}
// A sensor that does not answer is simply left out of the message. The server then
// knows that sensor is broken (BR-18) and, for presence, does not turn ACs off.
//
// When it sends: every 5 minutes, and also as soon as presence changes (after it has
// been stable for a few seconds), so the "empty room" rule (BR-06) starts on time.

#include <Arduino.h>
#include <cmath>
#include <WiFi.h>
#include <HTTPClient.h>
#include <time.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ld2410.h>
#include <ArduinoJson.h>

#if __has_include("config.h")
#include "config.h"
#else
#error "Missing include/config.h - copy include/config.example.h to include/config.h and fill it in (see README.md)"
#endif

// ---------------------------------------------------------------- configuration
struct AcSensor {
  const char *acId;
  DeviceAddress address;
};

static DeviceAddress ROOM_ADDRESS = ROOM_SENSOR_ADDRESS;
static AcSensor AC_LIST[] = AC_SENSORS;
static const size_t AC_COUNT = sizeof(AC_LIST) / sizeof(AC_LIST[0]);

static const char *CONTROLLER_ID_PREFIX = "esp32-";
static const char *TIMEZONE_ISRAEL = "IST-2IDT,M3.4.4/26,M10.5.0";

// ---------------------------------------------------------------- hardware objects
OneWire oneWire(PIN_ONEWIRE);
DallasTemperature thermometers(&oneWire);
ld2410 radar;

// ---------------------------------------------------------------- state
bool reportedPresence = false;      // the value we told the server
bool presenceKnown = false;         // have we ever had a reading from the radar?
bool rawPresence = false;           // what the radar says right now
unsigned long rawChangedAt = 0;     // when rawPresence last changed

unsigned long lastSendAt = 0;       // last successful send
unsigned long lastAttemptAt = 0;    // last attempt (successful or not)
bool sendPending = true;            // send as soon as possible (true: right after boot)
bool serverOk = false;
bool radarStarted = false;

// ---------------------------------------------------------------- helpers
static bool isConfigured(const DeviceAddress a) {
  for (int i = 0; i < 8; i++)
    if (a[i] != 0) return true;
  return false;
}

static void printAddress(const DeviceAddress a) {
  Serial.print("{");
  for (int i = 0; i < 8; i++) {
    Serial.printf("0x%02X", a[i]);
    if (i < 7) Serial.print(", ");
  }
  Serial.print("}");
}

// Returns NAN when the sensor is missing, unplugged, or not configured.
static float readTemp(const DeviceAddress a) {
  if (!isConfigured(a)) return NAN;
  float t = thermometers.getTempC(a);
  if (t == DEVICE_DISCONNECTED_C) return NAN;
  if (t == 85.0f) return NAN;  // the DS18B20 power-on value, not a real reading
  if (t < -20.0f || t > 70.0f) return NAN;
  return roundf(t * 10.0f) / 10.0f;
}

static bool clockSynced() {
  struct tm now;
  return getLocalTime(&now, 0) && now.tm_year + 1900 >= 2024;
}

static String isoTimestamp() {
  struct tm now;
  if (!getLocalTime(&now, 0)) return "";
  char buf[24];
  strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%S", &now);
  return String(buf);
}

// Lists every DS18B20 on the wire, ready to paste into config.h.
static void scanThermometers() {
  thermometers.begin();
  int n = thermometers.getDeviceCount();
  thermometers.requestTemperatures();
  Serial.printf("\n[scan] %d temperature sensor(s) found on pin %d\n", n, PIN_ONEWIRE);
  for (int i = 0; i < n; i++) {
    DeviceAddress a;
    if (!thermometers.getAddress(a, i)) continue;
    Serial.print("  ");
    printAddress(a);
    Serial.printf("   now %.1f C", thermometers.getTempC(a));
    if (memcmp(a, ROOM_ADDRESS, 8) == 0) Serial.print("   <- room sensor");
    for (size_t k = 0; k < AC_COUNT; k++)
      if (memcmp(a, AC_LIST[k].address, 8) == 0) Serial.printf("   <- %s", AC_LIST[k].acId);
    Serial.println();
  }
  if (n == 0) Serial.println("  none - check the wiring and the 4.7k resistor (README.md)");
  Serial.println("  Tip: hold one sensor in your hand for 20 seconds and type `scan` again to see which one it is.\n");
}

// ---------------------------------------------------------------- WiFi
static void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("[wifi] connecting to \"%s\"", WIFI_SSID);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf(" ok, IP %s, signal %d dBm\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
    configTzTime(TIMEZONE_ISRAEL, "pool.ntp.org", "time.google.com");
  } else {
    Serial.println(" not yet (will keep trying in the background)");
  }
}

// ---------------------------------------------------------------- presence
static void updatePresence() {
  if (!radarStarted) return;
  radar.read();
  if (!radar.isConnected()) return;

  bool now = radar.presenceDetected();
  if (!presenceKnown) {  // first reading after boot
    presenceKnown = true;
    rawPresence = reportedPresence = now;
    rawChangedAt = millis();
    return;
  }
  if (now != rawPresence) {
    rawPresence = now;
    rawChangedAt = millis();
  }
  // Report a change only once it has been stable, so one person turning around
  // does not make the room "empty" for a second.
  if (rawPresence != reportedPresence && millis() - rawChangedAt >= PRESENCE_STABLE_SEC * 1000UL) {
    reportedPresence = rawPresence;
    Serial.printf("[presence] room is now %s\n", reportedPresence ? "OCCUPIED" : "EMPTY");
    sendPending = true;
  }
}

static bool radarAlive() {
  return radarStarted && presenceKnown && radar.isConnected();
}

// ---------------------------------------------------------------- the message
static String buildMessage() {
  thermometers.requestTemperatures();  // ~750 ms for 12-bit readings

  JsonDocument doc;
  doc["controller_id"] = String(CONTROLLER_ID_PREFIX) + ROOM_ID;
  doc["room_id"] = ROOM_ID;
  if (clockSynced()) doc["timestamp"] = isoTimestamp();

  if (radarAlive()) doc["presence"] = reportedPresence;

  float roomTemp = readTemp(ROOM_ADDRESS);
  if (!std::isnan(roomTemp)) doc["room_temp"] = roomTemp;

  JsonArray acs = doc["acs"].to<JsonArray>();
  for (size_t i = 0; i < AC_COUNT; i++) {
    JsonObject item = acs.add<JsonObject>();
    item["ac_id"] = AC_LIST[i].acId;
    float t = readTemp(AC_LIST[i].address);
    if (!std::isnan(t)) item["temp_near_ac"] = t;
  }

  String body;
  serializeJson(doc, body);
  return body;
}

static bool sendReading() {
  String body = buildMessage();
  lastAttemptAt = millis();

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[send] no WiFi, will retry");
    return false;
  }

  HTTPClient http;
  http.setTimeout(5000);
  http.begin(SERVER_URL);
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body);
  http.end();

  bool ok = code >= 200 && code < 300;
  Serial.printf("[send] %s -> %d %s\n", body.c_str(), code, ok ? "ok" : "FAILED");
  if (!ok && serverOk) Serial.printf("[send] cannot reach %s, retrying every %d s\n", SERVER_URL, RETRY_SEC);
  if (ok && !serverOk) Serial.println("[send] server reachable");
  serverOk = ok;
  return ok;
}

// ---------------------------------------------------------------- status LED
// Fast blink: no WiFi. Slow blink: WiFi ok but the server does not answer. Off: all good.
static void updateLed() {
  unsigned long period = 0;
  if (WiFi.status() != WL_CONNECTED) period = 250;
  else if (!serverOk) period = 1000;
  digitalWrite(PIN_STATUS_LED, period && (millis() / period) % 2 ? HIGH : LOW);
}

// ---------------------------------------------------------------- serial commands
static void handleSerial() {
  if (!Serial.available()) return;
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  if (cmd == "scan") scanThermometers();
  else if (cmd == "send") sendPending = true;
  else if (cmd == "status") {
    Serial.printf("[status] room %s | WiFi %s | server %s | radar %s | presence %s\n", ROOM_ID,
                  WiFi.status() == WL_CONNECTED ? "ok" : "down", serverOk ? "ok" : "not answering",
                  radarAlive() ? "ok" : "NOT CONNECTED", reportedPresence ? "occupied" : "empty");
  } else if (cmd.length()) {
    Serial.println("commands: scan | send | status");
  }
}

// ---------------------------------------------------------------- main
void setup() {
  Serial.begin(115200);
  delay(300);
  pinMode(PIN_STATUS_LED, OUTPUT);
  Serial.printf("\n=== Aklima room controller, room %s, %u AC(s) ===\n", ROOM_ID, (unsigned)AC_COUNT);

  scanThermometers();
  thermometers.setResolution(12);
  thermometers.setWaitForConversion(true);

  Serial2.begin(256000, SERIAL_8N1, PIN_RADAR_RX, PIN_RADAR_TX);
  radarStarted = radar.begin(Serial2);
  Serial.printf("[radar] LD2410 %s\n", radarStarted ? "connected" : "NOT FOUND - check wiring (README.md)");

  connectWifi();
}

void loop() {
  updatePresence();
  handleSerial();
  updateLed();

  unsigned long now = millis();
  if (now - lastSendAt >= SEND_INTERVAL_SEC * 1000UL) sendPending = true;

  // Right after boot, give the radar and the clock a few seconds so the first
  // message is complete (otherwise the server would think the radar is broken).
  bool warmingUp = now < 15000UL && ((radarStarted && !presenceKnown) || !clockSynced());
  if (warmingUp) {
    delay(20);
    return;
  }

  bool spacedOut = lastAttemptAt == 0 || now - lastAttemptAt >= MIN_SECONDS_BETWEEN_SENDS * 1000UL;
  bool retryDue = serverOk || lastAttemptAt == 0 || now - lastAttemptAt >= RETRY_SEC * 1000UL;
  if (sendPending && spacedOut && retryDue) {
    if (sendReading()) {
      sendPending = false;
      lastSendAt = millis();
    }
  }
  delay(20);
}
