"""דוח תחזוקה (אישיו #48). המדדים של חלק ב' באפיון (פרק 7, "ניהול תחזוקה").

לאב הבית ולהנהלה, לקריאה בלבד. שום דבר לא נשמר: הדוח מחושב מחדש בכל בקשה.

| מדד | איך מחשבים |
|---|---|
| תקלות שנרשמו | כל התקלות ברשימה (מזגנים וחיישנים) |
| תקלות שהמערכת גילתה לבד | תקלות שהמקור שלהן "זיהוי אוטומטי" |
| זמן ממוצע עד תיקון | מפתיחת התקלה עד שנסגרה כ"תוקן" |
| תיקונים שהצליחו בפעם הראשונה | תקלות שנסגרו כ"תוקן" ולא נפתחו מחדש (#45) |
| מזגנים עם היסטוריית תיקונים | מזגנים שיש להם לפחות תיקון אחד |
| ניקויים שבוצעו בזמן | ניקוי שנעשה לפני שעברו שעות העבודה של BR-15 (300) מהניקוי הקודם |
| המלצות החלפה | המזגנים שמומלץ להחליף (#47) |

"התראת שווא" נספרת בתקלות שנרשמו, אבל לא בזמן התיקון ולא בהצלחת התיקון, כי לא היה מה לתקן.
זמן התיקון והצלחת התיקון מוצגים גם לפי חודש (לפי חודש הסגירה), כי באפיון היעד שלהם הוא
"ירד מחודש לחודש" ו"יעלה מחודש לחודש".
"""

import json
from datetime import datetime

from replacement import replacement_report

CLEANING_RULE = "BR-15"
DEFAULT_CLEANING_HOURS = 300


def _parse(value):
    return datetime.fromisoformat(str(value).replace("Z", "")).replace(tzinfo=None)


def _percent(part, whole):
    return round(100 * part / whole, 1) if whole else None


def _hours_between(start, end):
    return (_parse(end) - _parse(start)).total_seconds() / 3600


def _cleaning_hours(conn):
    row = conn.execute("SELECT params FROM rules WHERE code = ?", (CLEANING_RULE,)).fetchone()
    try:
        value = json.loads(row["params"]).get("every_work_hours") if row else None
    except (TypeError, ValueError, AttributeError):
        value = None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return DEFAULT_CLEANING_HOURS
    return value


# ---------- המדדים ----------

def _faults(conn):
    rows = conn.execute("SELECT kind, source FROM faults").fetchall()
    total = len(rows)
    auto = sum(1 for r in rows if r["source"] == "auto")
    return {
        "total": total,
        "ac": sum(1 for r in rows if r["kind"] == "ac"),
        "sensor": sum(1 for r in rows if r["kind"] == "sensor"),
        "auto": auto,
        "auto_percent": _percent(auto, total),
    }


def _fixed_faults(conn):
    """התקלות שנסגרו כ"תוקן": מתי נפתחו, מתי נסגרו, והאם נפתחו מחדש בדרך."""
    return conn.execute(
        "SELECT opened_at, closed_at, reopened FROM faults "
        "WHERE status = 'closed' AND close_reason = 'fixed' ORDER BY closed_at"
    ).fetchall()


def _repair_summary(rows):
    """זמן ממוצע עד תיקון (בשעות) והצלחה בפעם הראשונה, לקבוצת תקלות שתוקנו."""
    if not rows:
        return {"fixed": 0, "avg_hours": None, "first_time": 0, "first_time_percent": None}
    hours = [_hours_between(r["opened_at"], r["closed_at"]) for r in rows]
    first_time = sum(1 for r in rows if not r["reopened"])
    return {
        "fixed": len(rows),
        "avg_hours": round(sum(hours) / len(hours), 1),
        "first_time": first_time,
        "first_time_percent": _percent(first_time, len(rows)),
    }


def _by_month(rows):
    months = {}
    for row in rows:
        months.setdefault(str(row["closed_at"])[:7], []).append(row)
    return [{"month": month, **_repair_summary(group)} for month, group in sorted(months.items())]


def _acs_with_repairs(conn):
    total = conn.execute("SELECT COUNT(*) FROM acs").fetchone()[0]
    with_history = conn.execute(
        "SELECT COUNT(DISTINCT ac_id) FROM repairs WHERE ac_id IS NOT NULL"
    ).fetchone()[0]
    return {"with_repairs": with_history, "total": total, "percent": _percent(with_history, total)}


def _cleanings(conn):
    """ניקוי בזמן: שעות העבודה מאז הניקוי הקודם של אותו מזגן (או מאז ההתחלה) לא עברו את הסף."""
    limit = _cleaning_hours(conn)
    rows = conn.execute(
        "SELECT ac_id, work_hours_at_cleaning FROM cleanings ORDER BY ac_id, date, id"
    ).fetchall()
    on_time = 0
    previous = {}
    for row in rows:
        since = row["work_hours_at_cleaning"] - previous.get(row["ac_id"], 0)
        if since <= limit:
            on_time += 1
        previous[row["ac_id"]] = row["work_hours_at_cleaning"]
    return {"total": len(rows), "on_time": on_time, "on_time_percent": _percent(on_time, len(rows)),
            "limit_hours": limit}


def _replacements(conn, today):
    report = replacement_report(conn, today)
    return {"count": len(report["items"]), "is_active": report["is_active"],
            "price_missing": report["price_missing"]}


def maintenance_report(conn, today=None):
    """כל המדדים של הדוח. today: בשביל ההמלצות להחלפה (ברירת מחדל: היום)."""
    fixed = _fixed_faults(conn)
    return {
        "faults": _faults(conn),
        "repairs": _repair_summary(fixed),
        "by_month": _by_month(fixed),
        "acs": _acs_with_repairs(conn),
        "cleanings": _cleanings(conn),
        "replacements": _replacements(conn, today),
    }
