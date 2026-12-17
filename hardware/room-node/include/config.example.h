// Copy this file to config.h (same folder) and fill in your values.
// config.h is in .gitignore, so the WiFi password never reaches GitHub.
#pragma once

// ---------- WiFi (2.4 GHz only, the ESP32 cannot see 5 GHz networks) ----------
#define WIFI_SSID     "your-wifi-name"
#define WIFI_PASSWORD "your-wifi-password"

// ---------- Server ----------
// The computer that runs the backend. "localhost" does NOT work here:
// use that computer's IP address on the same network (run `ipconfig` on it).
#define SERVER_URL "http://192.168.1.20:8000/api/sensors/readings"

// ---------- This room ----------
// Same ids as the simulator and the database: room "101", ACs "101-A" (main) and "101-B".
#define ROOM_ID "101"

// ---------- Temperature sensors (DS18B20) ----------
// Every DS18B20 has its own 8-byte address. Leave these as they are, upload,
// and open the Serial Monitor: the controller prints the address of every sensor
// it finds, ready to copy here. Warm one sensor in your hand to see which is which.
#define ROOM_SENSOR_ADDRESS {0x28, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00}

// One line per AC in the room: {"<ac id>", {<address of the sensor in front of that AC>}}
#define AC_SENSORS {                                              \
    {"101-A", {0x28, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00}},  \
    {"101-B", {0x28, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00}},  \
}

// ---------- Pins (match the wiring table in README.md) ----------
#define PIN_ONEWIRE     4    // DS18B20 data line (with a 4.7k resistor to 3.3V)
#define PIN_RADAR_RX   16    // ESP32 RX2  <- LD2410 TX
#define PIN_RADAR_TX   17    // ESP32 TX2  -> LD2410 RX
#define PIN_STATUS_LED  2    // on-board LED

// ---------- IR control of the ACs (issue #10) ----------
// Each AC gets its OWN IR LED on its own pin, placed right in front of that AC's receiver.
// (IR is like a flashlight: one LED for both ACs would switch both of them together.)
// <protocol> is the "language" of the AC's remote. Find it with the `learn` command
// (see README.md): point the real remote at the IR receiver and press any button.
// <model> is -1 unless `learn` prints a model number.
// One line per AC: {"<ac id>", <IR LED pin>, "<protocol>", <model>}
#define AC_IR {                              \
    {"101-A", 25, "ELECTRA_AC", -1},         \
    {"101-B", 26, "ELECTRA_AC", -1},         \
}
#define PIN_IR_RECEIVER 14   // IR receiver (VS1838B / TSOP38238), only for `learn`

// The server sends commands to this controller here: POST http://<controller IP>:8100/command
// (the same address and format as the simulator, hardware/simulator).
#define COMMAND_PORT 8100
// Optional: if not empty, a command must carry the header  X-Aklima-Token: <this value>
#define COMMAND_TOKEN ""
// After a command, send a reading this many seconds later, so the server can see
// in the sensor next to the AC whether the AC really obeyed (spec 6.6).
#define VERIFY_DELAY_SEC 180

// ---------- Timing ----------
#define SEND_INTERVAL_SEC      300  // regular report: every 5 minutes (spec, issue #5)
#define PRESENCE_STABLE_SEC      5  // presence must stay changed this long before we report it
#define MIN_SECONDS_BETWEEN_SENDS 15 // never flood the server
#define RETRY_SEC               30  // server down: try again this often
