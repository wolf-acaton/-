"""רשימת תקלות וסטטוסים (אישיו #19, FR-19, FR-20, BR-19).

כל שינוי בתקלה עובר דרך הפונקציות כאן, ולא ב-UPDATE ישיר, כדי ש:
- רק מעברי סטטוס מותרים יתבצעו,
- כל מעבר יישמר בהיסטוריה עם תאריך, מי עשה אותו ולמה,
- המצב של המזגן (תקין / חשד / תקול) יתעדכן יחד עם התקלה.

הסטטוסים: suspect (חשד) → open (פתוחה) → in_progress (בטיפול) → fixed_testing (תוקן ובבדיקה) → closed (נסגרה).

יצירת תקלה מקוד אחר בשרת (זיהוי אוטומטי #32, אב הבית #26, תקלת חיישן #33):

    from db.database import connect
    from faults import create_fault

    with connect() as conn:
        create_fault(conn, kind="ac", source="auto", ac_id="101-A",
                     description="פועל 20 דקות בלי ירידה בטמפרטורה")

כשכל המזגנים בחדר נהיים "תקול" (שניים מתוך שניים), נשלחת לבד התראה דחופה לאב הבית ולמזכירת השנתון,
כדי שתוכל להעביר את הכיתה לחדר אחר (#46, FR-32). במפת הקומות החדר כבר אדום (#18).

מעבר סטטוס (מהממשק דרך api/faults.py, או מהמערכת ב-#45):

    from faults import apply_action
    apply_action(conn, fault_id, "confirm", user=current_user)
    apply_action(conn, fault_id, "fix_failed", note="הטמפרטורה לא ירדה")   # מערכת: בלי user
"""

import json
import math
from datetime import date, datetime, timedelta

from alerts import CARETAKER as ALERT_CARETAKER
from alerts import GRADE_SECRETARY as ALERT_GRADE_SECRETARY
from alerts import create_alert

SUSPECT = "suspect"
OPEN = "open"
IN_PROGRESS = "in_progress"
FIXED_TESTING = "fixed_testing"
CLOSED = "closed"
STATUSES = (SUSPECT, OPEN, IN_PROGRESS, FIXED_TESTING, CLOSED)
ACTIVE_STATUSES = (SUSPECT, OPEN, IN_PROGRESS, FIXED_TESTING)

STATUS_LABELS = {
    SUSPECT: "חשד",
    OPEN: "פתוחה",
    IN_PROGRESS: "בטיפול",
    FIXED_TESTING: "תוקן ובבדיקה",
    CLOSED: "נסגרה",
}

KINDS = ("ac", "sensor")
SOURCES = ("auto", "caretaker")

MAX_DESCRIPTION = 1000
MAX_NOTE = 500
MAX_SENSOR = 50
MAX_TECHNICIAN = 100

OVERDUE_RULE = "BR-20b"  # אחרי כמה זמן תקלה שלא טופלה מסומנת בכתום ואב הבית מקבל תזכורת
REMINDER_ALERT = "fault_reminder"

FIX_FAILED_NOTE = "התיקון לא הצליח"

ROOM_ALL_FAULTY_ALERT = "room_all_faulty"  # #46, FR-32

# המעברים המותרים. by: מי רשאי לבצע: "caretaker" = אב הבית מהממשק, "system" = המערכת (בלי משתמש).
# close_reason: סיבת הסגירה כשהמעבר סוגר את התקלה.
TRANSITIONS = {
    "confirm":      {"from": (SUSPECT,),            "to": OPEN,          "by": {"caretaker"}},
    "false_alarm":  {"from": (SUSPECT,),            "to": CLOSED,        "by": {"caretaker"},
                     "close_reason": "false_alarm"},
    "start_work":   {"from": (OPEN,),               "to": IN_PROGRESS,   "by": {"caretaker"}},
    # רישום תיקון (#45): אחרי שהטכנאי תיקן
    "mark_fixed":   {"from": (OPEN, IN_PROGRESS),   "to": FIXED_TESTING, "by": {"caretaker", "system"}},
    # הבדיקה בהפעלה הבאה (BR-19, #45)
    "fix_verified": {"from": (FIXED_TESTING,),      "to": CLOSED,        "by": {"caretaker", "system"},
                     "close_reason": "fixed"},
    "fix_failed":   {"from": (FIXED_TESTING,),      "to": OPEN,          "by": {"caretaker", "system"},
                     "reopen": True},
}

# הפעולות שאב הבית יכול לשלוח מהממשק דרך /api/faults/{id}/actions.
# mark_fixed נעשית דרך רישום תיקון (record_repair), ו-fix_verified / fix_failed דרך הבדיקה האוטומטית (#45).
USER_ACTIONS = ("confirm", "false_alarm", "start_work")


class FaultError(ValueError):
    """קלט לא תקין (מזגן לא קיים, תיאור ריק וכו')."""


class FaultNotFound(FaultError):
    pass


class FaultTransitionError(FaultError):
    """מעבר סטטוס שאסור מהסטטוס הנוכחי."""


class FaultPermissionError(FaultError):
    """מי שביקש את המעבר לא רשאי לבצע אותו."""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _clean_text(value, field, max_len, required):
    if value is None:
        if required:
            raise FaultError(f"חסר {field}")
        return None
    if not isinstance(value, str):
        raise FaultError(f"{field} חייב להיות טקסט")
    value = value.strip()
    if not value:
        if required:
            raise FaultError(f"חסר {field}")
        return None
    if len(value) > max_len:
        raise FaultError(f"{field} ארוך מדי (עד {max_len} תווים)")
    return value


def _actor(user):
    """מי מבצע: 'system' כשאין משתמש, אחרת התפקיד של המשתמש."""
    if user is None:
        return "system"
    return user["role"]


def ac_status_from_faults(conn, ac_id):
    """המצב של המזגן לפי התקלות הפעילות שלו (רק תקלות מזגן, לא תקלות חיישן).

    - יש תקלה פתוחה או בטיפול: "faulty" (תקול). המערכת מפעילה רק את המזגן השני (FR-20).
    - יש חשד, או תיקון שמחכה לבדיקה: "suspect". המזגן לא חסום, כדי שהבדיקה בהפעלה הבאה (BR-19) תוכל לרוץ.
    - אין תקלה פעילה: "ok" (תקין).
    """
    rows = conn.execute(
        "SELECT status FROM faults WHERE kind = 'ac' AND ac_id = ? AND status != 'closed'", (ac_id,)
    ).fetchall()
    statuses = {r["status"] for r in rows}
    if statuses & {OPEN, IN_PROGRESS}:
        return "faulty"
    if statuses & {SUSPECT, FIXED_TESTING}:
        return "suspect"
    return "ok"


def room_all_faulty(conn, room_id):
    """True כשבחדר יש מזגנים וכולם "תקול" (כמו הכרטיס האדום במפת הקומות).

    "חשד" לא נחשב: בזמן החשד המזגן השני פועל, ומזגן בחשד עדיין יכול לעבוד.
    """
    rows = conn.execute("SELECT status FROM acs WHERE room_id = ?", (room_id,)).fetchall()
    return bool(rows) and all(r["status"] == "faulty" for r in rows)


def _alert_room_all_faulty(conn, room_id, timestamp):
    tags = [r["tag"] for r in conn.execute(
        "SELECT tag FROM acs WHERE room_id = ? ORDER BY is_main DESC, id", (room_id,))]
    if len(tags) == 1:
        what = f"המזגן היחיד בחדר {room_id} ({tags[0]}) תקול"
    elif len(tags) == 2:
        what = f"שני המזגנים בחדר {room_id} תקולים ({', '.join(tags)})"
    else:
        what = f"כל המזגנים בחדר {room_id} תקולים ({', '.join(tags)})"
    message = f"דחוף: {what}, ואין בחדר מזגן שעובד. כדאי להעביר את הכיתה לחדר אחר עד התיקון."
    return create_alert(conn, ROOM_ALL_FAULTY_ALERT, message, {ALERT_CARETAKER, ALERT_GRADE_SECRETARY},
                        room_id=room_id, timestamp=timestamp, urgent=True)


def refresh_ac_status(conn, ac_id, notify=True, timestamp=None):
    """מעדכנת את המצב של המזגן לפי התקלות שלו ומחזירה אותו.

    אם העדכון הזה הפך את כל המזגנים בחדר ל"תקול", נשלחת התראה דחופה (#46).
    ההתראה נשלחת פעם אחת, ברגע המעבר. חדר שכבר היה כולו תקול לא מקבל אותה שוב,
    אבל אם מזגן תוקן ואחר כך שוב נהיה תקול, זה מעבר חדש ונשלחת התראה חדשה.
    """
    ac = conn.execute("SELECT room_id FROM acs WHERE id = ?", (ac_id,)).fetchone()
    was_all_faulty = ac is not None and room_all_faulty(conn, ac["room_id"])
    status = ac_status_from_faults(conn, ac_id)
    conn.execute("UPDATE acs SET status = ? WHERE id = ?", (status, ac_id))
    if notify and ac is not None and not was_all_faulty and room_all_faulty(conn, ac["room_id"]):
        _alert_room_all_faulty(conn, ac["room_id"], timestamp)
    return status


def _add_history(conn, fault_id, timestamp, from_status, to_status, action, note, user):
    conn.execute(
        "INSERT INTO fault_status_history (fault_id, timestamp, from_status, to_status, action, note, user_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (fault_id, timestamp, from_status, to_status, action, note, user["id"] if user else None),
    )


def _place(kind, ac_id, sensor, room_id):
    if kind == "ac":
        return f"מזגן {ac_id}"
    return f"חיישן {sensor} בחדר {room_id}"


def create_fault(conn, kind, source, description, ac_id=None, room_id=None, sensor=None,
                 status=None, user=None, notify=True, timestamp=None):
    """פותחת תקלה ומחזירה {"id": ..., "created": True/False}.

    kind: "ac" (תקלת מזגן, חייב ac_id) או "sensor" (תקלת חיישן, חייב room_id ו-sensor).
    source: "auto" (זיהוי אוטומטי) או "caretaker" (אב הבית הוסיף, צריך user של אב הבית).
    status: "suspect" או "open". ברירת מחדל: זיהוי אוטומטי נפתח כ"חשד", תקלה של אב הבית כ"פתוחה".

    בזיהוי אוטומטי לא נפתחת תקלה כפולה: אם כבר יש תקלה פעילה מאותו סוג על אותו מזגן (או אותו חיישן),
    מוחזרת התקלה הקיימת עם created=False. כך אפשר לקרוא לפונקציה בכל בדיקה בלי לשכפל.

    notify=True שולחת את ההתראות לפי סעיף 6.5 באפיון, כך שמי שקוראת לפונקציה לא צריכה לשלוח אותן:
    - תקלת מזגן בחשד: אב הבית, ומזכירת השנתון (עדכון לקריאה בלבד).
    - תקלת חיישן: אב הבית בלבד.
    """
    if kind not in KINDS:
        raise FaultError("סוג תקלה לא מוכר")
    if source not in SOURCES:
        raise FaultError("מקור תקלה לא מוכר")
    description = _clean_text(description, "תיאור", MAX_DESCRIPTION, required=True)
    if source == "caretaker":
        if user is None or user["role"] != "caretaker":
            raise FaultPermissionError("רק אב הבית יכול להוסיף תקלה")
    elif user is not None:
        raise FaultError("תקלה מזיהוי אוטומטי נפתחת בלי משתמש")
    if status is None:
        status = SUSPECT if source == "auto" else OPEN
    if status not in (SUSPECT, OPEN):
        raise FaultError("תקלה חדשה נפתחת רק כ'חשד' או כ'פתוחה'")

    if ac_id is not None:
        ac = conn.execute("SELECT id, room_id FROM acs WHERE id = ?", (ac_id,)).fetchone()
        if ac is None:
            raise FaultError(f"המזגן {ac_id} לא קיים")
        if room_id is not None and room_id != ac["room_id"]:
            raise FaultError(f"המזגן {ac_id} לא נמצא בחדר {room_id}")
        room_id = ac["room_id"]
    elif kind == "ac":
        raise FaultError("בתקלת מזגן צריך לבחור מזגן")

    if room_id is None:
        raise FaultError("חסר חדר")
    room = conn.execute("SELECT id, grade_id FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if room is None:
        raise FaultError(f"החדר {room_id} לא קיים")

    if kind == "sensor":
        sensor = _clean_text(sensor, "שם החיישן", MAX_SENSOR, required=True)
    elif sensor is not None:
        raise FaultError("בתקלת מזגן אין שם חיישן")

    if source == "auto":
        if kind == "ac":
            existing = conn.execute(
                "SELECT id FROM faults WHERE kind = 'ac' AND ac_id = ? AND status != 'closed' "
                "ORDER BY id LIMIT 1", (ac_id,)).fetchone()
        else:
            existing = conn.execute(
                "SELECT id FROM faults WHERE kind = 'sensor' AND room_id = ? AND sensor = ? "
                "AND status != 'closed' ORDER BY id LIMIT 1", (room_id, sensor)).fetchone()
        if existing is not None:
            return {"id": existing["id"], "created": False}

    timestamp = timestamp or _now()
    cur = conn.execute(
        "INSERT INTO faults (kind, ac_id, room_id, sensor, source, description, status, opened_by, "
        "opened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (kind, ac_id, room_id, sensor, source, description, status,
         user["id"] if user else None, timestamp, timestamp),
    )
    fault_id = cur.lastrowid
    _add_history(conn, fault_id, timestamp, None, status, "create", None, user)
    if kind == "ac":
        refresh_ac_status(conn, ac_id, notify=notify, timestamp=timestamp)
    second = ""
    if kind == "ac" and status == SUSPECT:
        # המזגן השני ברגע החשד (אישיו #33). import כאן כדי למנוע תלות מעגלית.
        from second_ac import on_suspect
        second = on_suspect(conn, ac_id)

    if notify and source == "auto":
        place = _place(kind, ac_id, sensor, room_id)
        if kind == "ac":
            create_alert(conn, "fault_suspect", f"חשד לתקלה ב{place}: {description}{second}",
                         {ALERT_CARETAKER, ALERT_GRADE_SECRETARY}, room_id=room_id, ac_id=ac_id,
                         timestamp=timestamp)
        else:
            create_alert(conn, "sensor_fault", f"תקלת חיישן: {place}. {description}",
                         {ALERT_CARETAKER}, room_id=room_id, timestamp=timestamp)
    return {"id": fault_id, "created": True}


def allowed_actions(fault, user=None, user_actions_only=True):
    """הפעולות שאפשר לעשות עכשיו על התקלה (בשביל הכפתורים בממשק)."""
    actor = _actor(user)
    names = USER_ACTIONS if user_actions_only else tuple(TRANSITIONS)
    return [
        name for name in names
        if fault["status"] in TRANSITIONS[name]["from"] and actor in TRANSITIONS[name]["by"]
    ]


def apply_action(conn, fault_id, action, user=None, note=None, notify=True, timestamp=None):
    """מבצעת מעבר סטטוס ומחזירה את התקלה אחרי השינוי.

    user=None: המערכת מבצעת (למשל הבדיקה האוטומטית אחרי תיקון). אחרת רק אב הבית.
    זורקת FaultNotFound / FaultPermissionError / FaultTransitionError / FaultError.
    """
    rule = TRANSITIONS.get(action)
    if rule is None:
        raise FaultError("פעולה לא מוכרת")
    if _actor(user) not in rule["by"]:
        raise FaultPermissionError("אין הרשאה לשנות את סטטוס התקלה")
    note = _clean_text(note, "הערה", MAX_NOTE, required=False)

    fault = conn.execute("SELECT * FROM faults WHERE id = ?", (fault_id,)).fetchone()
    if fault is None:
        raise FaultNotFound("התקלה לא נמצאה")
    from_status = fault["status"]
    if from_status not in rule["from"]:
        raise FaultTransitionError(
            f"אי אפשר לבצע את הפעולה כשהתקלה בסטטוס \"{STATUS_LABELS[from_status]}\"")

    to_status = rule["to"]
    timestamp = timestamp or _now()
    close_reason = rule.get("close_reason")
    reopened = 1 if rule.get("reopen") else fault["reopened"]
    if rule.get("reopen") and note is None:
        note = FIX_FAILED_NOTE

    # התנאי על הסטטוס הקודם מונע ששני עדכונים בו-זמנית יעשו שני מעברים מאותו מצב
    cur = conn.execute(
        "UPDATE faults SET status = ?, close_reason = ?, closed_at = ?, reopened = ?, updated_at = ? "
        "WHERE id = ? AND status = ?",
        (to_status, close_reason, timestamp if to_status == CLOSED else None, reopened, timestamp,
         fault_id, from_status),
    )
    if cur.rowcount != 1:
        raise FaultTransitionError("התקלה השתנתה בינתיים, צריך לרענן ולנסות שוב")
    _add_history(conn, fault_id, timestamp, from_status, to_status, action, note, user)
    if fault["kind"] == "ac":
        refresh_ac_status(conn, fault["ac_id"], notify=notify, timestamp=timestamp)
        if action == "confirm":
            # אחרי "מאשר תקלה" פועל רק המזגן השני עד התיקון (אישיו #33)
            from second_ac import on_confirmed
            on_confirmed(conn, fault["ac_id"])
        elif to_status == FIXED_TESTING:
            # אחרי התיקון מפעילים שוב את המזגן המתוקן, כדי שהבדיקה אחרי התיקון (BR-19) תוכל לרוץ
            from second_ac import on_fixed
            on_fixed(conn, fault["ac_id"])

    if notify and to_status == CLOSED:
        place = _place(fault["kind"], fault["ac_id"], fault["sensor"], fault["room_id"])
        why = "התראת שווא" if close_reason == "false_alarm" else "תוקן"
        create_alert(conn, "fault_closed", f"התקלה ב{place} נסגרה ({why})",
                     {ALERT_GRADE_SECRETARY}, room_id=fault["room_id"], ac_id=fault["ac_id"],
                     timestamp=timestamp)
    return get_fault(conn, fault_id)


def record_repair(conn, fault_id, user, work_done, cost=None, technician=None, repair_date=None):
    """אב הבית רושם תיקון, והתקלה עוברת ל"תוקן ובבדיקה". מחזירה את התקלה אחרי השינוי.

    הבדיקה האוטומטית בהפעלה הבאה, שסוגרת או פותחת מחדש את התקלה, נמצאת ב-repair_check.py (#45).
    check_from: השעה של הקריאה האחרונה שהגיעה. הבדיקה מסתכלת רק על קריאות שאחריה.
    """
    if _actor(user) != "caretaker":
        raise FaultPermissionError("רק אב הבית יכול לרשום תיקון")
    work_done = _clean_text(work_done, "תיאור התיקון", MAX_NOTE, required=True)
    technician = _clean_text(technician, "שם הטכנאי", MAX_TECHNICIAN, required=False)
    if cost is not None and (not math.isfinite(cost) or cost < 0):
        raise FaultError("העלות צריכה להיות מספר חיובי או אפס")
    repair_date = repair_date or date.today()
    if repair_date > date.today():
        raise FaultError("תאריך התיקון לא יכול להיות בעתיד")

    from sensor_readings import current_time  # כאן ולא למעלה, כדי לא ליצור import מעגלי

    fault = apply_action(conn, fault_id, "mark_fixed", user=user, note=work_done)
    check_from = current_time(conn).isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO repairs (fault_id, ac_id, work_done, cost, technician, date, check_from) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (fault_id, fault["ac_id"], work_done, cost, technician, repair_date.isoformat(), check_from),
    )
    return fault


def _grade_clause(grade_id):
    """מזכירה רואה רק חדרים של השנתון שלה (בלי חדרי מחשבים). None = בלי הגבלה."""
    if grade_id is None:
        return "", []
    return " AND r.grade_id = ?", [grade_id]


FAULT_COLUMNS = (
    "f.id, f.kind, f.ac_id, f.room_id, f.sensor, f.source, f.description, f.status, f.close_reason, "
    "f.reopened, f.opened_by, f.opened_at, f.updated_at, f.closed_at, r.floor, r.grade_id, a.tag AS ac_tag"
)
FAULT_FROM = "FROM faults f JOIN rooms r ON r.id = f.room_id LEFT JOIN acs a ON a.id = f.ac_id"


def _overdue_before(conn, now=None):
    """הזמנים שתקלה שלא עודכנה מאז נחשבת "לא טופלה" (BR-20): (לחשד, לפתוחה או בטיפול).

    הערכים מהכלל, כדי שאב הבית יוכל לשנות אותם. כשהכלל כבוי שום תקלה לא מסומנת.
    now: הזמן שממנו סופרים (ISO), ברירת מחדל עכשיו.
    """
    rule = conn.execute("SELECT params FROM rules WHERE code = ? AND is_active = 1", (OVERDUE_RULE,)).fetchone()
    if rule is None:
        return "", ""
    params = json.loads(rule["params"])
    now = datetime.fromisoformat(now) if now else datetime.now()

    def before(**delta):
        try:
            return (now - timedelta(**delta)).isoformat(timespec="seconds")
        except OverflowError:  # מספר ענק בכלל = אף פעם
            return ""

    return before(hours=params["suspect_hours"]), before(days=params["open_days"])


def _select_faults(conn, now=None):
    """תחילת השאילתה והפרמטרים שלה. overdue = לא טופלה בזמן, ומסומנת בכתום."""
    sql = (
        f"SELECT {FAULT_COLUMNS}, "
        "((f.status = 'suspect' AND f.updated_at <= ?) "
        f"OR (f.status IN ('open', 'in_progress') AND f.updated_at <= ?)) AS overdue {FAULT_FROM}"
    )
    return sql, list(_overdue_before(conn, now))


def _fault_out(row):
    fault = dict(row)
    fault["overdue"] = bool(fault["overdue"])
    fault["reopened"] = bool(fault["reopened"])
    fault["status_label"] = STATUS_LABELS[fault["status"]]
    return fault


def get_fault(conn, fault_id, grade_id=None):
    """תקלה אחת, או None אם היא לא קיימת (או לא בשנתון של grade_id)."""
    extra, params = _grade_clause(grade_id)
    select, select_params = _select_faults(conn)
    row = conn.execute(f"{select} WHERE f.id = ?{extra}", [*select_params, fault_id, *params]).fetchone()
    return _fault_out(row) if row else None


def get_history(conn, fault_id):
    rows = conn.execute(
        "SELECT h.timestamp, h.from_status, h.to_status, h.action, h.note, h.user_id, u.name AS user_name "
        "FROM fault_status_history h LEFT JOIN users u ON u.id = h.user_id "
        "WHERE h.fault_id = ? ORDER BY h.id", (fault_id,)).fetchall()
    return [dict(r) for r in rows]


def list_faults(conn, grade_id=None, status=None, kind=None, room_id=None, ac_id=None,
                include_closed=False, limit=200):
    """רשימת התקלות: קודם אלה שלא טופלו בזמן (overdue), ואחר כך לפי סדר הטיפול
    (חשד, פתוחה, בטיפול, בבדיקה), ובכל סטטוס מהחדשה לישנה."""
    sql, params = _select_faults(conn)
    sql += " WHERE 1 = 1"
    extra, extra_params = _grade_clause(grade_id)
    sql += extra
    params += extra_params
    if status is not None:
        if status not in STATUSES:
            raise FaultError("סטטוס לא מוכר")
        sql += " AND f.status = ?"
        params.append(status)
    elif not include_closed:
        sql += " AND f.status != 'closed'"
    if kind is not None:
        if kind not in KINDS:
            raise FaultError("סוג תקלה לא מוכר")
        sql += " AND f.kind = ?"
        params.append(kind)
    if room_id is not None:
        sql += " AND f.room_id = ?"
        params.append(room_id)
    if ac_id is not None:
        sql += " AND f.ac_id = ?"
        params.append(ac_id)
    order = " ".join(f"WHEN '{s}' THEN {i}" for i, s in enumerate(STATUSES))  # קבועים מהקוד, לא קלט
    sql += f" ORDER BY overdue DESC, CASE f.status {order} END, f.updated_at DESC, f.id DESC LIMIT ?"
    params.append(limit)
    return [_fault_out(r) for r in conn.execute(sql, params)]


def _reminder_message(fault):
    place = _place(fault["kind"], fault["ac_id"], fault["sensor"], fault["room_id"])
    return f"תזכורת: התקלה ב{place} ({STATUS_LABELS[fault['status']]}) לא טופלה בזמן (תקלה {fault['id']})"


def send_overdue_reminders(conn, now=None):
    """תזכורת לאב הבית על כל תקלה שלא טופלה בזמן (BR-20b). מחזירה את מספרי התקלות שקיבלו תזכורת.

    רצה בכל קריאת חיישנים, לפי השעון של השרת (כמו הסימון בכתום). כל תקלה מקבלת תזכורת אחת,
    עד שהיא מתעדכנת: אחרי שינוי סטטוס, אם היא שוב לא מטופלת בזמן, נשלחת תזכורת חדשה.
    now: לבדיקות בלבד (ISO).
    """
    now = now or _now()
    select, params = _select_faults(conn, now)
    reminded = []
    for fault in conn.execute(f"{select} WHERE overdue", params).fetchall():
        message = _reminder_message(fault)
        already_sent = conn.execute(
            "SELECT 1 FROM alerts WHERE type = ? AND message = ? AND timestamp >= ?",
            (REMINDER_ALERT, message, fault["updated_at"])).fetchone()
        if already_sent:
            continue
        # בתקלת מזגן החדר נגזר מהמזגן, כדי שמזגן שהועבר חדר לא יכשיל את ההתראה
        room_id = None if fault["ac_id"] else fault["room_id"]
        if create_alert(conn, REMINDER_ALERT, message, {ALERT_CARETAKER},
                        room_id=room_id, ac_id=fault["ac_id"], timestamp=now):
            reminded.append(fault["id"])
    return reminded
