"""Backup without a server (issue #16): what every room controller does on its own.

The same logic as the ESP32 (hardware/room-node/src/offline_backup.cpp), so the hackathon
demo works without a real board. It copies the server's rules, it does not invent new ones:
  BR-12 night shutdown  (backend/night_shutdown.py)
  BR-10 computer rooms  (backend/computer_room_protection.py)

How it works:
- Every answer to a sensor message carries "backup": the settings the controller needs.
  The controller keeps the last ones (the ESP32 keeps them in flash).
- While the server answers, the controller does NOTHING: the server decides.
- After OFFLINE_AFTER_MIN minutes without an answer, the controller runs BR-12 and BR-10 itself,
  and keeps a list of what it did. The list goes to the server in "offline_actions"
  with the next message that gets through, and the server writes it to the journal.
"""

from datetime import datetime, time, timedelta

OFFLINE_AFTER_MIN = 10      # two missed regular messages (every 5 minutes)
VERIFY_AFTER_MIN = 3        # after the closing "off", check the sensors this much later
MAX_ATTEMPTS = 2            # like the server (backend/commands.py): send once more, then report a failure
RUNNING_MIN_AMPS = 0.2      # the same thresholds as the server (backend/room_state.py)
RUNNING_MIN_TEMP_DROP = 3.0


def running_by_sensors(amps, temp_near_ac, room_temp):
    """True / False from the sensors, or None if there is not enough data (room_state.py)."""
    if amps is not None:
        return amps >= RUNNING_MIN_AMPS
    if temp_near_ac is not None and room_temp is not None:
        return temp_near_ac <= room_temp - RUNNING_MIN_TEMP_DROP
    return None


def in_active_hours(now, active_from, active_until):
    """Same as computer_room_protection.in_active_hours. Equal times = all day."""
    hhmm = now.strftime("%H:%M")
    if active_from == active_until:
        return True
    if active_from < active_until:
        return active_from <= hhmm < active_until
    return hhmm >= active_from or hhmm < active_until


def _at(day, hhmm):
    return datetime.combine(day, time.fromisoformat(hhmm))


def current_night(night, now):
    """(start, end) of the night that `now` is in, or None in the daytime (night_shutdown.current_night)."""
    for day in (now.date() - timedelta(days=1), now.date()):
        closing = night["closing_exceptions"].get(day.isoformat(), night["closing_time"])
        start = _at(day, closing)
        if closing < night["reconnect_time"]:  # after midnight
            start += timedelta(days=1)
        end = _at(day + timedelta(days=1), night["reconnect_time"])
        if start <= now < end:
            return start, end
    return None


class RoomBackup:
    """The backup brain of one room controller.

    `hw` is what the controller can touch, so the same class runs on the simulated room:
      hw.acs()                       -> list of ac ids
      hw.has_relay(ac) / has_current(ac)
      hw.sensors()                   -> {"presence": bool|None, "room_temp": float|None,
                                         "acs": {ac: {"amps": float|None, "temp": float|None}}}
      hw.ir(ac, "on"|"off")          hw.relay(ac, power_on)
    """

    def __init__(self, hw):
        self.hw = hw
        self.settings = None       # the last "backup" from the server
        self.last_ok = None        # time of the last message the server answered
        self.report = []           # what we did alone, not yet delivered to the server
        self.night_done = None     # start of the night whose closing we already did (or the server did)
        self.disconnected = set()  # relays opened by the night shutdown, to reconnect in the morning
        self.turned_on = set()     # ACs that BR-10 turned on
        self.verify_at = {}        # ac -> (when to check the sensors after the closing "off", attempt)
        self.restart_until = {}    # ac -> until when to watch for an Auto Restart after reconnecting
        self.warned_no_clock = False

    # ---------- talking to the server ----------

    def server_answered(self, now, backup, delivered):
        """The server answered a message sent at `now`. `delivered`: the report items it carried."""
        self.last_ok = now
        self.report = [item for item in self.report if item not in delivered]
        if not backup:
            return
        self.settings = backup
        night = backup["night_shutdown"]
        # The server is the truth while it answers: it already logged everything we reported.
        self.night_done = night["done_for_night"]
        self.disconnected = set(night["disconnected"])
        self.turned_on = set(backup["protection"]["turned_on"])
        self.verify_at.clear()
        self.restart_until.clear()

    def offline(self, now):
        if self.last_ok is None:
            return True
        return now - self.last_ok >= timedelta(minutes=OFFLINE_AFTER_MIN)

    def report_items(self):
        """What to put in "offline_actions" of the next message."""
        return list(self.report)

    # ---------- every minute ----------

    def step(self, now, clock_ok=True):
        """Run the backup rules if the server is not answering. Returns the actions done now."""
        if self.settings is None or not self.offline(now):
            return []
        done = []
        if clock_ok:
            done += self._night_shutdown(now)
        elif not self.warned_no_clock:
            self.warned_no_clock = True
            print("[backup] WARNING: the clock is not set, so the night shutdown cannot run")
        if self.settings["computer_room"]:
            done += self._protection(now, clock_ok)
        return done

    def _do(self, ac, rule, why, now, would_do=False):
        if why == "closing_failed":
            pass  # only reported: the server alerts the caretaker
        elif would_do:
            pass  # monitoring only: "I would have..."
        elif why in ("disconnect", "reconnect"):
            self.hw.relay(ac, why == "reconnect")
        else:
            self.hw.ir(ac, "on" if why == "hot" else "off")
        item = {"ac_id": ac, "rule": rule, "why": why, "timestamp": now.isoformat(timespec="seconds")}
        if would_do:
            item["would_do"] = True
        self.report.append(item)
        return item

    def _running(self, ac, sensors):
        s = sensors["acs"].get(ac, {})
        return running_by_sensors(s.get("amps"), s.get("temp"), sensors["room_temp"])

    # ---------- BR-12 ----------

    def _night_shutdown(self, now):
        night = self.settings["night_shutdown"]
        window = current_night(night, now)
        if window is None:
            return self._morning(now, night)
        if not night["active"]:
            return []
        done = []
        start = window[0].isoformat(timespec="seconds")
        if self.night_done != start:
            self.night_done = start
            for ac in self.hw.acs():
                # BR-10 protects a hot computer room, it turns this AC off itself ("would do" does not count)
                if ac in self.turned_on and not self.settings["monitoring_only"]:
                    continue
                done.append(self._do(ac, "BR-12", "closing", now))
                self.verify_at[ac] = (now + timedelta(minutes=VERIFY_AFTER_MIN), 1)
        sensors = None
        keep_connected = self.settings["computer_room"] and night["except_computer_rooms"]
        for ac, (when, attempt) in list(self.verify_at.items()):
            if now < when:
                continue
            del self.verify_at[ac]
            sensors = sensors or self.hw.sensors()
            running = self._running(ac, sensors)
            if running is False:
                # Disconnect only after the current shows it is off (not in a computer room).
                if self.hw.has_relay(ac) and sensors["acs"][ac]["amps"] is not None and not keep_connected:
                    done.append(self._do(ac, "BR-12", "disconnect", now))
                    self.disconnected.add(ac)
            elif running and attempt < MAX_ATTEMPTS:
                self.hw.ir(ac, "off")  # once more, like the server
                self.verify_at[ac] = (now + timedelta(minutes=VERIFY_AFTER_MIN), attempt + 1)
            elif running:
                done.append(self._do(ac, "BR-12", "closing_failed", now))
        return done

    def _morning(self, now, night):
        done = []
        self.verify_at.clear()
        for ac in sorted(self.disconnected):  # even when BR-12 is turned off, like the server
            done.append(self._do(ac, "BR-12", "reconnect", now))
            self.restart_until[ac] = now + timedelta(minutes=night["auto_restart_check_min"])
        self.disconnected.clear()
        if not self.restart_until:
            return done
        sensors = self.hw.sensors()
        for ac, until in list(self.restart_until.items()):
            if now >= until:
                del self.restart_until[ac]
            elif night["active"] and self._running(ac, sensors):
                del self.restart_until[ac]
                done.append(self._do(ac, "BR-12", "auto_restart", now))
        return done

    # ---------- BR-10 ----------

    def _protection(self, now, clock_ok):
        rule = self.settings["protection"]
        if not rule["active"]:
            return []
        sensors = self.hw.sensors()
        if sensors["presence"]:
            return []  # girls in the room: the rule does nothing
        temp = sensors["room_temp"]
        # Without a clock the active hours are unknown: protect all day (the default).
        active = in_active_hours(now, rule["active_from"], rule["active_until"]) if clock_ok else True
        would_do = self.settings["monitoring_only"]
        if self.turned_on:
            if not active:
                why = "hours_over"
            elif temp is not None and temp <= rule["off_at"]:
                why = "cooled"
            else:
                return []
            done = [self._do(ac, "BR-10", why, now, would_do) for ac in sorted(self.turned_on)]
            self.turned_on.clear()
            return done
        if not active or temp is None or temp < rule["on_at"]:
            return []
        if any(self._running(ac, sensors) for ac in self.hw.acs()):
            return []
        # The main AC, and if it is faulty - the other one.
        working = sorted((a for a in self.settings["acs"] if not a["faulty"]), key=lambda a: not a["main"])
        if not working:
            return []
        ac = working[0]["ac_id"]
        self.turned_on.add(ac)
        return [self._do(ac, "BR-10", "hot", now, would_do)]

    def describe(self, now):
        if self.settings is None:
            return "backup: no settings from the server yet"
        state = "OFFLINE - running the rules itself" if self.offline(now) else "server answering - server decides"
        night = self.settings["night_shutdown"]
        closing = night["closing_exceptions"].get(now.date().isoformat(), night["closing_time"])
        lines = [f"backup: {state}",
                 f"  closing {closing}, reconnect {night['reconnect_time']}, BR-12 "
                 f"{'on' if night['active'] else 'off'}, night done: {self.night_done or '-'}",
                 f"  disconnected: {', '.join(sorted(self.disconnected)) or '-'}, "
                 f"BR-10 turned on: {', '.join(sorted(self.turned_on)) or '-'}, "
                 f"to report: {len(self.report)}"]
        return "\n".join(lines)


class SimRoomHardware:
    """What a simulated room controller can see and do, for RoomBackup."""

    def __init__(self, sim, room):
        self.sim = sim
        self.room = room
        self._acs = {ac.id: ac for ac in room.acs}

    def acs(self):
        return list(self._acs)

    def has_relay(self, ac_id):
        return self._acs[ac_id].has_relay

    def has_current(self, ac_id):
        # In the simulator every AC with a relay also has a current sensor.
        return self.has_relay(ac_id) and f"current:{ac_id}" not in self.room.silent

    def sensors(self):
        silent = self.room.silent
        acs = {}
        for ac in self.room.acs:
            acs[ac.id] = {
                "amps": ac.amps() if self.has_current(ac.id) else None,
                "temp": None if f"temp:{ac.id}" in silent else self.sim.ac_air_temp(ac, self.room, noise=False),
            }
        return {"presence": None if "presence" in silent else self.room.presence,
                "room_temp": None if "room_temp" in silent else self.room.temp, "acs": acs}

    def ir(self, ac_id, action):
        ac = self._acs[ac_id]
        obeyed = ac.set_state(on=action == "on")
        self.sim.log(f"backup IR {action}: {ac.id} (no server){'' if obeyed else '  (AC did not react)'}")

    def relay(self, ac_id, power_on):
        ac = self._acs[ac_id]
        ac.relay_closed = power_on
        if not power_on:
            ac.on = False
        self.sim.log(f"backup relay {'on' if power_on else 'off'}: {ac.id} (no server)")
