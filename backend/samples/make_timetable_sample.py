"""בונה את קובץ הדוגמה של מערכת השעות, samples/timetable_sample.json, מאותם שיעורים שיש בנתוני הדמה.

עד שתהיה לנו גישה למערכת השעות של הסמינר (אישיו #9), השרת קורא את הקובץ הזה.
לשיעורים בקובץ אין תאריך, אז הם נחשבים למערכת של כל יום.

בתיקייה backend:  python -m samples.make_timetable_sample
"""

import json
import tempfile
from pathlib import Path

from db.database import connect
from db.seed import seed

SAMPLE_FILE = Path(__file__).with_name("timetable_sample.json")


def make_sample(path=SAMPLE_FILE):
    with tempfile.TemporaryDirectory() as tmp:  # מסד זמני, לא המסד שעובדים איתו
        db, _ = seed(Path(tmp) / "sample.db", data="demo")
        with connect(db) as conn:
            rows = conn.execute(
                "SELECT room_id, start_time, end_time, subject FROM lessons ORDER BY room_id, start_time"
            ).fetchall()
    lessons = [
        {"room": r["room_id"], "start": r["start_time"], "end": r["end_time"],
         "subject": r["subject"], "cancelled": False}
        for r in rows
    ]
    # שיעור בכל שורה, כדי שיהיה נוח לערוך ביד (למשל לסמן "cancelled": true ולראות שהשיעור בוטל)
    lines = ",\n".join("  " + json.dumps(lesson, ensure_ascii=False) for lesson in lessons)
    Path(path).write_text('{"lessons": [\n' + lines + "\n]}\n", encoding="utf-8")
    return path, len(lessons)


if __name__ == "__main__":
    out, n = make_sample()
    print(f"נוצר {out} עם {n} שיעורים")
