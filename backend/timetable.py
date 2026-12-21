"""קבלת מערכת השעות (אישיו #9, FR-03, BR-19a).

בכל בוקר מקבלים את השיעורים של היום, ואז בודקים שינויים וביטולים כל 15 דקות.
רץ בכל קריאת חיישנים, לפי הזמן שלה (כמו כיבוי הלילה של #22), וגם בכפתור "לקבל עכשיו".

עוד אין לנו גישה למערכת השעות של הסמינר, אז עובדים עם קובץ דוגמה באותו מבנה (סעיף 6.7 באפיון):
    AKLIMA_TIMETABLE_FILE=samples/timetable_sample.json
בלי המשתנה הזה אין מקור: לא נוגעים בשיעורים שבמסד ולא נרשם כלום.
כשתגיע הגישה למערכת האמיתית, מחליפים רק את המקור (פונקציה שמקבלת תאריך ומחזירה רשימת שיעורים).

מבנה שיעור במקור:
    {"room": "101", "date": "2026-12-17", "start": "08:00", "end": "08:45",
     "subject": "מתמטיקה", "cancelled": false}
"date" לא חובה: שיעור בלי תאריך הוא חלק מהמערכת של כל יום (נוח לקובץ הדוגמה).

איך מעדכנים את השיעורים של היום:
- שיעור מזוהה לפי חדר + תאריך + שעת התחלה.
- שיעור חדש נוסף. שינוי בשעת הסיום או במקצוע מתעדכן.
- שיעור שסומן "בוטל", או שנעלם מהמקור, מסומן is_cancelled. לא מוחקים, כדי שיישאר תיעוד.
- שיעור שבוטל וחזר למקור: הביטול מתבטל.
- שורה לא תקינה (חדר לא מוכר, שעה לא תקינה) לא נקלטת, ונרשמת ב-skipped.

BR-19a: כשהמקור לא זמין, או מחזיר משהו לא תקין, לא משנים כלום וממשיכים לפי הגרסה האחרונה.
בפעם הראשונה שזה קורה (אחרי קבלה שהצליחה) נשלחת התראה לאב הבית.
מערכת ריקה ליום שיש בו שיעורים במסד נחשבת לא תקינה: מקור תקול שמחזיר [] לא יבטל את כל היום.
"""

import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from alerts import CARETAKER, create_alert

SYNC_EVERY_MIN = 15
ALERT_TYPE = "timetable_unavailable"
BACKEND_DIR = Path(__file__).resolve().parent
TIME_PATTERN = re.compile(r"(\d{1,2}):(\d{2})(?::\d{2})?")


class TimetableUnavailable(Exception):
    """המקור לא זמין או החזיר משהו שאי אפשר לקרוא."""


# ---------- המקור ----------

def file_source(path):
    """מקור מקובץ JSON: רשימת שיעורים, או {"lessons": [...]}."""
    path = Path(path)
    if not path.is_absolute():
        path = BACKEND_DIR / path

    def source(day):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))  # גם קובץ ששמרו בפנקס הרשימות (עם BOM)
        except FileNotFoundError:
            raise TimetableUnavailable(f"הקובץ {path.name} לא נמצא") from None
        except OSError:
            raise TimetableUnavailable(f"אי אפשר לקרוא את הקובץ {path.name}") from None
        except ValueError as e:
            raise TimetableUnavailable(f"הקובץ {path.name} לא בפורמט JSON תקין: {e}") from None
        if isinstance(data, dict):
            data = data.get("lessons")
        if not isinstance(data, list):
            raise TimetableUnavailable(f"בקובץ {path.name} אין רשימת שיעורים")
        return data

    return source


def default_source():
    """המקור: כל הגיליונות (timetable_sheets.py), או רק חדרי המחשבים (AKLIMA_TIMETABLE_SHEET), אחרת קובץ (AKLIMA_TIMETABLE_FILE), אחרת None."""
    from google_timetable import default_sheet_source, sheet_config  # הספריות של Google נטענות רק כשצריך
    from assistant import setting
    from timetable_sheets import all_sheets_source, computer_sheet_source, configured
    if configured():  # כל הגיליונות (קודש, שופרא, תפוסה) – וחדרי המחשבים בתוכם
        computer = computer_sheet_source(setting("AKLIMA_TIMETABLE_SHEET")) if sheet_config() else None
        return all_sheets_source(computer=computer)
    if sheet_config():
        return default_sheet_source()
    path = os.environ.get("AKLIMA_TIMETABLE_FILE")
    return file_source(path) if path else None


# ---------- בדיקת שורה ----------

def _hhmm(value):
    """"8:00", "08:00" או "08:00:00" -> "08:00". אחרת None."""
    if not isinstance(value, str):
        return None
    match = TIME_PATTERN.fullmatch(value.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _key_of(row, rooms):
    """(חדר, שעת התחלה) של שורה לא תקינה, אם אפשר לזהות אותם. כדי לא לבטל שיעור קיים בגלל שורה פגומה."""
    if not isinstance(row, dict):
        return None
    room = str(row.get("room") if row.get("room") is not None else "").strip()
    start = _hhmm(row.get("start"))
    return (room, start) if room in rooms and start else None


def _clean(row, rooms):
    """(שיעור מסודר, None) או (None, סיבה)."""
    if not isinstance(row, dict):
        return None, "שורה שאינה שיעור"
    room = row.get("room")
    room = str(room).strip() if room is not None else ""
    if room not in rooms:
        return None, f"חדר לא מוכר: {room or '(ריק)'}"
    start, end = _hhmm(row.get("start")), _hhmm(row.get("end"))
    if start is None or end is None:
        return None, "שעת התחלה או סיום לא תקינה"
    if start >= end:
        return None, "שעת הסיום לא אחרי שעת ההתחלה"
    subject = row.get("subject")
    subject = str(subject).strip() if subject is not None else ""
    cancelled = row.get("cancelled", False)
    if not isinstance(cancelled, bool):
        return None, "\"cancelled\" צריך להיות true או false"
    return {
        "room_id": room,
        "start_time": start,
        "end_time": end,
        "subject": subject or None,
        "is_cancelled": 1 if cancelled else 0,
    }, None


def _describe(row):
    if isinstance(row, dict):
        return {k: row.get(k) for k in ("room", "start", "end") if k in row}
    return str(row)[:50]


# ---------- עדכון המסד ----------

def _record(conn, now, day, status, counts=None, skipped=None, error=None):
    counts = counts or {}
    conn.execute(
        "INSERT INTO timetable_syncs (timestamp, date, status, added, changed, cancelled, restored, skipped, error) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (now.isoformat(timespec="seconds"), day.isoformat(), status,
         counts.get("added", 0), counts.get("changed", 0), counts.get("cancelled", 0), counts.get("restored", 0),
         json.dumps(skipped, ensure_ascii=False) if skipped else None, error),
    )


def _last(conn, status=None):
    sql = "SELECT * FROM timetable_syncs"
    params = ()
    if status:
        sql += " WHERE status = ?"
        params = (status,)
    return conn.execute(sql + " ORDER BY id DESC LIMIT 1", params).fetchone()  # הניסיון האחרון שנרשם


def _fail(conn, now, day, error):
    """BR-19a: לא נוגעים בשיעורים. התראה רק בפעם הראשונה של התקלה."""
    previous = _last(conn)
    _record(conn, now, day, "failed", error=error)
    if previous is None or previous["status"] == "ok":
        last_ok = _last(conn, "ok")
        version = (f"הגרסה שהתקבלה ב-{_local(last_ok['timestamp']):%d.%m %H:%M}"
                   if last_ok else "השיעורים שכבר במערכת")
        create_alert(conn, ALERT_TYPE,
                     f"מערכת השעות לא זמינה ({error}). ממשיכים לפי {version}.",
                     [CARETAKER], timestamp=now.isoformat(timespec="seconds"))
    return {"status": "failed", "error": error}


def _local(moment):
    """זמן בלי אזור זמן, כמו בשאר המערכת (קריאה עם "+02:00" לא תפיל את החישוב)."""
    if isinstance(moment, str):
        moment = datetime.fromisoformat(moment)
    return moment.replace(tzinfo=None)


def sync_timetable(conn, now, source=None):
    """מקבלת את השיעורים של היום (לפי now) ומעדכנת את טבלת lessons. מחזירה סיכום."""
    now = _local(now)
    source = source or default_source()
    day = now.date()
    if source is None:
        return {"status": "not_configured"}

    try:
        rows = source(day)
        if not isinstance(rows, list):
            raise TimetableUnavailable("המקור לא החזיר רשימת שיעורים")
    except TimetableUnavailable as e:
        return _fail(conn, now, day, str(e))
    except Exception as e:  # כל תקלה במקור: ממשיכים לפי הגרסה האחרונה
        return _fail(conn, now, day, f"תקלה במקור: {e}")

    conn.execute("SAVEPOINT timetable_sync")
    try:
        result = _apply(conn, now, day, rows, getattr(source, "rooms", None))
    except Exception as e:  # באג או נתון מוזר: לא משאירים חצי עדכון, ממשיכים לפי הגרסה האחרונה
        conn.execute("ROLLBACK TO timetable_sync")
        conn.execute("RELEASE timetable_sync")
        error = str(e) if isinstance(e, TimetableUnavailable) else f"שגיאה בעיבוד מערכת השעות: {e}"
        return _fail(conn, now, day, error)
    conn.execute("RELEASE timetable_sync")
    return result


def _apply(conn, now, day, rows, scope=None):
    """scope: החדרים שהמקור אחראי עליהם (למשל רק חדרי המחשבים). None = כל החדרים.
    שיעורים של חדרים מחוץ ל-scope לא נקלטים ולא מתבטלים."""
    day_text = day.isoformat()
    rooms = {r["id"] for r in conn.execute("SELECT id FROM rooms")}
    if scope is not None:
        rooms &= set(scope)
    incoming, skipped, keep = {}, [], set()
    for row in rows:
        if isinstance(row, dict) and row.get("date") not in (None, day_text):
            continue  # שיעור של יום אחר
        lesson, reason = _clean(row, rooms)
        if lesson is None:
            skipped.append({"row": _describe(row), "reason": reason})
            key = _key_of(row, rooms)
            if key:
                keep.add(key)  # שורה פגומה של שיעור קיים: לא מבטלים אותו
            continue
        key = (lesson["room_id"], lesson["start_time"])
        if key in incoming:
            skipped.append({"row": _describe(row), "reason": "שיעור כפול באותו חדר ובאותה שעה"})
            continue
        incoming[key] = lesson

    existing = {
        (r["room_id"], r["start_time"]): r
        for r in conn.execute("SELECT * FROM lessons WHERE date = ?", (day_text,))
        if r["room_id"] in rooms
    }
    if not incoming and any(not r["is_cancelled"] for r in existing.values()):
        if skipped:
            reasons = ", ".join(sorted({s["reason"] for s in skipped})[:3])
            raise TimetableUnavailable(f"אף שיעור לא נקלט ({reasons})")
        raise TimetableUnavailable("התקבלה מערכת ריקה ליום שיש בו שיעורים")

    counts = {"added": 0, "changed": 0, "cancelled": 0, "restored": 0}
    for key, new in incoming.items():
        old = existing.get(key)
        if old is None:
            conn.execute(
                "INSERT INTO lessons (room_id, date, start_time, end_time, subject, is_cancelled) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (new["room_id"], day_text, new["start_time"], new["end_time"], new["subject"], new["is_cancelled"]),
            )
            counts["cancelled" if new["is_cancelled"] else "added"] += 1
            continue
        if old["is_cancelled"] != new["is_cancelled"]:
            counts["cancelled" if new["is_cancelled"] else "restored"] += 1
        elif (old["end_time"], old["subject"]) != (new["end_time"], new["subject"]):
            counts["changed"] += 1
        else:
            continue
        conn.execute(
            "UPDATE lessons SET end_time = ?, subject = ?, is_cancelled = ? WHERE id = ?",
            (new["end_time"], new["subject"], new["is_cancelled"], old["id"]),
        )

    for key, old in existing.items():  # נעלם מהמקור = בוטל
        if key not in incoming and key not in keep and not old["is_cancelled"]:
            conn.execute("UPDATE lessons SET is_cancelled = 1 WHERE id = ?", (old["id"],))
            counts["cancelled"] += 1

    _record(conn, now, day, "ok", counts, skipped)
    return {"status": "ok", **counts, "skipped": skipped}


def is_due(conn, now):
    """צריך לבדוק עכשיו? בפעם הראשונה ביום (הבוקר), ואז כל SYNC_EVERY_MIN דקות.
    גם כשהשעון "חזר אחורה" ביותר מ-15 דקות (סימולטור אחרי "לקבל עכשיו" בשעה אמיתית), בודקים."""
    last = _last(conn)
    if last is None:
        return True
    last_time = _local(last["timestamp"])
    return last_time.date() != now.date() or abs(now - last_time) >= timedelta(minutes=SYNC_EVERY_MIN)


def run_timetable_sync(conn, timestamp, source=None):
    """נקרא בכל קריאת חיישנים. מחזיר את הסיכום כשהייתה בדיקה, אחרת None."""
    source = source or default_source()
    if source is None:
        return None
    try:
        now = _local(timestamp)
        if not is_due(conn, now):
            return None
        return sync_timetable(conn, now, source)
    except Exception as e:  # תקלה כאן לא תפיל את שמירת קריאת החיישנים (למשל מסד ישן בלי הטבלה)
        return {"status": "failed", "error": f"שגיאה בבדיקת מערכת השעות: {e}"}


def timetable_status(conn):
    """למסך: האם יש מקור, הבדיקה האחרונה והקבלה האחרונה שהצליחה."""
    def out(row):
        if row is None:
            return None
        data = dict(row)
        data["skipped"] = json.loads(data["skipped"]) if data["skipped"] else []
        return data

    return {
        "configured": default_source() is not None,
        "sync_every_min": SYNC_EVERY_MIN,
        "last_attempt": out(_last(conn)),
        "last_success": out(_last(conn, "ok")),
    }
