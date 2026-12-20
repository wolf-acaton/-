"""The building and the school day that the simulator plays.

Real building (the default): the seminary's rooms and ACs from the survey (data/acs.csv),
the same as `python -m db.seed`. The file has no power or contactor details yet, so the
simulator plays every AC as 2.5 kW, IR only (no relay and no current meter).

Demo building (--demo), as in the spec (section 6.3 / issue #2), the same as `python -m db.seed --demo`:
floors 1-3 have 10 classrooms each (grades ד', ה', ו'), floor 4 has 8 computer rooms.
Every room has two ACs: A (main) and B (secondary).
"""

import importlib.util
import json
import random
from pathlib import Path

FLOORS = {
    1: {"kind": "class", "rooms": 10, "day_end": "13:30"},
    2: {"kind": "class", "rooms": 10, "day_end": "14:15"},
    3: {"kind": "class", "rooms": 10, "day_end": "15:00"},
    4: {"kind": "computer", "rooms": 8, "day_end": "15:00"},
}

# Real building: when the day ends on each floor (the grade of the floor), the rest 15:00
REAL_DAY_END = {1: "13:30", 2: "14:15", 3: "15:00"}
DEFAULT_POWER_KW = 2.5   # until the survey has the power of each AC

BACKEND = Path(__file__).resolve().parents[2] / "backend"

DAY_START = "08:00"
LESSON_MINUTES = 45
# Break after each lesson (lesson number -> minutes). Long breaks after lessons 2 and 4.
BREAKS = {2: 15, 4: 15}
SHORT_BREAK = 5


def hhmm_to_min(text):
    h, m = text.split(":")
    return int(h) * 60 + int(m)


def min_to_hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def load_backend_module(name, filename):
    """Loads a server file as it is (the simulator must not copy the server's rules)."""
    spec = importlib.util.spec_from_file_location(name, BACKEND / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _real_data():
    """The same reader the server uses (backend/db/real_data.py), so both see the same building."""
    return load_backend_module("aklima_real_data", Path("db") / "real_data.py")


def build_real_rooms(planned=False):
    """planned=True: with the planned contactors and current meters (#11), like the server's
    python -m db.seed --planned-hardware (the same rule: backend/db/real_data.planned_relays)."""
    data = _real_data()
    acs = data.load_acs()
    real_rooms = data.load_rooms(acs)
    relays = data.planned_relays(acs, real_rooms) if planned else set()
    rooms = []
    for room in real_rooms:
        if room["is_computer"]:
            kind = "computer"
        elif room["not_classroom"]:
            kind = "other"      # office, library, staff room: no lessons
        else:
            kind = "class"
        room_acs = []
        for ac in acs:
            if ac["room_id"] != room["id"]:
                continue
            role = {1: "main", 0: "secondary"}.get(ac["is_main"], "unknown")
            relay = ac["control_method"] == "ir_relay" or ac["id"] in relays
            room_acs.append({
                "id": ac["id"],
                "role": role,
                "power_kw": ac["power_kw"] or DEFAULT_POWER_KW,
                "has_relay": relay,
            })
        rooms.append({
            "id": room["id"],
            "floor": room["floor"],
            "kind": kind,
            "day_end": REAL_DAY_END.get(room["floor"], "15:00"),
            "acs": room_acs,
        })
    return rooms


def build_rooms(data="real"):
    """Return the list of rooms with their ACs.
    data: "real" (the survey), "real_planned" (the survey + the planned contactors) or "demo" (38 rooms)."""
    if data in ("real", "real_planned"):
        return build_real_rooms(planned=data == "real_planned")
    if data != "demo":
        raise ValueError(f"unknown data: {data} (real / real_planned / demo)")
    rooms = []
    for floor, info in FLOORS.items():
        for n in range(1, info["rooms"] + 1):
            room_id = f"{floor}{n:02d}"
            acs = []
            for letter, role in (("A", "main"), ("B", "secondary")):
                # Some ACs are wired through a contactor (relay + current meter).
                # Computer rooms: all of them. Classrooms: the main AC in odd rooms.
                has_relay = info["kind"] == "computer" or (letter == "A" and n % 2 == 1)
                acs.append({
                    "id": f"{room_id}-{letter}",
                    "role": role,
                    "power_kw": 3.5 if info["kind"] == "computer" else 2.5,
                    "has_relay": has_relay,
                })
            rooms.append({
                "id": room_id,
                "floor": floor,
                "kind": info["kind"],
                "day_end": info["day_end"],
                "acs": acs,
            })
    return rooms


def lesson_periods(day_end):
    """Lesson time slots from DAY_START until day_end, as (start, end) minutes."""
    periods = []
    t = hhmm_to_min(DAY_START)
    end = hhmm_to_min(day_end)
    number = 1
    while t + LESSON_MINUTES <= end:
        periods.append((t, t + LESSON_MINUTES))
        t += LESSON_MINUTES + BREAKS.get(number, SHORT_BREAK)
        number += 1
    return periods


def build_schedule(rooms, rng):
    """Who is in which room, and when.

    Returns {room_id: [(start_min, end_min, "lesson" | "study"), ...]}.
    Classrooms: most periods have a lesson, some are free.
    Computer rooms: about half the periods.
    In the afternoon a few girls come to study in 3 random classrooms
    (no lesson, they turn the AC on with the remote).
    """
    schedule = {}
    for room in rooms:
        day_end = room["day_end"]
        chance = {"class": 0.88, "computer": 0.5}.get(room["kind"], 0)
        blocks = [
            (start, end, "lesson")
            for start, end in lesson_periods(day_end)
            if rng.random() < chance
        ]
        schedule[room["id"]] = blocks

    classrooms = [r["id"] for r in rooms if r["kind"] == "class"]
    for room_id in rng.sample(classrooms, 3):
        start = hhmm_to_min("16:00") + rng.choice([0, 15, 30])
        schedule[room_id].append((start, start + 90, "study"))
    return schedule


def load_schedule_file(path, rooms):
    """Optional schedule file:
    {"101": [["08:00", "09:35"], ["10:00", "11:30"]], ...}
    Rooms not in the file have no lessons.
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    schedule = {r["id"]: [] for r in rooms}
    for room_id, blocks in data.items():
        if room_id not in schedule:
            raise ValueError(f"Unknown room in schedule file: {room_id}")
        schedule[room_id] = [
            (hhmm_to_min(start), hhmm_to_min(end), "lesson") for start, end in blocks
        ]
    return schedule


if __name__ == "__main__":
    all_rooms = build_rooms()
    sched = build_schedule(all_rooms, random.Random(1))
    for r in all_rooms[:3]:
        print(r["id"], [(min_to_hhmm(s), min_to_hhmm(e), k) for s, e, k in sched[r["id"]]])
