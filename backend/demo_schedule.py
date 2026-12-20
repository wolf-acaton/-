"""מערכת השעות של השרת כקובץ לסימולטור (אישיו #49, בדיקה כוללת ודמו).

בלי זה, לשרת ולסימולטור יש שתי מערכות שעות אקראיות שונות: השרת חושב שיש שיעור,
ובסימולטור החדר ריק (או להפך). בדמו זה נראה כמו באג.
הקובץ נכתב בפורמט של --schedule בסימולטור:
    {"101": [["08:00", "08:45"], ["08:50", "09:35"]], ...}
שיעור שבוטל לא נכתב, ולכן גם בסימולטור אין בו בנות.

מתיקיית backend, אחרי python -m db.seed:
    python -m demo_schedule
    python -m demo_schedule --date 2026-12-20 --out ..\\demo_schedule.json

לתרחיש (#49): --full-day 109,110,111,114,116 נותן לחדרים האלה יום לימודים מלא (כל השיעורים עד סוף
היום של הקומה), כדי שהאירועים בתרחיש תמיד יקרו בזמן שיעור, גם אם השיעורים האקראיים של db.seed ישתנו.
"""

import argparse
import json
from datetime import date

from db.database import connect, db_path
from db.seed import SUBJECTS, periods_until


def export_schedule(conn, day):
    """{room_id: [[start, end], ...]} של השיעורים שלא בוטלו ביום day (YYYY-MM-DD)."""
    schedule = {r["id"]: [] for r in conn.execute("SELECT id FROM rooms ORDER BY id")}
    for row in conn.execute(
        "SELECT room_id, start_time, end_time FROM lessons WHERE date = ? AND is_cancelled = 0 "
        "ORDER BY room_id, start_time",
        (day,),
    ):
        schedule.setdefault(row["room_id"], []).append([row["start_time"][:5], row["end_time"][:5]])
    return schedule


def ensure_full_day(conn, day, room_ids):
    """יום לימודים מלא בחדרים room_ids ביום day: כל השיעורים מ-08:00 עד סוף היום של השנתון (15:00 בלי שנתון).

    השיעורים הקודמים של החדרים האלה ביום הזה נמחקים. זורקת ValueError על חדר שלא קיים.
    """
    for i, room_id in enumerate(room_ids):
        room = conn.execute(
            "SELECT r.id, g.day_end_time FROM rooms r LEFT JOIN grades g ON g.id = r.grade_id WHERE r.id = ?",
            (room_id,),
        ).fetchone()
        if room is None:
            raise ValueError(f"אין חדר {room_id} במסד")
        conn.execute("DELETE FROM lessons WHERE room_id = ? AND date = ?", (room_id, day))
        for n, (start, end) in enumerate(periods_until(room["day_end_time"] or "15:00")):
            conn.execute(
                "INSERT INTO lessons (room_id, date, start_time, end_time, subject) VALUES (?, ?, ?, ?, ?)",
                (room_id, day, start, end, SUBJECTS[(i + n) % len(SUBJECTS)]),
            )


def write_schedule(path, day, db=None, full_day=()):
    with connect(db or db_path()) as conn:
        if full_day:
            ensure_full_day(conn, day, full_day)
        schedule = export_schedule(conn, day)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(schedule, f, ensure_ascii=False, indent=1)
    return sum(len(blocks) for blocks in schedule.values())


def main():
    p = argparse.ArgumentParser(description="Write the server timetable as a simulator --schedule file")
    p.add_argument("--date", default=date.today().isoformat(), help="YYYY-MM-DD, default today")
    p.add_argument("--out", default="demo_schedule.json")
    p.add_argument("--full-day", default="", help="rooms that get a full school day, e.g. 109,110,111")
    args = p.parse_args()
    rooms = [r.strip() for r in args.full_day.split(",") if r.strip()]
    count = write_schedule(args.out, args.date, full_day=rooms)
    print(f"{count} lessons on {args.date} written to {args.out}")
    print(f'next: python ../hardware/simulator/simulator.py --schedule {args.out}')


if __name__ == "__main__":
    main()
