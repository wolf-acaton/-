// Relay + current measurement (issue #11).
//
// Some ACs are wired through a contactor (the big switch in the electrical panel).
// A small relay on the controller switches the contactor's coil, so the server can cut
// and restore an AC's power - this works even when the AC ignores IR (night shutdown, BR-12).
// A current sensor on the same AC tells whether it really draws power:
//   ~0 A = no power / off,  ~0.4 A = fan only,  8-14 A = compressor running (spec 6.6, BR-14).
//
// All the hardware details (pins, which relay module, which current sensor) are in config.h.
// What the server sees does not depend on them: the command format and the "current_amps"
// field in the reading are the same for every kind of relay and sensor, and for the simulator.
#pragma once
#include <Arduino.h>

struct RelayResult {
  bool ok;
  String error;  // set when ok == false
};

// Call once in setup(). Restores the last relay state of every AC (kept across reboots).
void relaySetup();

// Call from loop(). Takes current samples in the background.
void relayLoop();

// Has this AC a relay on this controller?
bool relayHasAc(const String &acId);

// powerOn = true: power reaches the AC (contactor closed). false: AC disconnected.
RelayResult relaySet(const String &acId, bool powerOn);

// Has this AC a current sensor on this controller?
bool currentHasAc(const String &acId);

// Average current (amps) since the last call to currentTakeAverage, then starts a new average.
// Returns NAN if this AC has no sensor or the sensor gives impossible values (it is then left
// out of the message, and the server knows the sensor is not working).
float currentTakeAverage(const String &acId);

// Current right now (one quick measurement), for the serial `current` command.
float currentNow(const String &acId);

// Measure the "zero" of every current sensor. Run it while all the loads are OFF.
void currentCalibrate();

// Relay and current state of every AC, as a JSON array (for GET /state).
String relayStateJson();
