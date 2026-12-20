// Aklima room controller
//
// Issue #5 - reads three kinds of sensors in one room and reports them to the server:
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
// The message also carries "command_url", so the server knows where to send commands
// (the backend ignores fields it does not know, so this is safe).
//
// Issue #10 - controls the ACs over IR, like pressing the remote (ir_control.cpp).
// The server sends commands exactly as it sends them to the simulator:
//   POST http://<controller IP>:8100/command
//   {"ac_id": "101-A", "action": "on" | "off" | "set", "setpoint": 24, "mode": "cool", "channel": "ir"}
//   -> 200 {"ac_id": "101-A", "sent": true, "channel": "ir"}
// IR is one-way, so "sent" does not mean "obeyed". VERIFY_DELAY_SEC after a command the
// controller sends a reading, and the server checks the temperature next to the AC (spec 6.6).
//
// Issue #11 - relay on the contactor + current measurement (relay_control.cpp).
//   POST /command {"ac_id": "101-A", "action": "off", "channel": "relay"}   -> AC disconnected
//   POST /command {"ac_id": "101-A", "action": "on",  "channel": "relay"}   -> power back
// Every AC with a current sensor gets "current_amps" in the reading: the average current since
// the last reading, the same field and meaning as in the simulator.
//
// Issue #115 - every command must be signed by the server with this room's COMMAND_KEY, and be less
// than a minute old (command_auth.cpp). Anything else gets 401 and is not done.
//
// Issue #16 - backup without a server (offline_backup.cpp). The server's answer to every reading
// carries "backup" (closing time, rule values...), kept in flash. When the server does not answer
// for 10 minutes, the controller runs the night shutdown (BR-12) and the computer room protection
// (BR-10) itself, and reports what it did in "offline_actions" of the next message that gets through.

#include <Arduino.h>
#include <cmath>
#include <WiFi.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <time.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ld2410.h>
#include <ArduinoJson.h>

#include "command_auth.h"
#include "ir_control.h"
#include "offline_backup.h"
#include "relay_control.h"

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
static const char *AC_IDS[AC_COUNT];  // for the backup (#16), filled in setup()

static const char *CONTROLLER_ID_PREFIX = "esp32-";
static const char *TIMEZONE_ISRAEL = "IST-2IDT,M3.4.4/26,M10.5.0";

// ---------------------------------------------------------------- hardware objects
OneWire oneWire(PIN_ONEWIRE);
DallasTemperature thermometers(&oneWire);
ld2410 radar;
WebServer commandServer(COMMAND_PORT);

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
unsigned long verifyAt = 0;         // send a reading at this time to verify a command (0 = none)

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
// reported: how many "offline_actions" went into the message (#16).
static String buildMessage(size_t &reported) {
  thermometers.requestTemperatures();  // ~750 ms for 12-bit readings

  JsonDocument doc;
  doc["controller_id"] = String(CONTROLLER_ID_PREFIX) + ROOM_ID;
  doc["room_id"] = ROOM_ID;
  if (clockSynced()) doc["timestamp"] = isoTimestamp();
  if (WiFi.status() == WL_CONNECTED)
    doc["command_url"] = "http://" + WiFi.localIP().toString() + ":" + String(COMMAND_PORT);

  if (radarAlive()) doc["presence"] = reportedPresence;

  float roomTemp = readTemp(ROOM_ADDRESS);
  if (!std::isnan(roomTemp)) doc["room_temp"] = roomTemp;

  JsonArray acs = doc["acs"].to<JsonArray>();
  for (size_t i = 0; i < AC_COUNT; i++) {
    JsonObject item = acs.add<JsonObject>();
    item["ac_id"] = AC_LIST[i].acId;
    float t = readTemp(AC_LIST[i].address);
    if (!std::isnan(t)) item["temp_near_ac"] = t;
    float amps = currentTakeAverage(AC_LIST[i].acId);  // NAN: no sensor here, or it is broken
    if (!std::isnan(amps)) item["current_amps"] = amps;
  }
  reported = backupAddReport(doc);

  String body;
  serializeJson(doc, body);
  return body;
}

static bool sendReading() {
  size_t reported = 0;
  String body = buildMessage(reported);
  lastAttemptAt = millis();

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[send] no WiFi, will retry");
    return false;
  }

  HTTPClient http;
  http.setTimeout(5000);
  http.begin(SERVER_URL);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Aklima-Key", DEVICE_KEY);  // #114: the server rejects a reading without this room's key
  int code = http.POST(body);
  bool ok = code >= 200 && code < 300;
  String answer = ok ? http.getString() : "";
  http.end();
  if (ok) {
    // The answer carries the settings for working without a server (#16)
    JsonDocument doc;
    if (deserializeJson(doc, answer)) doc.clear();
    backupServerAnswered(doc["backup"].as<JsonVariantConst>(), reported);
  }

  Serial.printf("[send] %s -> %d %s\n", body.c_str(), code, ok ? "ok" : "FAILED");
  if (!ok && serverOk) Serial.printf("[send] cannot reach %s, retrying every %d s\n", SERVER_URL, RETRY_SEC);
  if (ok && !serverOk) Serial.println("[send] server reachable");
  serverOk = ok;
  return ok;
}

// ---------------------------------------------------------------- backup without a server (#16)
// What the sensors show right now, for the backup rules. Called only when the server is down.
static RoomNow readRoomNow() {
  thermometers.requestTemperatures();
  RoomNow room;
  room.presenceKnown = radarAlive();
  room.presence = reportedPresence;
  room.roomTemp = readTemp(ROOM_ADDRESS);
  for (size_t i = 0; i < AC_COUNT && i < BACKUP_MAX_ACS; i++) {
    room.acs[i].amps = currentHasAc(AC_LIST[i].acId) ? currentNow(AC_LIST[i].acId) : NAN;
    room.acs[i].tempNearAc = readTemp(AC_LIST[i].address);
  }
  return room;
}

// ---------------------------------------------------------------- status LED
// Fast blink: no WiFi. Slow blink: WiFi ok but the server does not answer. Off: all good.
static void updateLed() {
  unsigned long period = 0;
  if (WiFi.status() != WL_CONNECTED) period = 250;
  else if (!serverOk) period = 1000;
  digitalWrite(PIN_STATUS_LED, period && (millis() / period) % 2 ? HIGH : LOW);
}

// ---------------------------------------------------------------- commands from the server
static void reply(int code, JsonDocument &doc) {
  String body;
  serializeJson(doc, body);
  commandServer.send(code, "application/json", body);
}

static void replyError(int code, const String &message) {
  JsonDocument doc;
  doc["error"] = message;
  reply(code, doc);
  Serial.printf("[command] rejected: %s\n", message.c_str());
}

// POST /command - the same fields and answers as the simulator (hardware/simulator/model.py, command()).
static void handleCommand() {
  String refused = commandError(COMMAND_KEY, commandServer.header(COMMAND_TIME_HEADER),
                                commandServer.header(COMMAND_SIGNATURE_HEADER), commandServer.arg("plain"));
  if (refused.length()) return replyError(401, refused);

  JsonDocument body;
  if (deserializeJson(body, commandServer.arg("plain"))) return replyError(400, "body must be JSON");
  if (!body["ac_id"].is<const char *>()) return replyError(400, "missing field 'ac_id'");
  if (!body["action"].is<const char *>()) return replyError(400, "missing field 'action'");

  String acId = body["ac_id"].as<const char *>();
  String action = body["action"].as<const char *>();
  String channel = body["channel"] | "ir";
  String mode = body["mode"] | "";
  float setpoint = body["setpoint"].is<float>() ? body["setpoint"].as<float>() : NAN;

  if (channel == "relay") {
    if (action != "on" && action != "off") return replyError(400, "relay action must be on or off");
    RelayResult r = relaySet(acId, action == "on");
    if (!r.ok) return replyError(400, r.error);
    // The current changes at once, so report soon: the server sees right away that it worked.
    verifyAt = millis() + RELAY_VERIFY_DELAY_SEC * 1000UL;
    if (verifyAt == 0) verifyAt = 1;
    JsonDocument doc;
    doc["ac_id"] = acId;
    doc["sent"] = true;
    doc["channel"] = "relay";
    return reply(200, doc);
  }
  if (channel != "ir") return replyError(400, "channel must be ir or relay");
  if (!irHasAc(acId)) return replyError(400, "Unknown AC " + acId);

  IrResult result = irSend(acId, action, setpoint, mode);
  if (!result.ok) return replyError(400, result.error);

  verifyAt = millis() + VERIFY_DELAY_SEC * 1000UL;
  if (verifyAt == 0) verifyAt = 1;

  JsonDocument doc;
  doc["ac_id"] = acId;
  doc["sent"] = true;
  doc["channel"] = "ir";
  reply(200, doc);
}

// GET /state - what this controller knows, for debugging.
static void handleState() {
  String body = "{\"controller_id\":\"" + String(CONTROLLER_ID_PREFIX) + ROOM_ID + "\"";
  body += ",\"room_id\":\"" + String(ROOM_ID) + "\"";
  body += ",\"radar\":" + String(radarAlive() ? "true" : "false");
  body += ",\"presence\":" + String(reportedPresence ? "true" : "false");
  body += ",\"server_ok\":" + String(serverOk ? "true" : "false");
  body += ",\"acs\":" + irStateJson();
  body += ",\"power\":" + relayStateJson() + "}";
  commandServer.send(200, "application/json", body);
}

static void startCommandServer() {
  static const char *headers[] = {COMMAND_TIME_HEADER, COMMAND_SIGNATURE_HEADER};
  commandServer.collectHeaders(headers, 2);
  commandServer.on("/command", HTTP_POST, handleCommand);
  commandServer.on("/state", HTTP_GET, handleState);
  commandServer.onNotFound([]() { replyError(404, "not found - use POST /command or GET /state"); });
  commandServer.begin();
  Serial.printf("[command] listening on port %d (POST /command, GET /state)\n", COMMAND_PORT);
}

// ---------------------------------------------------------------- serial commands
static void handleSerial() {
  if (!Serial.available()) return;
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  if (cmd == "scan") scanThermometers();
  else if (cmd == "learn") irSetLearning(!irIsLearning());
  else if (cmd.startsWith("ir ")) {
    // ir <ac id> on | off | set <temperature>      e.g.  ir 101-A on    ir 101-A set 23
    String rest = cmd.substring(3);
    rest.trim();
    int a = rest.indexOf(' ');
    String acId = a > 0 ? rest.substring(0, a) : rest;
    String args = a > 0 ? rest.substring(a + 1) : "";
    args.trim();
    int b = args.indexOf(' ');
    String action = b > 0 ? args.substring(0, b) : args;
    float setpoint = b > 0 ? args.substring(b + 1).toFloat() : NAN;
    IrResult r = irSend(acId, action, setpoint, "");
    if (!r.ok) Serial.printf("[ir] %s\n", r.error.c_str());
    else verifyAt = millis() + VERIFY_DELAY_SEC * 1000UL;
  }
  else if (cmd.startsWith("relay ")) {
    // relay <ac id> on | off      e.g.  relay 101-A off
    String rest = cmd.substring(6);
    rest.trim();
    int a = rest.indexOf(' ');
    String acId = a > 0 ? rest.substring(0, a) : rest;
    String what = a > 0 ? rest.substring(a + 1) : "";
    what.trim();
    if (what != "on" && what != "off") Serial.println("[relay] use: relay <ac> on|off");
    else {
      RelayResult r = relaySet(acId, what == "on");
      if (!r.ok) Serial.printf("[relay] %s\n", r.error.c_str());
      else verifyAt = millis() + RELAY_VERIFY_DELAY_SEC * 1000UL;
    }
  }
  else if (cmd == "current") {
    for (size_t i = 0; i < AC_COUNT; i++)
      if (currentHasAc(AC_LIST[i].acId)) {
        float a = currentNow(AC_LIST[i].acId);
        if (std::isnan(a)) Serial.printf("[current] %s: sensor not answering - check wiring\n", AC_LIST[i].acId);
        else Serial.printf("[current] %s: %.2f A\n", AC_LIST[i].acId, a);
      }
  }
  else if (cmd == "calibrate") currentCalibrate();
  else if (cmd == "send") sendPending = true;
  else if (cmd == "backup") backupPrint();
  else if (cmd.startsWith("time ")) {
    // time 21:59   or   time 2026-12-17 21:59   - set the clock to test the night shutdown
    if (backupSetClock(cmd.substring(5))) Serial.printf("[time] clock is now %s\n", isoTimestamp().c_str());
    else Serial.println("[time] use: time 21:59   or   time 2026-12-17 21:59");
  }
  else if (cmd == "status") {
    Serial.printf("[status] room %s | WiFi %s | server %s | radar %s | presence %s\n", ROOM_ID,
                  WiFi.status() == WL_CONNECTED ? "ok" : "down", serverOk ? "ok" : "not answering",
                  radarAlive() ? "ok" : "NOT CONNECTED", reportedPresence ? "occupied" : "empty");
  } else if (cmd.length()) {
    Serial.println("commands: scan | send | status | learn | ir <ac> on|off|set <temp> | relay <ac> on|off | current | calibrate"
                   " | backup | time HH:MM");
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

  // The time zone even without WiFi, so a clock set by the server or by `time` is local time.
  setenv("TZ", TIMEZONE_ISRAEL, 1);
  tzset();

  irSetup();
  relaySetup();
  for (size_t i = 0; i < AC_COUNT; i++) AC_IDS[i] = AC_LIST[i].acId;
  backupSetup(AC_IDS, AC_COUNT);
  connectWifi();
  startCommandServer();
}

void loop() {
  commandServer.handleClient();
  irLearnLoop();
  relayLoop();
  backupLoop(readRoomNow);
  updatePresence();
  handleSerial();
  updateLed();

  unsigned long now = millis();
  if (now - lastSendAt >= SEND_INTERVAL_SEC * 1000UL) sendPending = true;
  if (verifyAt && (long)(now - verifyAt) >= 0) {  // a command was sent a few minutes ago
    verifyAt = 0;
    Serial.println("[command] sending a reading so the server can verify the last command");
    sendPending = true;
  }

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
