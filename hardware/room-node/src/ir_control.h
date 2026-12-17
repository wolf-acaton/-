// IR control of the ACs (issue #10): "press the remote" for an AC, and learn remotes.
#pragma once
#include <Arduino.h>

struct IrResult {
  bool ok;
  String error;  // set when ok == false
};

// Call once in setup(). Prints which ACs are ready and which protocol is unknown.
void irSetup();

// action: "on", "off" or "set". setpoint: NAN to keep the current one. mode: "", "cool" or "heat".
// IR is one-way: ok means "sent", not "the AC obeyed". The sensor next to the AC tells that.
IrResult irSend(const String &acId, const String &action, float setpoint, const String &mode);

bool irHasAc(const String &acId);

// What we last told each AC, as JSON (for GET /state).
String irStateJson();

// Learning mode: decode any remote pointed at the IR receiver and print its protocol.
void irSetLearning(bool on);
bool irIsLearning();
void irLearnLoop();  // call from loop()
