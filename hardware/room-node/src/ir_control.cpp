// IR control of the ACs (issue #10). See ir_control.h.
//
// An AC remote does not send "button pressed". Every press sends the WHOLE wanted state:
// power + mode + temperature + fan. So we remember what we last sent to each AC and change
// only what the command asks for. The IRremoteESP8266 library knows the "language"
// (protocol) of most AC brands and builds the right signal from that state.

#include "ir_control.h"

#include <cmath>
#include <IRremoteESP8266.h>
#include <IRac.h>
#include <IRrecv.h>
#include <IRutils.h>

#include "config.h"

namespace {

struct AcIrConfig {
  const char *acId;
  uint16_t pin;
  const char *protocol;
  int16_t model;
};

const AcIrConfig CONFIG[] = AC_IR;
const size_t COUNT = sizeof(CONFIG) / sizeof(CONFIG[0]);

struct AcIr {
  IRac *sender = nullptr;
  decode_type_t protocol = decode_type_t::UNKNOWN;
  bool supported = false;
  stdAc::state_t state;   // what we last told this AC
  String lastAction;      // "on" / "off" / "set" / "" (never)
  unsigned long lastAt = 0;
};

AcIr acs[COUNT];

IRrecv *receiver = nullptr;
decode_results results;
bool learning = false;

int indexOf(const String &acId) {
  for (size_t i = 0; i < COUNT; i++)
    if (acId == CONFIG[i].acId) return (int)i;
  return -1;
}

}  // namespace

void irSetup() {
  for (size_t i = 0; i < COUNT; i++) {
    AcIr &ac = acs[i];
    ac.sender = new IRac(CONFIG[i].pin);
    ac.protocol = strToDecodeType(CONFIG[i].protocol);
    ac.supported = IRac::isProtocolSupported(ac.protocol);

    IRac::initState(&ac.state);
    ac.state.protocol = ac.protocol;
    ac.state.model = CONFIG[i].model;
    ac.state.power = false;               // we assume off until we send something
    ac.state.mode = stdAc::opmode_t::kCool;
    ac.state.celsius = true;
    ac.state.degrees = 24;                // spec BR-05: 24 C target
    ac.state.fanspeed = stdAc::fanspeed_t::kAuto;
    ac.state.swingv = stdAc::swingv_t::kAuto;

    Serial.printf("[ir] %s: IR LED on pin %u, protocol %s %s\n", CONFIG[i].acId, CONFIG[i].pin,
                  CONFIG[i].protocol, ac.supported ? "ok" : "- NOT SUPPORTED, use `learn` (README.md)");
  }
}

bool irHasAc(const String &acId) { return indexOf(acId) >= 0; }

IrResult irSend(const String &acId, const String &action, float setpoint, const String &mode) {
  int i = indexOf(acId);
  if (i < 0) return {false, "unknown AC " + acId + " on this controller"};
  AcIr &ac = acs[i];
  if (!ac.supported)
    return {false, String("protocol ") + CONFIG[i].protocol + " is not supported - run `learn` and fix config.h"};

  stdAc::state_t next = ac.state;
  if (action == "on") next.power = true;
  else if (action == "off") next.power = false;
  else if (action != "set") return {false, "action must be on, off or set"};

  if (!std::isnan(setpoint)) {
    if (setpoint < 16 || setpoint > 30) return {false, "setpoint must be between 16 and 30"};
    next.degrees = setpoint;
  }
  if (mode == "cool") next.mode = stdAc::opmode_t::kCool;
  else if (mode == "heat") next.mode = stdAc::opmode_t::kHeat;
  else if (mode.length()) return {false, "mode must be cool or heat"};

  if (!ac.sender->sendAc(next, &ac.state)) return {false, "the IR library could not build the signal"};

  ac.state = next;
  ac.lastAction = action;
  ac.lastAt = millis();
  Serial.printf("[ir] %s <- %s (power %s, %s %.0f C)\n", acId.c_str(), action.c_str(),
                next.power ? "on" : "off", next.mode == stdAc::opmode_t::kHeat ? "heat" : "cool", next.degrees);
  return {true, ""};
}

String irStateJson() {
  String out = "[";
  for (size_t i = 0; i < COUNT; i++) {
    const AcIr &ac = acs[i];
    if (i) out += ",";
    out += "{\"ac_id\":\"" + String(CONFIG[i].acId) + "\"";
    out += ",\"protocol\":\"" + String(CONFIG[i].protocol) + "\"";
    out += ",\"supported\":" + String(ac.supported ? "true" : "false");
    out += ",\"last_action\":\"" + ac.lastAction + "\"";
    out += ",\"power\":" + String(ac.state.power ? "true" : "false");
    out += ",\"mode\":\"" + String(ac.state.mode == stdAc::opmode_t::kHeat ? "heat" : "cool") + "\"";
    out += ",\"setpoint\":" + String(ac.state.degrees, 0);
    out += ",\"seconds_since_command\":";
    out += ac.lastAction.length() ? String((millis() - ac.lastAt) / 1000) : String("null");
    out += "}";
  }
  return out + "]";
}

void irSetLearning(bool on) {
  if (on == learning) return;
  if (!receiver) receiver = new IRrecv(PIN_IR_RECEIVER, 1024, 50, true);
  learning = on;
  if (on) {
    receiver->enableIRIn();
    Serial.printf("\n[learn] point the AC's real remote at the IR receiver (pin %d) and press ON.\n",
                  PIN_IR_RECEIVER);
    Serial.println("[learn] type `learn` again to stop.");
  } else {
    receiver->disableIRIn();
    Serial.println("[learn] stopped");
  }
}

bool irIsLearning() { return learning; }

void irLearnLoop() {
  if (!learning || !receiver->decode(&results)) return;

  String name = typeToString(results.decode_type, results.repeat);
  Serial.printf("\n[learn] got a signal: protocol %s, %u bits\n", name.c_str(), results.bits);
  String description = IRAcUtils::resultAcToString(&results);
  if (description.length()) Serial.printf("[learn] the remote says: %s\n", description.c_str());

  if (IRac::isProtocolSupported(results.decode_type)) {
    Serial.println("[learn] supported. In config.h, inside AC_IR, use:");
    Serial.printf("          {\"<ac id>\", <IR LED pin>, \"%s\", -1},\n", name.c_str());
    Serial.println("        (if the line above shows `Model: <n>`, put that number instead of -1)");
  } else {
    Serial.println("[learn] this is not a known AC protocol. Try again, close to the receiver.");
    Serial.println("        If it stays UNKNOWN, write the AC brand and model in issue #10.");
  }
  receiver->resume();
}
