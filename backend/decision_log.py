"""יומן החלטות ושעות עבודה (אישיו #7, FR-11).

כל פעולה על מזגן נרשמת ביומן עם: מזגן, פעולה, סיבה כתובה, מקור וזמן.
היומן גם סופר את שעות העבודה של כל מזגן (acs.work_hours ו-acs.hours_since_cleaning),
כולל זמן שהמזגן הודלק בשלט, כי גם שינוי בשלט נרשם ביומן. חלק ב' משתמש בשעות האלה
(תזכורת ניקוי BR-15, המלצה להחליף).

שימוש מקוד אחר בשרת:

    from db.database import connect
    from decision_log import record_decision

    with connect() as conn:
        record_decision(conn, "101-A", "off", "החדר ריק 15 דקות (BR-06)",
                        source="auto", rule_code="BR-06")
"""

from datetime import datetime

# המקורות לפי חלק א' באפיון
SOURCES = {
    "auto": "החלטה אוטומטית",
    "remote": "שינוי בשלט",
    "dashboard": "פקודה מהלוח",
    "system": "מערכת",          # למשל כיבוי לילה או אחרי הפעלה מחדש
}

ACTIONS = {
    "on": "הדלקה",
    "off": "כיבוי",
    "set": "שינוי טמפרטורה או מצב",
    "relay_on": "חיבור הקונטקטור",
    "relay_off": "ניתוק הקונטקטור",
}

# מצב "מעקב בלבד" (אישיו #23): כך מוצגת פעולה שהמערכת הייתה עושה ולא שלחה
WOULD_DO_PREFIX = "הייתי עושה: "

TURNS_ON = {"on"}
TURNS_OFF = {"off", "relay_off"}


class DecisionError(ValueError):
    """נתון לא תקין בבקשה לרשום החלטה."""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _hours_between(start, end):
    seconds = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    return max(seconds, 0) / 3600


def _add_hours(conn, ac_id, hours):
    conn.execute(
        "UPDATE acs SET work_hours = work_hours + ?, hours_since_cleaning = hours_since_cleaning + ? "
        "WHERE id = ?",
        (hours, hours, ac_id),
    )


def _apply_power_change(conn, ac, action, timestamp):
    """שעות עבודה: מדליקים -> מתחילים לספור. מכבים -> מוסיפים את הזמן שעבר."""
    if action in TURNS_ON and not ac["is_on"]:
        conn.execute("UPDATE acs SET is_on = 1, on_since = ? WHERE id = ?", (timestamp, ac["id"]))
    elif action in TURNS_OFF and ac["is_on"]:
        if ac["on_since"]:
            _add_hours(conn, ac["id"], _hours_between(ac["on_since"], timestamp))
        conn.execute("UPDATE acs SET is_on = 0, on_since = NULL WHERE id = ?", (ac["id"],))


def record_decision(conn, ac_id, action, reason, source, rule_code=None, user_id=None,
                    timestamp=None, would_do=False):
    """רושמת פעולה ביומן ומעדכנת את שעות העבודה. מחזירה את מספר השורה ביומן.

    action:   on / off / set / relay_on / relay_off
    source:   auto / remote / dashboard / system
    reason:   חובה, טקסט שמסביר למה (למשל "החדר ריק 15 דקות")
    would_do: מצב "מעקב בלבד": נרשם "הייתי עושה...", והמזגן ושעות העבודה לא משתנים,
              כי שום פקודה לא נשלחה.
    """
    if action not in ACTIONS:
        raise DecisionError(f"פעולה לא מוכרת: {action}. אפשר: {', '.join(ACTIONS)}")
    if source not in SOURCES:
        raise DecisionError(f"מקור לא מוכר: {source}. אפשר: {', '.join(SOURCES)}")
    if not reason or not str(reason).strip():
        raise DecisionError("חובה לכתוב סיבה")
    timestamp = timestamp or _now()
    try:
        datetime.fromisoformat(timestamp)
    except ValueError:
        raise DecisionError(f"זמן לא תקין: {timestamp}") from None

    ac = conn.execute("SELECT id, room_id, is_on, on_since FROM acs WHERE id = ?", (ac_id,)).fetchone()
    if ac is None:
        raise DecisionError(f"אין מזגן כזה: {ac_id}")
    if rule_code is not None:
        if conn.execute("SELECT 1 FROM rules WHERE code = ?", (rule_code,)).fetchone() is None:
            raise DecisionError(f"אין כלל כזה: {rule_code}")

    # ב"הייתי עושה..." שום דבר לא קרה למזגן, אז המצב ושעות העבודה לא משתנים.
    if not would_do:
        _apply_power_change(conn, ac, action, timestamp)

    cur = conn.execute(
        "INSERT INTO decisions (timestamp, ac_id, action, reason, source, rule_code, user_id, would_do) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (timestamp, ac_id, action, str(reason).strip(), source, rule_code, user_id, int(bool(would_do))),
    )
    return cur.lastrowid


def last_on_off(conn, ac_id):
    """הפעולה האחרונה של הדלקה או כיבוי על המזגן ביומן (שורה מ-decisions), או None.

    גם "הייתי עושה..." (would_do) נספרת.
    """
    return conn.execute(
        "SELECT * FROM decisions WHERE ac_id = ? AND action IN ('on', 'off') ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()


def update_work_hours(conn, now=None):
    """מוסיפה שעות למזגנים שדולקים עכשיו, עד הרגע הזה.

    בלי זה, מזגן שדולק כבר שעות יקבל את השעות רק כשיכבה.
    אפשר לקרוא לה כל כמה דקות (למשל כשמגיעות קריאות חיישנים) או לפני שמציגים שעות.
    מחזירה כמה מזגנים עודכנו.
    """
    now = now or _now()
    running = conn.execute("SELECT id, on_since FROM acs WHERE is_on = 1 AND on_since IS NOT NULL").fetchall()
    for ac in running:
        _add_hours(conn, ac["id"], _hours_between(ac["on_since"], now))
        conn.execute("UPDATE acs SET on_since = ? WHERE id = ?", (now, ac["id"]))
    return len(running)


def get_decisions(conn, ac_id=None, room_id=None, source=None, since=None, until=None, limit=100,
                  grade_id=None):
    """היומן, מהחדש לישן. כל הסינונים לא חובה. grade_id: רק חדרים של השנתון (למזכירה)."""
    sql = (
        "SELECT d.id, d.timestamp, d.ac_id, a.room_id, d.action, d.reason, d.source, "
        "d.rule_code, d.user_id, d.would_do, u.name AS user_name "
        "FROM decisions d JOIN acs a ON a.id = d.ac_id JOIN rooms r ON r.id = a.room_id "
        "LEFT JOIN users u ON u.id = d.user_id "
        "WHERE 1 = 1"
    )
    params = []
    for column, value in (("d.ac_id", ac_id), ("a.room_id", room_id), ("d.source", source),
                          ("r.grade_id", grade_id)):
        if value is not None:
            sql += f" AND {column} = ?"
            params.append(value)
    if since is not None:
        sql += " AND d.timestamp >= ?"
        params.append(since)
    if until is not None:
        sql += " AND d.timestamp <= ?"
        params.append(until)
    sql += " ORDER BY d.timestamp DESC, d.id DESC LIMIT ?"
    params.append(int(limit))
    rows = conn.execute(sql, params).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["would_do"] = bool(r["would_do"])
        item["action_text"] = (WOULD_DO_PREFIX if item["would_do"] else "") + ACTIONS[r["action"]]
        item["source_text"] = SOURCES[r["source"]]
        result.append(item)
    return result


def get_work_hours(conn, ac_id=None, now=None, grade_id=None):
    """שעות העבודה של מזגן אחד או של כולם, כולל הזמן של מזגן שדולק עכשיו.
    grade_id: רק מזגנים בחדרים של השנתון (למזכירה)."""
    now = now or _now()
    sql = ("SELECT a.id, a.room_id, a.is_on, a.on_since, a.work_hours, a.hours_since_cleaning "
           "FROM acs a JOIN rooms r ON r.id = a.room_id WHERE 1 = 1")
    params = []
    if ac_id is not None:
        sql += " AND a.id = ?"
        params.append(ac_id)
    if grade_id is not None:
        sql += " AND r.grade_id = ?"
        params.append(grade_id)
    rows = conn.execute(sql + " ORDER BY a.id", params).fetchall()
    if ac_id is not None and not rows:
        raise DecisionError(f"אין מזגן כזה: {ac_id}")
    result = []
    for r in rows:
        running = _hours_between(r["on_since"], now) if r["is_on"] and r["on_since"] else 0.0
        result.append({
            "ac_id": r["id"],
            "room_id": r["room_id"],
            "is_on": bool(r["is_on"]),
            "work_hours": round(r["work_hours"] + running, 2),
            "hours_since_cleaning": round(r["hours_since_cleaning"] + running, 2),
        })
    return result
