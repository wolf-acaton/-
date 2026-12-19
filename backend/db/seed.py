"""Create the database and load the demo data - one command.

From the backend folder:
    python -m db.seed

Every run starts from scratch: the old aklima.db is deleted and built again.

Demo data:
- 3 grades (floors 1-3) with their end-of-day time and secretary
- 38 rooms: 3 floors x 10 classrooms + 8 computer rooms on floor 4
- 2 ACs in every room (A = main and newer, B = secondary), the same names as the simulator
- one user for every role (and a secretary for every grade)
- the starting values of all the rules (spec section 6.2) and the settings
- lessons for one day, so the screens have something to show
"""

import argparse
import json
import random
from datetime import date, datetime

from db.database import connect, create_tables, db_path
from db.passwords import hash_password

DEMO_PASSWORD = "1234"

# Must match hardware/simulator/rooms.py
GRADES = [
    {"name": "ד׳", "floor": 1, "day_end_time": "13:30"},
    {"name": "ה׳", "floor": 2, "day_end_time": "14:15"},
    {"name": "ו׳", "floor": 3, "day_end_time": "15:00"},
]
CLASSROOMS_PER_FLOOR = 10
COMPUTER_FLOOR = 4
COMPUTER_ROOMS = 8

USERS = [
    # name, username, role, grade name (for a secretary)
    ("יוסף כהן", "caretaker", "caretaker", None),
    ("רחל לוי", "secretary_d", "secretary", "ד׳"),
    ("שרה כץ", "secretary_h", "secretary", "ה׳"),
    ("מרים פרידמן", "secretary_v", "secretary", "ו׳"),
    ("הנהלת הסמינר", "management", "management", None),
]

MANUFACTURERS = [("Tadiran", "Alpha"), ("Electra", "Platinum"), ("Tornado", "WD"), ("Gree", "Pular")]

SUBJECTS = ["חומש", "נביא", "הלכה", "דקדוק", "מתמטיקה", "אנגלית", "היסטוריה", "מדעים"]

DAY_START = "08:00"
LESSON_MINUTES = 45
LONG_BREAK_AFTER = {2: 15, 4: 15}

# Starting values from the spec, section 6.2. Part A: version 3.0, part B: version 2.6.
RULES = [
    ("BR-01", "קירור מראש ביום חם מאוד", "A",
     {"outside_min": 30, "minutes_before": 15, "acs": 2}, 1, None),
    ("BR-02", "קירור מראש ביום חם", "A",
     {"outside_min": 26, "outside_max": 30, "minutes_before": 10, "acs": 1}, 1, None),
    ("BR-03", "יום לא חם", "A",
     {"outside_below": 26, "turn_on_in_lesson_above": 24}, 1, None),
    ("BR-04", "חימום מראש", "A",
     {}, 0, "בוטל בחלק א': אין חימום אוטומטי, חימום רק בשלט"),
    ("BR-05", "טמפרטורת יעד", "A",
     {"cool_setpoint": 24}, 1, None),
    ("BR-06", "חדר ריק באמצע שיעור", "A",
     {"alert_after_min": 5, "off_after_min": 15, "grace_first_min": 15}, 1, None),
    ("BR-07", "חזרה לחדר", "A",
     {"only_after_system_off": True}, 1, None),
    ("BR-08", "הפסקה", "A",
     {"short_break_max_min": 15, "stayed_off_after_min": 15}, 1, None),
    ("BR-09", "מזגן אחד מספיק", "A",
     {"two_acs_from": 27, "two_acs_from_computer_room": 26}, 1, None),
    ("BR-10", "הגנה על חדרי מחשבים", "A",
     {"on_at": 30, "off_at": 28, "active_from": "00:00", "active_until": "00:00"}, 1,
     "כששתי השעות שוות, הכלל פועל כל היום"),
    ("BR-11", "תוקף פקודה מהלוח", "A",
     {"valid_min": 60}, 1, None),
    ("BR-12", "כיבוי לילה", "A",
     {"setting": "closing_time", "reconnect_at": "night_reconnect_time", "except_computer_rooms": True}, 1,
     "שעת הסגירה ושעת החיבור בבוקר נמצאות בהגדרות"),
    ("BR-13", "מזגן שהודלק בשלט בחדר ריק בלי שיעור", "A",
     {"off_after_min": 15}, 1, None),
    ("BR-17", "שינוי בשלט", "A",
     {"remote_on_off_after_empty_min": 15}, 1, None),
    ("BR-18a", "חיישן נוכחות לא שולח נתונים", "A",
     {"do_not_turn_off": True}, 1, None),
    ("BR-19a", "מערכת השעות לא זמינה", "A",
     {"use_last_version": True}, 1, None),
    ("BR-20a", "תחילת הערב", "A",
     {"from": "grade_day_end_time"}, 1, "השעה לכל שנתון בטבלת השנתונים. ערכי דמה, לאסוף"),
    ("BR-21", "הכפתור \"להשאיר פועל\"", "A",
     {"valid_until": "end_of_lesson"}, 1, None),
    ("BR-14", "חשד לתקלה", "B",
     {"no_temp_drop_min": 20, "commands_without_response": 2, "sources_needed": 2,
      "abnormal_amps_percent": 150, "abnormal_min": 15}, 1, None),
    ("BR-15", "תזכורת ניקוי", "B",
     {"every_work_hours": 300}, 1, "לאמת עם טכנאי"),
    ("BR-16", "המלצה להחליף", "B",
     {"repairs_months": 24, "repairs_over_percent_of_new": 50, "age_over_years": 12,
      "new_ac_price": None}, 1, "מחיר מזגן חדש: שאלה פתוחה באפיון"),
    ("BR-18b", "סימן חיים של חיישן", "B",
     {"send_every_min": 5, "sensor_fault_after_min": 15}, 1, None),
    ("BR-19b", "בדיקה אחרי תיקון", "B",
     {"check_on_next_run": True, "check_min": 15}, 1, None),
    ("BR-20b", "תזכורות על תקלות פתוחות", "B",
     {"suspect_hours": 24, "open_days": 3}, 1, None),
]

SETTINGS = [
    ("closing_time", "22:00", "שעת הסגירה (כיבוי לילה, BR-12)"),
    ("night_reconnect_time", "06:00", "חיבור הקונטקטורים מחדש בבוקר"),
    ("kwh_price", "0.64", "מחיר קוט\"ש בש\"ח (ערך דמה, לעדכן)"),
    ("monitoring_only", "0", "מצב \"מעקב בלבד\": 1 = פעיל"),
    ("evening_ends", "07:00", "סוף הערב בבוקר: עד השעה הזאת התראות נשמרות ל\"התראות הערב\" (BR-20a)"),
]


def to_min(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def periods_until(day_end):
    out, t, n = [], to_min(DAY_START), 1
    while t + LESSON_MINUTES <= to_min(day_end):
        out.append((to_hhmm(t), to_hhmm(t + LESSON_MINUTES)))
        t += LESSON_MINUTES + LONG_BREAK_AFTER.get(n, 5)
        n += 1
    return out


def seed(path=None, lessons_date=None, seed_value=1):
    rng = random.Random(seed_value)
    lessons_date = lessons_date or date.today().isoformat()
    now = datetime.now().isoformat(timespec="seconds")
    path = create_tables(path)

    with connect(path) as conn:
        # grades (the secretary is added after the users exist)
        grade_ids = {}
        for g in GRADES:
            cur = conn.execute(
                "INSERT INTO grades (name, floor, day_end_time) VALUES (?, ?, ?)",
                (g["name"], g["floor"], g["day_end_time"]),
            )
            grade_ids[g["name"]] = cur.lastrowid

        # users
        for name, username, role, grade in USERS:
            cur = conn.execute(
                "INSERT INTO users (name, username, password_hash, role, grade_id) VALUES (?, ?, ?, ?, ?)",
                (name, username, hash_password(DEMO_PASSWORD), role, grade_ids.get(grade)),
            )
            if role == "secretary":
                conn.execute("UPDATE grades SET secretary_id = ? WHERE id = ?",
                             (cur.lastrowid, grade_ids[grade]))

        # rooms and ACs
        rooms = []
        for g in GRADES:
            for n in range(1, CLASSROOMS_PER_FLOOR + 1):
                rooms.append((f"{g['floor']}{n:02d}", g["floor"], grade_ids[g["name"]], 0, n))
        for n in range(1, COMPUTER_ROOMS + 1):
            rooms.append((f"{COMPUTER_FLOOR}{n:02d}", COMPUTER_FLOOR, None, 1, n))

        for room_id, floor, grade_id, is_computer, n in rooms:
            conn.execute(
                "INSERT INTO rooms (id, floor, grade_id, is_computer_room) VALUES (?, ?, ?, ?)",
                (room_id, floor, grade_id, is_computer),
            )
            for number, letter in ((1, "A"), (2, "B")):
                main = letter == "A"
                # Same wiring as the simulator: computer rooms - both ACs on a contactor,
                # classrooms - only the main AC in odd-numbered rooms.
                relay = bool(is_computer) or (main and n % 2 == 1)
                maker, model = rng.choice(MANUFACTURERS)
                year = rng.randint(2020, 2024) if main else rng.randint(2010, 2016)
                work_hours = round(rng.uniform(500, 6000), 1)
                since_cleaning = round(rng.uniform(10, 330), 1)  # a few are already past 300
                conn.execute(
                    """INSERT INTO acs (id, tag, room_id, position_in_room, manufacturer, model, year,
                           is_new, power_kw, control_method, can_remote_power, has_current_sensor,
                           is_main, status, work_hours, hours_since_cleaning, added_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?, ?)""",
                    (
                        f"{room_id}-{letter}", f"AC-{room_id}-{number}", room_id,
                        "קיר החלונות" if main else "קיר הדלת",
                        maker, f"{model} {rng.choice([18, 24, 30])}", year,
                        1 if main else 0,
                        3.5 if is_computer else 2.5,
                        "ir_relay" if relay else "ir",
                        1 if relay else 0, 1 if relay else 0,
                        1 if main else 0,
                        work_hours, min(since_cleaning, work_hours), now,
                    ),
                )

        # lessons for one day
        lesson_count = 0
        for room_id, floor, grade_id, is_computer, n in rooms:
            day_end = GRADES[floor - 1]["day_end_time"] if not is_computer else "15:00"
            for i, (start, end) in enumerate(periods_until(day_end)):
                if is_computer and i % 2:
                    continue  # computer rooms are used about half the day
                if not is_computer and rng.random() < 0.1:
                    continue  # a free period
                subject = "מחשבים" if is_computer else rng.choice(SUBJECTS)
                conn.execute(
                    "INSERT INTO lessons (room_id, date, start_time, end_time, subject) VALUES (?, ?, ?, ?, ?)",
                    (room_id, lessons_date, start, end, subject),
                )
                lesson_count += 1

        # rules and settings
        for code, name, part, params, active, note in RULES:
            conn.execute(
                "INSERT INTO rules (code, name, part, params, is_active, note) VALUES (?, ?, ?, ?, ?, ?)",
                (code, name, part, json.dumps(params, ensure_ascii=False), active, note),
            )
        conn.executemany("INSERT INTO settings (key, value, description) VALUES (?, ?, ?)", SETTINGS)

        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("grades", "rooms", "acs", "users", "lessons", "rules", "settings")
        }
    return path, counts


def main():
    p = argparse.ArgumentParser(description="Create aklima.db with demo data")
    p.add_argument("--date", help="date of the demo lessons (YYYY-MM-DD), default today")
    p.add_argument("--db", help="where to create the database file")
    args = p.parse_args()

    path, counts = seed(args.db or db_path(), lessons_date=args.date)
    print(f"Database created: {path}")
    for table, n in counts.items():
        print(f"  {table:10} {n}")
    print(f"Demo users: caretaker, secretary_d, secretary_h, secretary_v, management "
          f"(password {DEMO_PASSWORD})")


if __name__ == "__main__":
    main()
