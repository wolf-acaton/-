"""The building and the school day that the simulator plays.

38 rooms, as in the spec (section 6.3 / issue #2):
floors 1-3 have 10 classrooms each (grades ד', ה', ו'), floor 4 has 8 computer rooms.
Every room has two ACs: A (main) and B (secondary).
"""

import json
import random

FLOORS = {
    1: {"kind": "class", "rooms": 10, "day_end": "13:30"},
    2: {"kind": "class", "rooms": 10, "day_end": "14:15"},
    3: {"kind": "class", "rooms": 10, "day_end": "15:00"},
    4: {"kind": "computer", "rooms": 8, "day_end": "15:00"},
}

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


def build_rooms():
    """Return the list of rooms with their ACs."""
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
        day_end = FLOORS[room["floor"]]["day_end"]
        chance = 0.88 if room["kind"] == "class" else 0.5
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
