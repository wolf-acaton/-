"""הדגמה של דוח החיסכון והמונה החי (אישיו #31): שבוע "מעקב בלבד" ושבוע אחריו, בקומה 1.

מהתיקייה backend:
    python -m db.seed --demo
    python demo_savings.py

הנתונים מומצאים. כדי לחזור למסד נקי מריצים שוב python -m db.seed.
"""

from datetime import datetime, time, timedelta

from db.database import connect
from decision_log import record_decision
from savings import savings_report

FLOOR = 1
WEEK = 7
SECOND_AC_OFF = 9        # בשבוע השני "מזגן אחד מספיק" מכבה את המזגן השני ב-09:00


def room_at(moment, room_number, monitoring):
    """(יש בנות בחדר, מזגן ראשי דולק, מזגן שני דולק)."""
    hour = moment.hour + moment.minute / 60
    present = 8 <= hour < 13.5
    if monitoring:
        left_on = 13.5 <= hour < 14.5 + room_number % 4      # נשארו דולקים אחרי הלימודים
        return present, present or left_on, present or left_on
    left_on = 13.5 <= hour < 13.75                            # נכבים אחרי 15 דקות
    return present, present or left_on, 8 <= hour < SECOND_AC_OFF


def main():
    now = datetime.now().replace(second=0, microsecond=0)
    now -= timedelta(minutes=now.minute % 5)
    today = datetime.combine(now.date(), time.min)
    start, switch = today - timedelta(days=2 * WEEK), today - timedelta(days=WEEK)

    with connect() as conn:
        if conn.execute("SELECT 1 FROM sensor_readings LIMIT 1").fetchone():
            raise SystemExit("כבר יש קריאות חיישנים במסד. מריצים קודם python -m db.seed (מוחק את הנתונים המקומיים)")
        rooms = [r["id"] for r in conn.execute("SELECT id FROM rooms WHERE floor = ? ORDER BY id", (FLOOR,))]
        rows = []
        for number, room in enumerate(rooms):
            moment = start
            while moment <= now:
                present, main_on, second_on = room_at(moment, number, moment < switch)
                if moment == now and number < 2:
                    present, main_on = False, True            # בשביל המונה החי: שני חדרים ריקים עם מזגן דולק
                stamp = moment.isoformat(timespec="seconds")
                rows.append((stamp, room, None, int(present), 25.0, None))
                for letter, on in (("A", main_on), ("B", second_on)):
                    rows.append((stamp, room, f"{room}-{letter}", None, 15.0 if on else 25.0, 9.0 if on else 0.05))
                moment += timedelta(minutes=5)
        conn.executemany("INSERT INTO sensor_readings (timestamp, room_id, ac_id, presence, temperature, current_amps) "
                         "VALUES (?, ?, ?, ?, ?, ?)", rows)
        conn.execute("INSERT INTO monitoring_periods (started_at, ended_at) VALUES (?, ?)",
                     (start.isoformat(), switch.isoformat()))
        for day in range(WEEK):
            off_at = switch + timedelta(days=day, hours=SECOND_AC_OFF)
            for room in rooms:
                record_decision(conn, f"{room}-B", "off", "החדר הגיע ל-24°, מספיק מזגן אחד", "auto", "BR-09",
                                timestamp=off_at.isoformat(timespec="seconds"))
        report = savings_report(conn)

    print(f"חדרים ריקים: נחסכו {report['saved']['hours']} שעות, {report['saved']['ils']} ₪")
    print(f"מזגן אחד מספיק: {report['one_ac']['hours']} שעות, {report['one_ac']['ils']} ₪")


if __name__ == "__main__":
    main()
