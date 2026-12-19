// Relay + current measurement (issue #11). See relay_control.h.
//
// Relay:   one digital pin per AC drives a relay module, which switches the contactor coil.
//          The state is saved in flash (Preferences), so after a reboot or a power cut the
//          controller puts every AC back the way the server last asked.
//
// Current: one analog pin per AC reads a current sensor whose output is a voltage around a
//          "zero" point (ACS712: half its supply; SCT-013 with a bias circuit: about 1.65 V).
//          We take ~200 samples over 100 ms and compute the RMS distance from the zero point.
//          RMS works the same for a DC test load (fan, LED strip) and for a real AC (50 Hz).
//          The reading sent to the server is the average of those measurements over the
//          last reporting period - the same meaning as "current_amps" in the simulator.

#include "relay_control.h"

#include <cmath>
#include <Preferences.h>

#include "config.h"

namespace {

struct AcPowerConfig {
  const char *acId;
  int relayPin;    // -1 = this AC has no relay
  int currentPin;  // -1 = this AC has no current sensor (must be an ADC1 pin: 32-36, 39)
};

const AcPowerConfig CONFIG[] = AC_POWER;
const size_t COUNT = sizeof(CONFIG) / sizeof(CONFIG[0]);

const int SAMPLES = 200;                  // per measurement
const unsigned long SAMPLE_GAP_US = 500;  // 200 x 0.5 ms = 100 ms = five 50 Hz cycles
const unsigned long MEASURE_EVERY_MS = 2000;

struct AcPower {
  bool powerOn = true;      // what we told the contactor
  float zeroMv = NAN;       // sensor output (at the sensor, before the divider) when no current flows
  double sum = 0;           // for the average since the last report
  unsigned count = 0;
  float lastAmps = NAN;
  bool sensorBroken = false;
};

AcPower acs[COUNT];
Preferences prefs;
unsigned long lastMeasureAt = 0;

int indexOf(const String &acId) {
  for (size_t i = 0; i < COUNT; i++)
    if (acId == CONFIG[i].acId) return (int)i;
  return -1;
}

// Key in flash for one AC: "r101-A" (relay), "z101-A" (zero). Max 15 chars, fine for our ids.
String key(char kind, size_t i) { return String(kind) + CONFIG[i].acId; }

void writeRelay(size_t i) {
  if (CONFIG[i].relayPin < 0) return;
  // Energize the relay when...
  //   RELAY_CUTS_WHEN_ENERGIZED = true : ...we want to CUT the power (wired through the NC contact;
  //                                       if the controller dies, the AC keeps working - safer).
  //   RELAY_CUTS_WHEN_ENERGIZED = false: ...we want power ON (wired through the NO contact).
  bool energize = RELAY_CUTS_WHEN_ENERGIZED ? !acs[i].powerOn : acs[i].powerOn;
  bool level = RELAY_ACTIVE_LOW ? !energize : energize;
  digitalWrite(CONFIG[i].relayPin, level ? HIGH : LOW);
}

// Sensor output in mV (undoing the voltage divider between the sensor and the ESP32).
float sensorMv(int pin) {
  return analogReadMilliVolts(pin) * CURRENT_DIVIDER_RATIO;
}

// One RMS measurement around the zero point, in amps. NAN if the sensor looks broken.
float measure(size_t i) {
  int pin = CONFIG[i].currentPin;
  if (pin < 0) return NAN;
  float zero = std::isnan(acs[i].zeroMv) ? CURRENT_ZERO_MV : acs[i].zeroMv;
  double sq = 0;
  int railed = 0;
  for (int s = 0; s < SAMPLES; s++) {
    uint32_t raw = analogReadMilliVolts(pin);
    if (raw < 20 || raw > 3250) railed++;  // stuck at 0 V or 3.3 V: unplugged or shorted
    float mv = raw * CURRENT_DIVIDER_RATIO - zero;
    sq += (double)mv * mv;
    delayMicroseconds(SAMPLE_GAP_US);
  }
  if (railed > SAMPLES * 9 / 10) return NAN;
  float amps = sqrt(sq / SAMPLES) / 1000.0f * CURRENT_AMPS_PER_VOLT;
  if (amps < CURRENT_NOISE_AMPS) amps = 0;  // noise when nothing is running
  if (amps > CURRENT_MAX_AMPS) return NAN;  // impossible for this sensor: wiring problem
  return amps;
}

}  // namespace

void relaySetup() {
  prefs.begin("aklima", false);
  for (size_t i = 0; i < COUNT; i++) {
    acs[i].powerOn = prefs.getBool(key('r', i).c_str(), true);  // first boot ever: power on
    acs[i].zeroMv = prefs.getFloat(key('z', i).c_str(), NAN);
    if (CONFIG[i].relayPin >= 0) {
      pinMode(CONFIG[i].relayPin, OUTPUT);
      writeRelay(i);
    }
    if (CONFIG[i].currentPin >= 0) {
      pinMode(CONFIG[i].currentPin, INPUT);
      analogSetPinAttenuation(CONFIG[i].currentPin, ADC_11db);  // 0 - ~3.1 V
    }
    Serial.printf("[relay] %s: relay %s, current sensor %s%s\n", CONFIG[i].acId,
                  CONFIG[i].relayPin >= 0 ? (acs[i].powerOn ? "ON (power connected)" : "OFF (disconnected)")
                                          : "none",
                  CONFIG[i].currentPin >= 0 ? "yes" : "none",
                  CONFIG[i].currentPin >= 0 && std::isnan(acs[i].zeroMv)
                      ? " - not calibrated yet, type `calibrate` with the load off"
                      : "");
  }
}

void relayLoop() {
  if (millis() - lastMeasureAt < MEASURE_EVERY_MS) return;
  lastMeasureAt = millis();
  for (size_t i = 0; i < COUNT; i++) {
    if (CONFIG[i].currentPin < 0) continue;
    float a = measure(i);
    acs[i].sensorBroken = std::isnan(a);
    acs[i].lastAmps = a;
    if (!std::isnan(a)) {
      acs[i].sum += a;
      acs[i].count++;
    }
  }
}

bool relayHasAc(const String &acId) {
  int i = indexOf(acId);
  return i >= 0 && CONFIG[i].relayPin >= 0;
}

RelayResult relaySet(const String &acId, bool powerOn) {
  int i = indexOf(acId);
  if (i < 0) return {false, "Unknown AC " + acId};
  if (CONFIG[i].relayPin < 0) return {false, acId + " has no relay on this controller"};
  acs[i].powerOn = powerOn;
  writeRelay(i);
  prefs.putBool(key('r', i).c_str(), powerOn);
  Serial.printf("[relay] %s -> %s\n", acId.c_str(), powerOn ? "ON (power connected)" : "OFF (disconnected)");
  return {true, ""};
}

bool currentHasAc(const String &acId) {
  int i = indexOf(acId);
  return i >= 0 && CONFIG[i].currentPin >= 0;
}

float currentTakeAverage(const String &acId) {
  int i = indexOf(acId);
  if (i < 0 || CONFIG[i].currentPin < 0) return NAN;
  AcPower &ac = acs[i];
  if (ac.sensorBroken) {  // the last measurement failed: don't report an old average as if all is well
    ac.sum = 0;
    ac.count = 0;
    return NAN;
  }
  float avg;
  if (ac.count > 0) avg = ac.sum / ac.count;
  else avg = measure(i);  // nothing collected yet (right after boot): measure now
  ac.sum = 0;
  ac.count = 0;
  if (std::isnan(avg)) return NAN;
  return roundf(avg * 100.0f) / 100.0f;
}

float currentNow(const String &acId) {
  int i = indexOf(acId);
  if (i < 0) return NAN;
  return measure(i);
}

void currentCalibrate() {
  Serial.println("[current] measuring zero - make sure every load is OFF...");
  for (size_t i = 0; i < COUNT; i++) {
    int pin = CONFIG[i].currentPin;
    if (pin < 0) continue;
    double sum = 0;
    for (int s = 0; s < 1000; s++) {
      sum += sensorMv(pin);
      delayMicroseconds(200);
    }
    acs[i].zeroMv = sum / 1000;
    prefs.putFloat(key('z', i).c_str(), acs[i].zeroMv);
    Serial.printf("  %s: zero = %.0f mV (saved)\n", CONFIG[i].acId, acs[i].zeroMv);
  }
}

String relayStateJson() {
  String out = "[";
  for (size_t i = 0; i < COUNT; i++) {
    if (i) out += ",";
    out += "{\"ac_id\":\"" + String(CONFIG[i].acId) + "\"";
    out += ",\"has_relay\":" + String(CONFIG[i].relayPin >= 0 ? "true" : "false");
    if (CONFIG[i].relayPin >= 0) out += ",\"power_on\":" + String(acs[i].powerOn ? "true" : "false");
    out += ",\"has_current_sensor\":" + String(CONFIG[i].currentPin >= 0 ? "true" : "false");
    if (CONFIG[i].currentPin >= 0 && !std::isnan(acs[i].lastAmps))
      out += ",\"current_amps_now\":" + String(acs[i].lastAmps, 2);
    out += "}";
  }
  return out + "]";
}
