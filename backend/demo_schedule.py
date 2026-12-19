"""מערכת השעות של השרת כקובץ לסימולטור (אישיו #49, בדיקה כוללת ודמו).

בלי זה, לשרת ולסימולטור יש שתי מערכות שעות אקראיות שונות: השרת חושב שיש שיעור,
ובסימולטור החדר ריק (או להפך). בדמו זה נראה כמו באג.
הקובץ נכתב בפורמט של --schedule בסימולטור:
    {"101": [["08:00", "08:45"], ["08:50", "09:35"]], ...}
שיעור שבוטל לא נכתב, ולכן גם בסימולטור אין בו בנות.

מתיקיית backend, אחרי python -m db.seed:
    python -m demo_schedule
    python -m demo_schedule --date 2026-12-20 --out ..\\demo_schedule.json
"""

import argparse
import json
from datetime import date

from db.database import connect, db_path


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


def write_schedule(path, day, db=None):
    with connect(db or db_path()) as conn:
        schedule = export_schedule(conn, day)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(schedule, f, ensure_ascii=False, indent=1)
    return sum(len(blocks) for blocks in schedule.values())


def main():
    p = argparse.ArgumentParser(description="Write the server timetable as a simulator --schedule file")
    p.add_argument("--date", default=date.today().isoformat(), help="YYYY-MM-DD, default today")
    p.add_argument("--out", default="demo_schedule.json")
    args = p.parse_args()
    count = write_schedule(args.out, args.date)
    print(f"{count} lessons on {args.date} written to {args.out}")
    print(f'next: python ../hardware/simulator/simulator.py --schedule {args.out}')


if __name__ == "__main__":
    main()
