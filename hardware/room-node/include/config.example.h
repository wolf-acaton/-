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

// ---------- Timing ----------
#define SEND_INTERVAL_SEC      300  // regular report: every 5 minutes (spec, issue #5)
#define PRESENCE_STABLE_SEC      5  // presence must stay changed this long before we report it
#define MIN_SECONDS_BETWEEN_SENDS 15 // never flood the server
#define RETRY_SEC               30  // server down: try again this often
