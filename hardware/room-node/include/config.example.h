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

// The key of this room (#114). Every reading carries it in the header X-Aklima-Key, and the server
// rejects (401) a reading with no key or with the key of another room.
// Get it from the computer that runs the server, in the folder backend:  python -m device_keys
// (the server and this command must use the same AKLIMA_DEVICE_SECRET). Copy the line of THIS room only.
#define DEVICE_KEY ""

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
// The command key of this room (issue #115): the controller obeys only commands signed with it.
// Every room has its own key (python -m device_keys, like DEVICE_KEY). Empty = every command is refused.
// It is NOT the key of the sensor readings: this one is never sent over the network.
#define COMMAND_KEY ""
// After a command, send a reading this many seconds later, so the server can see
// in the sensor next to the AC whether the AC really obeyed (spec 6.6).
#define VERIFY_DELAY_SEC 180

// ---------- Relay + current measurement (issue #11) ----------
// SAFETY: never connect anything to the real electrical panel or to 230 V yourselves.
// On the test bench use LOW VOLTAGE only (5-12 V fan or LED strip instead of an AC).
// Connecting a real contactor is a job for a licensed electrician.
//
// One line per AC: {"<ac id>", <relay pin>, <current sensor pin>}
//   relay pin:   any output pin, or -1 if this AC has no relay
//   current pin: must be an ADC1 pin (32, 33, 34, 35, 36 or 39 - ADC2 does not work with WiFi),
//                or -1 if this AC has no current sensor
#define AC_POWER {                  \
    {"101-A", 27, 34},              \
    {"101-B", 13, 35},              \
}

// Relay module. Most cheap modules turn ON when the pin is LOW -> true.
#define RELAY_ACTIVE_LOW true
// true:  the contactor is wired through the relay's NC contact. The relay is energized only to
//        CUT the power, so if the controller dies the AC keeps working (recommended).
// false: wired through the NO contact. The relay is energized to GIVE power.
#define RELAY_CUTS_WHEN_ENERGIZED true
// After a relay command, send a reading this many seconds later, so the server sees the
// current change right away (current changes within a second, unlike the air temperature).
#define RELAY_VERIFY_DELAY_SEC 10

// Current sensor. Change these 3 numbers to match the sensor you bought:
//   ACS712-5A:  185 mV per amp  -> CURRENT_AMPS_PER_VOLT 5.405, CURRENT_ZERO_MV 2500
//   ACS712-20A: 100 mV per amp  -> CURRENT_AMPS_PER_VOLT 10.0,  CURRENT_ZERO_MV 2500
//   ACS712-30A:  66 mV per amp  -> CURRENT_AMPS_PER_VOLT 15.15, CURRENT_ZERO_MV 2500
//   SCT-013-030 (30 A / 1 V) with a 1.65 V bias circuit -> 30.0, 1650, divider 1.0
#define CURRENT_AMPS_PER_VOLT 10.0
// Output of the sensor (in mV) when no current flows. `calibrate` measures the exact value.
#define CURRENT_ZERO_MV 2500
// The ESP32 pin takes at most 3.3 V. An ACS712 runs on 5 V, so put a voltage divider between
// its OUT and the ESP32 pin (10k from OUT to the pin, 20k from the pin to GND): the pin sees
// 2/3 of the voltage, so the ratio is 1.5. No divider (SCT-013 with bias): 1.0.
#define CURRENT_DIVIDER_RATIO 1.5
#define CURRENT_NOISE_AMPS 0.05   // below this = 0 (nothing running)
#define CURRENT_MAX_AMPS   35.0   // above this = the sensor is not wired right (left out of the message)

// ---------- Timing ----------
#define SEND_INTERVAL_SEC      300  // regular report: every 5 minutes (spec, issue #5)
#define PRESENCE_STABLE_SEC      5  // presence must stay changed this long before we report it
#define MIN_SECONDS_BETWEEN_SENDS 15 // never flood the server
#define RETRY_SEC               30  // server down: try again this often
// Backup without a server (issue #16): after this long without an answer, the controller runs
// the night shutdown and the computer room protection itself.
#define BACKUP_OFFLINE_AFTER_SEC 600
