// Backup without a server (issue #16). See offline_backup.h.

#include "offline_backup.h"

#include <cmath>
#include <cstdlib>
#include <sys/time.h>
#include <time.h>
#include <Preferences.h>

#include "ir_control.h"
#include "relay_control.h"
#include "config.h"

#ifndef BACKUP_OFFLINE_AFTER_SEC
#define BACKUP_OFFLINE_AFTER_SEC 600  // 10 minutes = two missed regular messages
#endif

namespace {

const unsigned long CHECK_EVERY_MS = 30000;     // run the rules twice a minute
const unsigned long VERIFY_AFTER_MS = 180000;   // check the sensors 3 minutes after the closing "off"
const int MAX_ATTEMPTS = 2;                     // like the server: send once more, then report a failure
const float RUNNING_MIN_AMPS = 0.2;             // the same thresholds as the server (room_state.py)
const float RUNNING_MIN_TEMP_DROP = 3.0;
const size_t MAX_REPORT = 40;                   // oldest dropped if the server is away for very long

const char *const *ids = nullptr;
size_t count = 0;

Preferences prefs;
JsonDocument settings;   // the last "backup" from the server
JsonDocument report;     // [{"ac_id", "rule", "why", "timestamp", "would_do"}]
String nightDone;        // start of the night whose closing was already done ("" = none)
bool disconnected[BACKUP_MAX_ACS] = {};  // relays opened by the night shutdown
bool turnedOn[BACKUP_MAX_ACS] = {};      // ACs that BR-10 turned on
unsigned long verifyAt[BACKUP_MAX_ACS] = {};      // millis; 0 = nothing to check
int attempts[BACKUP_MAX_ACS] = {};                // closing "off" commands sent this night
unsigned long restartUntil[BACKUP_MAX_ACS] = {};  // millis; 0 = not watching
bool everAnswered = false;
unsigned long lastAnswerAt = 0;
unsigned long lastCheckAt = 0;
bool warnedNoClock = false;
bool manualClock = false;  // set with `time`: the server does not change it back until reboot

// The sensors are read only when a rule needs them (each read blocks ~750 ms), once per check.
struct LazyRoom {
  explicit LazyRoom(RoomNow (*reader)()) : read(reader), have(false) {}  // C++11: no {} with defaults
  RoomNow (*read)();
  RoomNow value;
  bool have;
  const RoomNow &get() {
    if (!have) {
      value = read();
      have = true;
    }
    return value;
  }
};

// ---------- flash ----------

String listText(const bool *flags) {
  String text;
  for (size_t i = 0; i < count; i++)
    if (flags[i]) text += String(text.length() ? "," : "") + ids[i];
  return text;
}

void listFromText(bool *flags, const String &text) {
  for (size_t i = 0; i < count; i++) flags[i] = (String(",") + text + ",").indexOf(String(",") + ids[i] + ",") >= 0;
}

void listFromJson(bool *flags, JsonArrayConst arr) {
  for (size_t i = 0; i < count; i++) {
    flags[i] = false;
    for (JsonVariantConst v : arr)
      if (strcmp(v | "", ids[i]) == 0) flags[i] = true;
  }
}

// Writes only when the value changed, to spare the flash.
void putIfChanged(const char *key, const String &value) {
  if (prefs.getString(key, "") != value) prefs.putString(key, value);
}

void saveState() {
  putIfChanged("night", nightDone);
  putIfChanged("disc", listText(disconnected));
  putIfChanged("on10", listText(turnedOn));
  String text;
  serializeJson(report, text);
  putIfChanged("report", text);
}

// ---------- clock ----------

bool clockOk(struct tm &now) { return getLocalTime(&now, 0) && now.tm_year + 1900 >= 2024; }

String isoText(const struct tm &t) {
  char buf[24];
  strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%S", &t);
  return buf;
}

String isoNow() {
  struct tm now;
  return clockOk(now) ? isoText(now) : "";
}

// Local time -> time_t (-1 if impossible).
time_t makeLocal(int y, int mo, int d, int h, int mi, int s) {
  struct tm t = {};
  t.tm_year = y - 1900;
  t.tm_mon = mo - 1;
  t.tm_mday = d;
  t.tm_hour = h;
  t.tm_min = mi;
  t.tm_sec = s;
  t.tm_isdst = -1;
  return mktime(&t);
}

bool setClock(time_t when) {
  if (when < 0) return false;
  struct timeval tv = {when, 0};
  settimeofday(&tv, nullptr);
  return true;
}

// Local time at hh:mm on the day `day` (any time of that day) plus `addDays` days.
time_t atTime(const struct tm &day, int addDays, const char *hhmm) {
  struct tm t = day;
  int h = 0, m = 0;
  sscanf(hhmm, "%d:%d", &h, &m);
  t.tm_mday += addDays;
  t.tm_hour = h;
  t.tm_min = m;
  t.tm_sec = 0;
  t.tm_isdst = -1;
  return mktime(&t);
}

String dateText(const struct tm &day, int addDays) {
  struct tm t = day;
  t.tm_mday += addDays;
  t.tm_hour = 12;  // noon: safe from daylight saving changes
  t.tm_isdst = -1;
  mktime(&t);
  char buf[12];
  strftime(buf, sizeof(buf), "%Y-%m-%d", &t);
  return buf;
}

// The night `now` is in: true and its start, or false in the daytime (night_shutdown.current_night).
bool currentNight(const struct tm &now, time_t &start) {
  JsonObjectConst night = settings["night_shutdown"].as<JsonObjectConst>();
  const char *reconnect = night["reconnect_time"] | "06:00";
  time_t t = mktime(const_cast<struct tm *>(&now));
  for (int back = -1; back <= 0; back++) {
    const char *closing = night["closing_exceptions"][dateText(now, back)] | (night["closing_time"] | "22:00");
    time_t s = atTime(now, back, closing);
    if (strcmp(closing, reconnect) < 0) s = atTime(now, back + 1, closing);  // after midnight
    time_t e = atTime(now, back + 1, reconnect);
    if (s <= t && t < e) {
      start = s;
      return true;
    }
  }
  return false;
}

String startText(time_t start) {
  struct tm t;
  localtime_r(&start, &t);
  return isoText(t);
}

bool inActiveHours(const struct tm &now, const char *from, const char *until) {
  char hhmm[6];
  strftime(hhmm, sizeof(hhmm), "%H:%M", &now);
  if (strcmp(from, until) == 0) return true;
  if (strcmp(from, until) < 0) return strcmp(from, hhmm) <= 0 && strcmp(hhmm, until) < 0;
  return strcmp(hhmm, from) >= 0 || strcmp(hhmm, until) < 0;  // over midnight
}

// ---------- doing and reporting ----------

int running(const RoomNow &room, size_t i) {  // 1 running, 0 off, -1 unknown (room_state.py)
  if (!std::isnan(room.acs[i].amps)) return room.acs[i].amps >= RUNNING_MIN_AMPS;
  if (!std::isnan(room.acs[i].tempNearAc) && !std::isnan(room.roomTemp))
    return room.acs[i].tempNearAc <= room.roomTemp - RUNNING_MIN_TEMP_DROP;
  return -1;
}

void act(size_t i, const char *rule, const char *why, bool wouldDo = false) {
  String what = why;
  if (what == "closing_failed") {
    // only reported: the server alerts the caretaker
  } else if (!wouldDo) {
    if (what == "disconnect" || what == "reconnect") relaySet(ids[i], what == "reconnect");
    else irSend(ids[i], what == "hot" ? "on" : "off", NAN, "");
  }
  Serial.printf("[backup] %s %s: %s%s (no server)\n", rule, why, ids[i], wouldDo ? " - monitoring only, not done" : "");
  JsonArray items = report.as<JsonArray>();
  if (items.size() >= MAX_REPORT) items.remove(0);
  JsonObject item = items.add<JsonObject>();
  item["ac_id"] = ids[i];
  item["rule"] = rule;
  item["why"] = why;
  String stamp = isoNow();  // without a clock the server uses the time of the message
  if (stamp.length()) item["timestamp"] = stamp;
  if (wouldDo) item["would_do"] = true;
}

int indexOf(const char *acId) {
  for (size_t i = 0; i < count; i++)
    if (strcmp(ids[i], acId) == 0) return (int)i;
  return -1;
}

bool offline() {
  unsigned long since = everAnswered ? millis() - lastAnswerAt : millis();
  return since >= BACKUP_OFFLINE_AFTER_SEC * 1000UL;
}

// ---------- BR-12 ----------

void morning(LazyRoom &room, bool active, int checkMin) {
  for (size_t i = 0; i < count; i++) {
    verifyAt[i] = 0;
    if (disconnected[i]) {  // even when BR-12 is turned off, like the server
      disconnected[i] = false;
      act(i, "BR-12", "reconnect");
      restartUntil[i] = millis() + checkMin * 60000UL;
      if (restartUntil[i] == 0) restartUntil[i] = 1;
    }
  }
  for (size_t i = 0; i < count; i++) {
    if (!restartUntil[i]) continue;
    if ((long)(millis() - restartUntil[i]) >= 0) restartUntil[i] = 0;
    else if (active && running(room.get(), i) == 1) {  // Auto Restart when the power came back
      restartUntil[i] = 0;
      act(i, "BR-12", "auto_restart");
    }
  }
}

void nightShutdown(const struct tm &now, LazyRoom &room) {
  JsonObjectConst night = settings["night_shutdown"].as<JsonObjectConst>();
  bool active = night["active"] | true;
  time_t start;
  if (!currentNight(now, start)) return morning(room, active, night["auto_restart_check_min"] | 15);
  if (!active) return;
  String startStr = startText(start);
  if (nightDone != startStr) {
    nightDone = startStr;
    bool wouldDoOnly = settings["monitoring_only"] | false;
    for (size_t i = 0; i < count; i++) {
      // BR-10 protects a hot computer room, it turns this AC off itself ("would do" does not count)
      if (turnedOn[i] && !wouldDoOnly) continue;
      act(i, "BR-12", "closing");
      attempts[i] = 1;
      verifyAt[i] = millis() + VERIFY_AFTER_MS;
      if (verifyAt[i] == 0) verifyAt[i] = 1;
    }
  }
  bool keepConnected = (settings["computer_room"] | false) && (night["except_computer_rooms"] | true);
  for (size_t i = 0; i < count; i++) {
    if (!verifyAt[i] || (long)(millis() - verifyAt[i]) < 0) continue;
    verifyAt[i] = 0;
    int state = running(room.get(), i);
    if (state == 0) {
      // Off. Disconnect only after the current shows it (not in a computer room).
      if (relayHasAc(ids[i]) && !std::isnan(room.get().acs[i].amps) && !keepConnected) {
        act(i, "BR-12", "disconnect");
        disconnected[i] = true;
      }
    } else if (state == 1 && attempts[i] < MAX_ATTEMPTS) {
      irSend(ids[i], "off", NAN, "");  // once more, like the server
      attempts[i]++;
      verifyAt[i] = millis() + VERIFY_AFTER_MS;
      if (verifyAt[i] == 0) verifyAt[i] = 1;
    } else if (state == 1) {
      act(i, "BR-12", "closing_failed");
    }
  }
}

// ---------- BR-10 ----------

void protection(const struct tm &now, bool clockSet, LazyRoom &lazy) {
  JsonObjectConst rule = settings["protection"].as<JsonObjectConst>();
  if (!(rule["active"] | false)) return;
  const RoomNow &room = lazy.get();
  if (room.presenceKnown && room.presence) return;  // girls in the room: the rule does nothing
  // Without a clock the active hours are unknown: protect all day (the default).
  bool active = !clockSet || inActiveHours(now, rule["active_from"] | "00:00", rule["active_until"] | "00:00");
  bool wouldDo = settings["monitoring_only"] | false;
  float temp = room.roomTemp;

  bool any = false;
  for (size_t i = 0; i < count; i++) any = any || turnedOn[i];
  if (any) {
    const char *why = nullptr;
    if (!active) why = "hours_over";
    else if (!std::isnan(temp) && temp <= (rule["off_at"] | 28.0f)) why = "cooled";
    if (!why) return;
    for (size_t i = 0; i < count; i++)
      if (turnedOn[i]) {
        turnedOn[i] = false;
        act(i, "BR-10", why, wouldDo);
      }
    return;
  }
  if (!active || std::isnan(temp) || temp < (rule["on_at"] | 30.0f)) return;
  for (size_t i = 0; i < count; i++)
    if (running(room, i) == 1) return;
  // The main AC, and if it is faulty - the other one.
  int pick = -1;
  for (JsonVariantConst ac : settings["acs"].as<JsonArrayConst>()) {
    int i = indexOf(ac["ac_id"] | "");
    if (i < 0 || (ac["faulty"] | false)) continue;
    if (pick < 0 || (ac["main"] | false)) pick = i;
    if (ac["main"] | false) break;
  }
  if (pick < 0) return;
  turnedOn[pick] = true;
  act(pick, "BR-10", "hot", wouldDo);
}

}  // namespace

// ---------------------------------------------------------------- public

void backupSetup(const char *const *acIds, size_t n) {
  ids = acIds;
  count = n < BACKUP_MAX_ACS ? n : BACKUP_MAX_ACS;
  prefs.begin("backup", false);
  if (deserializeJson(settings, prefs.getString("settings", ""))) settings.clear();
  if (deserializeJson(report, prefs.getString("report", "")) || !report.is<JsonArray>()) report.to<JsonArray>();
  nightDone = prefs.getString("night", "");
  listFromText(disconnected, prefs.getString("disc", ""));
  listFromText(turnedOn, prefs.getString("on10", ""));
  if (settings.isNull())
    Serial.println("[backup] no settings from the server yet - the backup starts after the first answer");
  else
    Serial.printf("[backup] settings loaded from flash, %u action(s) waiting to be reported\n",
                  (unsigned)report.size());
}

void backupServerAnswered(JsonVariantConst backup, size_t delivered) {
  everAnswered = true;
  lastAnswerAt = millis();
  JsonArray items = report.as<JsonArray>();
  for (size_t k = 0; k < delivered && items.size(); k++) items.remove(0);
  if (backup.is<JsonObjectConst>()) {
    // The server's clock: so the controller knows the time even without internet.
    // Not after `time`: a test clock stays until reboot.
    // Commands signed more than a minute away from this clock are refused (#115), so a small gap matters.
    time_t server = (time_t)(backup["server_epoch"] | 0L);
    struct tm now;
    if (!manualClock && server > 0) {
      if (!clockOk(now) || labs((long)(server - time(nullptr))) > 15) {
        setClock(server);
        Serial.println("[backup] clock set from the server");
      }
    }
    settings.set(backup);
    settings.remove("server_epoch");
    String text;
    serializeJson(settings, text);
    putIfChanged("settings", text);
    // The server is the truth while it answers: it already logged everything we reported.
    JsonObjectConst night = settings["night_shutdown"].as<JsonObjectConst>();
    nightDone = night["done_for_night"] | "";
    listFromJson(disconnected, night["disconnected"].as<JsonArrayConst>());
    listFromJson(turnedOn, settings["protection"]["turned_on"].as<JsonArrayConst>());
    for (size_t i = 0; i < count; i++) verifyAt[i] = restartUntil[i] = attempts[i] = 0;
  }
  saveState();
}

size_t backupAddReport(JsonDocument &message) {
  JsonArray items = report.as<JsonArray>();
  if (items.size() == 0) return 0;
  message["offline_actions"].set(items);
  return items.size();
}

void backupLoop(RoomNow (*readRoom)()) {
  if (millis() - lastCheckAt < CHECK_EVERY_MS) return;
  lastCheckAt = millis();
  if (settings.isNull() || !offline()) return;

  struct tm now;
  bool clockSet = clockOk(now);
  bool computerRoom = settings["computer_room"] | false;
  if (!clockSet && !warnedNoClock) {
    warnedNoClock = true;
    Serial.println("[backup] WARNING: the clock is not set (no internet since boot), so the night shutdown "
                   "cannot run. Type `time 21:59` to test, or wait for the server/internet.");
  }
  if (!computerRoom && !clockSet) return;
  LazyRoom room(readRoom);
  size_t before = report.size();
  if (clockSet) nightShutdown(now, room);
  if (computerRoom) protection(now, clockSet, room);
  if (report.size() != before) saveState();
}

void backupPrint() {
  struct tm now;
  bool clockSet = clockOk(now);
  Serial.printf("[backup] clock: %s | server: %s\n", clockSet ? isoNow().c_str() : "NOT SET",
                offline() ? "not answering - the controller runs the rules itself" : "answering - the server decides");
  if (settings.isNull()) {
    Serial.println("[backup] no settings from the server yet");
    return;
  }
  JsonObjectConst night = settings["night_shutdown"].as<JsonObjectConst>();
  const char *closing = night["closing_time"] | "?";
  if (clockSet) closing = night["closing_exceptions"][dateText(now, 0)] | closing;
  Serial.printf("[backup] BR-12 %s: closing %s today, reconnect %s, night done: %s\n",
                (night["active"] | true) ? "on" : "off", closing, night["reconnect_time"] | "?",
                nightDone.length() ? nightDone.c_str() : "-");
  JsonObjectConst rule = settings["protection"].as<JsonObjectConst>();
  Serial.printf("[backup] computer room: %s | BR-10 %s: on at %g, off at %g, hours %s-%s\n",
                (settings["computer_room"] | false) ? "yes" : "no", (rule["active"] | false) ? "on" : "off",
                rule["on_at"] | 30.0, rule["off_at"] | 28.0, rule["active_from"] | "?", rule["active_until"] | "?");
  Serial.printf("[backup] disconnected: %s | BR-10 turned on: %s | waiting to report: %u\n",
                listText(disconnected).c_str(), listText(turnedOn).c_str(), (unsigned)report.size());
  String text;
  serializeJson(settings, text);
  Serial.printf("[backup] saved settings: %s\n", text.c_str());
}

bool backupSetClock(const String &text) {
  int y, mo, d, h, mi;
  struct tm now;
  time_t when;
  if (sscanf(text.c_str(), "%d-%d-%d %d:%d", &y, &mo, &d, &h, &mi) == 5) {
    when = makeLocal(y, mo, d, h, mi, 0);
  } else if (sscanf(text.c_str(), "%d:%d", &h, &mi) == 2) {
    if (!clockOk(now)) {
      Serial.println("[time] the date is unknown, use: time 2026-12-17 21:59");
      return false;
    }
    when = makeLocal(now.tm_year + 1900, now.tm_mon + 1, now.tm_mday, h, mi, 0);
  } else {
    return false;
  }
  if (!setClock(when)) return false;
  manualClock = true;
  return true;
}
