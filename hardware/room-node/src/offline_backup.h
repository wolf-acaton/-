// Backup without a server (issue #16): the night shutdown (BR-12) and the computer room
// protection (BR-10) also run on the controller, so they work when the server or the
// internet is down.
//
// - Every answer to a sensor message carries "backup": the settings the controller needs
//   (closing time with exceptions, reconnect time, rule values...). They are kept in flash
//   (Preferences), so they survive a reboot.
// - While the server answers, the controller does NOTHING: the server decides.
// - After BACKUP_OFFLINE_AFTER_SEC without an answer, the controller runs the rules itself,
//   with the same logic as the server (backend/night_shutdown.py, computer_room_protection.py)
//   and the simulator (hardware/simulator/offline_backup.py).
// - What it did is kept (also in flash) and sent in "offline_actions" with the next message
//   that gets through. The server writes it to the journal with source "system".
#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>

const size_t BACKUP_MAX_ACS = 8;

// What the sensors show right now. NAN = no value.
struct AcNow {
  float amps;        // NAN: no current sensor on this AC, or it is broken
  float tempNearAc;
};
struct RoomNow {
  bool presenceKnown;
  bool presence;
  float roomTemp;
  AcNow acs[BACKUP_MAX_ACS];  // in the same order as the AC ids given to backupSetup
};

// Call once in setup(), after relaySetup(). acIds: the ACs of this room, as in config.h.
void backupSetup(const char *const *acIds, size_t count);

// Call from loop(). readRoom() reads the sensors; it is called only when a rule needs them.
void backupLoop(RoomNow (*readRoom)());

// Put the actions not yet reported into the message ("offline_actions"). Returns how many.
size_t backupAddReport(JsonDocument &message);

// The server answered a message. backup: the "backup" object of the answer (may be null).
// delivered: what backupAddReport returned for that message.
void backupServerAnswered(JsonVariantConst backup, size_t delivered);

// Serial commands: `backup` prints the saved settings and the state; `time 21:59` (or
// `time 2026-12-17 21:59`) sets the clock for a test. The server does not change it back until reboot.
void backupPrint();
bool backupSetClock(const String &text);
