"""תזכורת ניקוי (אישיו #36, FR-24, BR-15).

שעות העבודה נספרות ביומן ההחלטות (decision_log.py, אישיו #7), כולל זמן שהמזגן הודלק בשלט:
את השינוי בשלט מזהה חיישן הזרם (commands.detect_remote_changes), והוא נרשם ביומן.

- מזגן שהגיע לסף (BR-15, ברירת מחדל 300 שעות מאז הניקוי האחרון) נכנס לרשימת "לניקוי",
  מהדחוף ביותר (הכי הרבה שעות) לפחות דחוף.
- על כל מזגן נשלחת התראה אחת לאב הבית. ההתראה הבאה רק אחרי הניקוי הבא והגעה לסף שוב.
- "נוקה": המונה מתאפס, והניקוי נשמר בטבלה cleanings (תאריך, שעות העבודה בזמן הניקוי, מי רשם).

שימוש מקוד אחר בשרת:

    from cleaning import check_cleaning, cleaning_list, mark_cleaned

    with connect() as conn:
        check_cleaning(conn, "2026-12-17T09:05:00", "101")   # נקרא בכל קליטת חיישנים, לחדר ששלח
        cleaning_list(conn)                           # הרשימה לממשק
"""

import json
from datetime import date, datetime

from alerts import CARETAKER, create_alert
from decision_log import get_work_hours
from sensor_readings import current_time

RULE = "BR-15"
DEFAULT_HOURS = 300
ALERT_TYPE = "cleaning_due"

# אילו מזגנים כבר קיבלו התראה מאז הניקוי האחרון. לא בטבלת alerts, כי שם התראות נמחקות אחרי 30 יום.
# CREATE TABLE IF NOT EXISTS: גם מסד נתונים ישן (שנוצר לפני האישיו) ממשיך לעבוד בלי seed מחדש.
_TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS cleaning_alerts ("
    " ac_id TEXT PRIMARY KEY REFERENCES acs(id),"
    " alerted_at TEXT NOT NULL)"
)


class CleaningError(ValueError):
    """נתון לא תקין ברישום ניקוי."""


class AcNotFound(CleaningError):
    pass


def _ensure_table(conn):
    conn.execute(_TABLE_SQL)


def _now(conn, now=None):
    """השעה של המערכת: הקריאה האחרונה מהחיישנים (השעון של הסימולטור), ואם אין – השעה במחשב."""
    if now is None:
        now = current_time(conn)
    if isinstance(now, datetime):
        now = now.isoformat(timespec="seconds")
    return now


def get_rule(conn):
    """הסף והאם הכלל פעיל. אב הבית משנה אותם במסך "כללים והגדרות"."""
    row = conn.execute("SELECT params, is_active FROM rules WHERE code = ?", (RULE,)).fetchone()
    if row is None:
        return {"every_work_hours": DEFAULT_HOURS, "is_active": True}
    try:
        hours = float(json.loads(row["params"] or "{}").get("every_work_hours", DEFAULT_HOURS))
    except (ValueError, TypeError, AttributeError):
        hours = DEFAULT_HOURS
    if hours <= 0:
        hours = DEFAULT_HOURS
    return {"every_work_hours": hours, "is_active": bool(row["is_active"])}


def _due(conn, threshold, now, grade_id=None):
    hours = get_work_hours(conn, now=now, grade_id=grade_id)
    return [h for h in hours if h["hours_since_cleaning"] >= threshold]


def cleaning_list(conn, now=None, grade_id=None):
    """רשימת "לניקוי": כל המזגנים שהגיעו לסף, מהדחוף ביותר. grade_id: רק השנתון (למזכירה)."""
    _ensure_table(conn)
    now = _now(conn, now)
    rule = get_rule(conn)
    result = {"every_work_hours": rule["every_work_hours"], "is_active": rule["is_active"], "acs": []}
    if not rule["is_active"]:
        return result

    threshold = rule["every_work_hours"]
    due = _due(conn, threshold, now, grade_id)
    if not due:
        return result
    ids = [h["ac_id"] for h in due]
    marks = ",".join("?" * len(ids))
    details = {
        r["id"]: r
        for r in conn.execute(
            f"SELECT a.id, a.tag, a.position_in_room, r.floor, "
            f"(SELECT MAX(c.date) FROM cleanings c WHERE c.ac_id = a.id) AS last_cleaning, "
            f"(SELECT ca.alerted_at FROM cleaning_alerts ca WHERE ca.ac_id = a.id) AS alerted_at "
            f"FROM acs a JOIN rooms r ON r.id = a.room_id WHERE a.id IN ({marks})",
            ids,
        )
    }
    for h in due:
        d = details[h["ac_id"]]
        result["acs"].append({
            "ac_id": h["ac_id"],
            "tag": d["tag"],
            "room_id": h["room_id"],
            "floor": d["floor"],
            "position_in_room": d["position_in_room"],
            "is_on": h["is_on"],
            "hours_since_cleaning": h["hours_since_cleaning"],
            "work_hours": h["work_hours"],
            "over_by": round(h["hours_since_cleaning"] - threshold, 2),
            "last_cleaning": d["last_cleaning"],
            "alerted_at": d["alerted_at"],
        })
    # הדחוף ביותר למעלה: הכי הרבה שעות מאז הניקוי
    result["acs"].sort(key=lambda a: (-a["hours_since_cleaning"], a["ac_id"]))
    return result


def check_cleaning(conn, now=None, room_id=None):
    """שולחת התראה לאב הבית על כל מזגן שהגיע לסף ועוד לא קיבל התראה. מחזירה את המזגנים שקיבלו.

    room_id: רק המזגנים של החדר (בקליטת חיישנים בודקים את החדר ששלח). בלי room_id: כל המזגנים.
    """
    _ensure_table(conn)
    now = _now(conn, now)
    rule = get_rule(conn)
    if not rule["is_active"]:
        return []
    threshold = rule["every_work_hours"]
    alerted = {r["ac_id"] for r in conn.execute("SELECT ac_id FROM cleaning_alerts")}
    sent = []
    for h in _due(conn, threshold, now):
        if h["ac_id"] in alerted or (room_id is not None and h["room_id"] != room_id):
            continue
        tag = conn.execute("SELECT tag FROM acs WHERE id = ?", (h["ac_id"],)).fetchone()["tag"]
        message = (f"הגיע זמן ניקוי: המזגן {tag} בחדר {h['room_id']} עבד "
                   f"{h['hours_since_cleaning']:.0f} שעות מאז הניקוי האחרון (הסף: {threshold:g})")
        create_alert(conn, ALERT_TYPE, message, {CARETAKER}, ac_id=h["ac_id"], timestamp=now)
        conn.execute("INSERT INTO cleaning_alerts (ac_id, alerted_at) VALUES (?, ?)", (h["ac_id"], now))
        sent.append(h["ac_id"])
    return sent


def _parse_date(value, now):
    if value is None or str(value).strip() == "":
        return datetime.fromisoformat(now).date().isoformat()
    try:
        day = date.fromisoformat(str(value).strip())
    except ValueError:
        raise CleaningError(f"תאריך לא תקין: {value}. צריך YYYY-MM-DD") from None
    if day > max(date.today(), datetime.fromisoformat(now).date()):
        raise CleaningError("אי אפשר לרשום ניקוי בתאריך עתידי")
    return day.isoformat()


def mark_cleaned(conn, ac_id, user_id=None, day=None, now=None):
    """"נוקה": שומרת את הניקוי בהיסטוריה ומאפסת את המונה. מחזירה את הניקוי שנרשם.

    מזגן שדולק עכשיו: השעות עד הרגע הזה נכנסות ל-work_hours, והספירה מאז הניקוי מתחילה מעכשיו.
    """
    _ensure_table(conn)
    now = _now(conn, now)
    ac = conn.execute(
        "SELECT id, tag, is_on, on_since, work_hours FROM acs WHERE id = ?", (ac_id,)
    ).fetchone()
    if ac is None:
        raise AcNotFound("המזגן לא נמצא")
    day = _parse_date(day, now)

    work_hours = ac["work_hours"]
    if ac["is_on"] and ac["on_since"] and ac["on_since"] < now:
        running = (datetime.fromisoformat(now) - datetime.fromisoformat(ac["on_since"])).total_seconds() / 3600
        work_hours += running
        conn.execute("UPDATE acs SET work_hours = ?, on_since = ? WHERE id = ?", (work_hours, now, ac_id))
    conn.execute("UPDATE acs SET hours_since_cleaning = 0 WHERE id = ?", (ac_id,))
    cur = conn.execute(
        "INSERT INTO cleanings (ac_id, date, work_hours_at_cleaning, recorded_by) VALUES (?, ?, ?, ?)",
        (ac_id, day, round(work_hours, 2), user_id),
    )
    conn.execute("DELETE FROM cleaning_alerts WHERE ac_id = ?", (ac_id,))
    return {"id": cur.lastrowid, "ac_id": ac_id, "tag": ac["tag"], "date": day,
            "work_hours_at_cleaning": round(work_hours, 2)}
