"""The simulated rooms: temperature, presence, ACs, the remote, and faults.

Everything here runs on a simulated clock, one step = one minute.
"""

import math
import random
from datetime import datetime, timedelta

from room_backup import RoomBackup, SimRoomHardware
from rooms import build_rooms, build_schedule, min_to_hhmm

VOLTS = 230
STANDBY_AMPS = 0.05
FAN_AMPS = 0.4
COOLING_PER_MINUTE = 0.25   # °C per minute that one working 2.5 kW AC removes
READING_EVERY_MIN = 5

FAULT_TYPES = ("not_cooling", "not_responding", "sensor")
SENSOR_NAMES = ("presence", "room_temp", "temp", "current", "all")


class SimError(Exception):
    """A bad command (unknown AC, unknown fault...). The message is shown to the user."""


class AC:
    def __init__(self, info, room_id):
        self.id = info["id"]
        self.room_id = room_id
        self.role = info["role"]
        self.power_kw = info["power_kw"]
        self.has_relay = info["has_relay"]
        self.on = False
        self.mode = "cool"
        self.setpoint = 24.0
        self.relay_closed = True     # closed = power reaches the AC
        self.compressor = False
        self.not_cooling = False     # runs and draws current, but the air is not cold
        self.not_responding = False  # ignores IR commands and the remote
        self.amps_sum = 0.0
        self.amps_count = 0
        self.minutes_on = 0

    @property
    def running(self):
        return self.on and self.relay_closed

    def amps(self):
        if not self.relay_closed:
            return 0.0
        if not self.on:
            return STANDBY_AMPS
        if self.compressor:
            return self.power_kw * 1000 / VOLTS * 0.9
        return FAN_AMPS

    def set_state(self, on=None, setpoint=None, mode=None):
        """Apply an IR/remote command. Returns False if the AC did not react."""
        if self.not_responding or not self.relay_closed:
            return False
        if on is not None:
            self.on = on
        if setpoint is not None:
            self.setpoint = float(setpoint)
        if mode is not None:
            self.mode = mode
        return True

    def describe(self):
        state = "ON" if self.on else "off"
        if not self.relay_closed:
            state = "no power (relay open)"
        text = f"{self.id} {state}"
        if self.on:
            text += f" {self.mode} {self.setpoint:g}°"
        faults = [n for n in ("not_cooling", "not_responding") if getattr(self, n)]
        if faults:
            text += " FAULT:" + ",".join(faults)
        return text


class Room:
    def __init__(self, info, start_temp):
        self.id = info["id"]
        self.floor = info["floor"]
        self.kind = info["kind"]
        self.acs = [AC(a, self.id) for a in info["acs"]]
        self.temp = start_temp
        self.presence = False
        self.silent = set()  # sensors that stopped sending (see SENSOR_NAMES)


class Simulation:
    def __init__(self, start, seed=1, outside_min=24.0, outside_max=33.0, schedule=None, data="real"):
        self.rng = random.Random(seed)
        self.clock = start.replace(second=0, microsecond=0)
        self.outside_min = outside_min
        self.outside_max = outside_max
        room_infos = build_rooms(data)
        self.schedule = schedule or build_schedule(room_infos, self.rng)
        t_out = self.outside_temp()
        self.rooms = {r["id"]: Room(r, round(t_out + 1.5, 1)) for r in room_infos}
        self.acs = {ac.id: ac for room in self.rooms.values() for ac in room.acs}
        self.events = []        # (time, text) - shown on the console
        self.stay_in_break = {}  # room_id -> bool for the current break
        self.forced_empty = set()  # rooms everybody left in the middle of a lesson (command "leave")
        # Every room controller also runs the night shutdown and BR-10 when the server is down (#16)
        self.backups = {r.id: RoomBackup(SimRoomHardware(self, r)) for r in self.rooms.values()}
        self._update_presence(announce=False)

    # ---------- helpers ----------

    def now_min(self):
        return self.clock.hour * 60 + self.clock.minute

    def time_text(self):
        return self.clock.strftime("%H:%M")

    def log(self, text):
        self.events.append((self.time_text(), text))

    def outside_temp(self):
        """Daily curve: coldest at 03:00, hottest at 15:00."""
        hours = self.clock.hour + self.clock.minute / 60
        mid = (self.outside_min + self.outside_max) / 2
        amp = (self.outside_max - self.outside_min) / 2
        return mid - amp * math.cos(2 * math.pi * (hours - 3) / 24)

    def get_ac(self, ac_id):
        ac = self.acs.get(ac_id.upper())
        if not ac:
            raise SimError(f"Unknown AC: {ac_id} (example: 101-A)")
        return ac

    def get_room(self, room_id):
        room = self.rooms.get(room_id)
        if not room:
            raise SimError(f"Unknown room: {room_id} (example: 101)")
        return room

    def current_block(self, room_id, minute=None):
        minute = self.now_min() if minute is None else minute
        for block in self.schedule.get(room_id, []):
            if block[0] <= minute < block[1]:
                return block
        return None

    # ---------- commands from the server (what the ESP32 receives) ----------

    def command(self, ac_id, action, setpoint=None, mode=None, channel="ir"):
        """A command from the server to a room controller.

        channel "ir": like pressing the remote. No answer comes back from the AC -
        the server has to check the sensors to know if it worked (spec 6.6).
        channel "relay": opens/closes the contactor. Only ACs that have one.
        Returns a dict describing what the controller did (not whether the AC obeyed).
        """
        ac = self.get_ac(ac_id)
        if channel == "relay":
            if not ac.has_relay:
                raise SimError(f"{ac.id} has no relay")
            if action not in ("on", "off"):
                raise SimError("relay action must be on or off")
            ac.relay_closed = action == "on"
            if not ac.relay_closed:
                ac.on = False
            self.log(f"server relay {action}: {ac.id}")
            return {"ac_id": ac.id, "sent": True, "channel": "relay"}

        if channel != "ir":
            raise SimError("channel must be ir or relay")
        if action not in ("on", "off", "set"):
            raise SimError("action must be on, off or set")
        if mode is not None and mode not in ("cool", "heat"):
            raise SimError("mode must be cool or heat")
        on = {"on": True, "off": False, "set": None}[action]
        obeyed = ac.set_state(on=on, setpoint=setpoint, mode=mode)
        note = "" if obeyed else "  (AC did not react)"
        self.log(f"server IR {action}: {ac.id}{note}")
        return {"ac_id": ac.id, "sent": True, "channel": "ir"}

    # ---------- the remote in the classroom ----------

    def remote(self, ac_id, action, setpoint=None, who="remote"):
        ac = self.get_ac(ac_id)
        if action not in ("on", "off", "set"):
            raise SimError("remote action must be on, off or set")
        on = {"on": True, "off": False, "set": None}[action]
        obeyed = ac.set_state(on=on, setpoint=setpoint)
        extra = f" {setpoint:g}°" if setpoint is not None else ""
        note = "" if obeyed else "  (AC did not react)"
        self.log(f"{who}: {ac.id} {action}{extra}{note}")
        return obeyed

    # ---------- the class goes out in the middle of a lesson (for the demo, #49) ----------

    def leave(self, room_id):
        """Everybody leaves the room, even during a lesson, until back()."""
        room = self.get_room(room_id)
        self.forced_empty.add(room.id)
        room.presence = False
        self.log(f"everybody left room {room.id}")

    def back(self, room_id):
        room = self.get_room(room_id)
        self.forced_empty.discard(room.id)
        room.presence = bool(self.current_block(room.id)) or self.stay_in_break.get(room.id, False)
        self.log(f"the girls are back in room {room.id}" if room.presence
                 else f"room {room.id}: no lesson now, stays empty")

    # ---------- faults ----------

    def set_fault(self, kind, target, sensor=None):
        if kind == "not_cooling":
            self.get_ac(target).not_cooling = True
            self.log(f"FAULT on: {target.upper()} is not cooling")
        elif kind == "not_responding":
            self.get_ac(target).not_responding = True
            self.log(f"FAULT on: {target.upper()} is not responding")
        elif kind == "sensor":
            room = self.get_room(target)
            name = self._sensor_name(room, sensor or "all")
            room.silent.add(name)
            self.log(f"FAULT on: room {room.id} sensor '{name}' stopped sending")
        else:
            raise SimError(f"Unknown fault: {kind}. Options: {', '.join(FAULT_TYPES)}")

    def clear_faults(self, target=None):
        """Clear faults of one AC, one room (its ACs and sensors) or everything."""
        if target is None or target == "all":
            for ac in self.acs.values():
                ac.not_cooling = ac.not_responding = False
            for room in self.rooms.values():
                room.silent.clear()
            self.log("all faults cleared")
            return
        if target.upper() in self.acs:
            ac = self.acs[target.upper()]
            ac.not_cooling = ac.not_responding = False
            room = self.rooms[ac.room_id]
            room.silent = {s for s in room.silent if not s.endswith(":" + ac.id)}
        else:
            room = self.get_room(target)
            room.silent.clear()
            for ac in room.acs:
                ac.not_cooling = ac.not_responding = False
        self.log(f"faults cleared: {target.upper()}")

    def _sensor_name(self, room, sensor):
        """Sensor names: presence, room_temp, all, temp:<ac>, current:<ac>."""
        sensor = sensor.lower()
        if sensor in ("presence", "room_temp", "all"):
            return sensor
        if ":" in sensor:
            kind, ac_id = sensor.split(":", 1)
            ac_id = ac_id.upper()
            if kind in ("temp", "current") and ac_id in [a.id for a in room.acs]:
                return f"{kind}:{ac_id}"
        acs = ", ".join(a.id for a in room.acs)
        raise SimError(
            f"Unknown sensor '{sensor}'. Options: presence, room_temp, all, "
            f"temp:<AC>, current:<AC>  (ACs here: {acs})"
        )

    def active_faults(self):
        out = []
        for ac in self.acs.values():
            if ac.not_cooling:
                out.append({"type": "not_cooling", "target": ac.id})
            if ac.not_responding:
                out.append({"type": "not_responding", "target": ac.id})
        for room in self.rooms.values():
            for s in sorted(room.silent):
                out.append({"type": "sensor", "target": room.id, "sensor": s})
        return out

    # ---------- one minute of simulated time ----------

    def step(self):
        self.clock += timedelta(minutes=1)
        self._update_presence(announce=True)
        self._physics()
        for backup in self.backups.values():
            backup.step(self.clock)

    def _update_presence(self, announce):
        minute = self.now_min()
        for room in self.rooms.values():
            block = self.current_block(room.id, minute)
            if room.id in self.forced_empty:
                room.presence = False  # the class went out (assembly, trip...) - lesson still on the timetable
                continue
            if block:
                room.presence = True
                self.stay_in_break.pop(room.id, None)
                if announce and minute == block[0]:
                    self._people_arrive(room, block)
            else:
                prev = self.current_block(room.id, minute - 1)
                if prev and announce:
                    self._people_leave(room, minute)
                room.presence = self.stay_in_break.get(room.id, False)

    def _next_block_start(self, room_id, minute):
        starts = [b[0] for b in self.schedule.get(room_id, []) if b[0] >= minute]
        return min(starts) if starts else None

    def _people_arrive(self, room, block):
        """The class comes in. If it is hot and nobody turned the AC on, they use the remote."""
        acs_on = [a for a in room.acs if a.running]
        if acs_on or room.temp < 26:
            return
        chance = 0.9 if block[2] == "study" else 0.75
        if self.rng.random() < chance:
            self.remote(room.acs[0].id, "on", self.rng.choice([20, 22, 23, 24]))
            # a room with one AC (many real rooms) has no second one to turn on
            if len(room.acs) > 1 and room.temp > 29 and self.rng.random() < 0.5:
                self.remote(room.acs[1].id, "on", self.rng.choice([20, 22, 24]))

    def _people_leave(self, room, minute):
        nxt = self._next_block_start(room.id, minute)
        long_gap = nxt is None or nxt - minute > 20
        if long_gap:
            self.stay_in_break[room.id] = False
            # Some classes turn the AC off when they leave, some forget (the waste we measure).
            for ac in room.acs:
                if ac.running and self.rng.random() < 0.5:
                    self.remote(ac.id, "off")
        else:
            # Short break: sometimes a few girls stay in the room.
            self.stay_in_break[room.id] = self.rng.random() < 0.3

    def _physics(self):
        t_out = self.outside_temp()
        for room in self.rooms.values():
            delta = 0.015 * (t_out + 2 - room.temp)  # walls, windows, sun
            if room.presence:
                delta += 0.03                         # body heat
                if room.kind == "computer":
                    delta += 0.03                     # computers
            for ac in room.acs:
                delta += self._ac_minute(ac, room)
            room.temp += delta

            # During a lesson, once in a while someone changes the AC with the remote.
            if room.presence and self.current_block(room.id):
                for ac in room.acs:
                    if ac.running and self.rng.random() < 0.002:
                        if room.temp < 23 or self.rng.random() < 0.5:
                            self.remote(ac.id, "off", who="remote (cold)")
                        else:
                            self.remote(ac.id, "set", self.rng.choice([20, 21, 22, 25, 26]))

    def _ac_minute(self, ac, room):
        if not ac.running:
            ac.compressor = False
            effect = 0.0
        else:
            ac.minutes_on += 1
            cool = ac.mode == "cool"
            gap = room.temp - ac.setpoint if cool else ac.setpoint - room.temp
            if ac.not_cooling:
                ac.compressor = True   # keeps trying, never reaches the setpoint
            elif gap > 0.3:
                ac.compressor = True
            elif gap < -0.3:
                ac.compressor = False
            effect = 0.0
            if ac.compressor and not ac.not_cooling:
                power = COOLING_PER_MINUTE * ac.power_kw / 2.5
                effect = -power if cool else power
        ac.amps_sum += ac.amps()
        ac.amps_count += 1
        return effect

    # ---------- what the room controllers send ----------

    def ac_air_temp(self, ac, room, noise=True):
        """Temperature measured by the sensor next to the AC."""
        if ac.running and ac.compressor and not ac.not_cooling:
            target = room.temp - 7 if ac.mode == "cool" else room.temp + 9
        elif ac.running and not ac.not_cooling:
            target = room.temp - 1.5 if ac.mode == "cool" else room.temp + 2
        else:
            target = room.temp + 0.3
        return target + (self.rng.uniform(-0.2, 0.2) if noise else 0)

    def readings(self):
        """One message per room controller, like the ESP32 will send every 5 minutes.

        A sensor that stopped sending is simply missing from the message.
        If the whole controller is silent ("all"), no message is sent for the room.
        """
        messages = []
        stamp = self.clock.isoformat(timespec="seconds")
        for room in self.rooms.values():
            avg_amps = {}
            for ac in room.acs:
                avg_amps[ac.id] = ac.amps_sum / ac.amps_count if ac.amps_count else ac.amps()
                ac.amps_sum, ac.amps_count = 0.0, 0
            if "all" in room.silent:
                continue
            msg = {"controller_id": f"esp32-{room.id}", "room_id": room.id, "timestamp": stamp}
            if "presence" not in room.silent:
                msg["presence"] = room.presence
            if "room_temp" not in room.silent:
                msg["room_temp"] = round(room.temp + self.rng.uniform(-0.1, 0.1), 1)
            acs = []
            for ac in room.acs:
                item = {"ac_id": ac.id}
                if f"temp:{ac.id}" not in room.silent:
                    item["temp_near_ac"] = round(self.ac_air_temp(ac, room), 1)
                if ac.has_relay and f"current:{ac.id}" not in room.silent:
                    amps = avg_amps[ac.id] * self.rng.uniform(0.97, 1.03)
                    item["current_amps"] = round(amps, 2)
                acs.append(item)
            msg["acs"] = acs
            report = self.backups[room.id].report_items()
            if report:
                msg["offline_actions"] = report  # what the controller did alone (#16)
            messages.append(msg)
        return messages

    def server_answered(self, msg, answer):
        """The server answered a room message: keep its backup settings, drop what it got (#16)."""
        sent_at = datetime.fromisoformat(msg["timestamp"])
        self.backups[msg["room_id"]].server_answered(sent_at, answer.get("backup"),
                                                     msg.get("offline_actions", []))

    # ---------- status ----------

    def summary_line(self):
        rooms = self.rooms.values()
        occupied = sum(r.presence for r in rooms)
        on = [a for a in self.acs.values() if a.running]
        on_empty = [a for a in on if not self.rooms[a.room_id].presence]
        avg = sum(r.temp for r in rooms) / len(self.rooms)
        return (
            f"[{self.time_text()}] outside {self.outside_temp():.1f}°  "
            f"rooms occupied {occupied}/{len(self.rooms)}  ACs on {len(on)}/{len(self.acs)}  "
            f"(in empty rooms: {len(on_empty)})  avg room {avg:.1f}°  "
            f"faults {len(self.active_faults())}"
        )

    def room_status(self, room_id):
        room = self.get_room(room_id)
        block = self.current_block(room.id)
        lesson = f"{block[2]} until {min_to_hhmm(block[1])}" if block else "no lesson"
        lines = [
            f"Room {room.id} (floor {room.floor}, {room.kind}): {room.temp:.1f}°, "
            f"{'someone there' if room.presence else 'empty'}, {lesson}"
        ]
        for ac in room.acs:
            relay = " [relay]" if ac.has_relay else ""
            lines.append(f"  {ac.describe()}{relay}  worked {ac.minutes_on} min today")
        if room.silent:
            lines.append("  silent sensors: " + ", ".join(sorted(room.silent)))
        return "\n".join(lines)

    def state(self):
        """Full state as JSON-friendly dict (for GET /state)."""
        return {
            "time": self.clock.isoformat(timespec="minutes"),
            "outside_temp": round(self.outside_temp(), 1),
            "faults": self.active_faults(),
            "rooms": [
                {
                    "room_id": r.id,
                    "floor": r.floor,
                    "kind": r.kind,
                    "temp": round(r.temp, 1),
                    "presence": r.presence,
                    "silent_sensors": sorted(r.silent),
                    "acs": [
                        {
                            "ac_id": a.id,
                            "role": a.role,
                            "has_relay": a.has_relay,
                            "on": a.on,
                            "relay_closed": a.relay_closed,
                            "mode": a.mode,
                            "setpoint": a.setpoint,
                            "not_cooling": a.not_cooling,
                            "not_responding": a.not_responding,
                        }
                        for a in r.acs
                    ],
                }
                for r in self.rooms.values()
            ],
        }


def make_start(hhmm, day=None):
    day = day or datetime.now()
    h, m = hhmm.split(":")
    return day.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
