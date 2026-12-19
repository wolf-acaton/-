"""הודעה לטכנאי על תקלת מזגן (אישיו #102).

ההודעה נבנית מתבנית קבועה, בלי AI ובלי פרטים שלא קיימים בנתונים: שדה ריק מופיע כ"לא מוזן".
אב הבית עורך ומעתיק אותה בממשק. שום דבר לא נשמר, ההודעה נבנית מחדש בכל בקשה.

    with connect() as conn:
        text = build_message(conn, fault_id)

הבנייה מחולקת לשניים, כדי שאפשר יהיה להחליף את התבנית בקריאה ל-AI בלי לשנות את איסוף הנתונים:
collect_facts אוספת את העובדות מהמסד, ו-render_template הופכת אותן לטקסט.
"""

from datetime import date, datetime

from faults import ACTIVE_STATUSES, SUSPECT, FaultError, FaultNotFound, get_fault, get_history
from replacement import _money, reasons_for

NOT_ENTERED = "לא מוזן"


def can_prepare_message(fault):
    """הודעה לטכנאי אפשרית רק בתקלת מזגן שעדיין פעילה (חשד, פתוחה, בטיפול או בבדיקה)."""
    return fault["kind"] == "ac" and fault["status"] in ACTIVE_STATUSES


def _repair_outcomes(conn, fault_id):
    """לכל תיקון של התקלה, לפי סדר הרישום: (נכשל?, הערת הכישלון).

    כל רישום תיקון (mark_fixed) בהיסטוריה של התקלה מקביל לשורה אחת בטבלת repairs, באותו סדר.
    התוצאה של התיקון היא המעבר שמגיע מיד אחריו: fix_failed = נכשל.
    """
    history = get_history(conn, fault_id)
    outcomes = []
    for index, entry in enumerate(history):
        if entry["action"] == "mark_fixed":
            following = history[index + 1] if index + 1 < len(history) else None
            failed = following is not None and following["action"] == "fix_failed"
            outcomes.append((failed, following["note"] if failed else None))
    return outcomes


def _repairs_of_ac(conn, ac_id):
    """כל התיקונים של המזגן, מהישן לחדש, וליד כל אחד: האם הבדיקה אחריו נכשלה (failed_note)."""
    rows = conn.execute(
        "SELECT id, fault_id, date, work_done, cost, technician FROM repairs "
        "WHERE ac_id = ? ORDER BY id", (ac_id,)).fetchall()  # סדר הרישום, כמו בהיסטוריה
    outcomes = {}  # fault_id -> תוצאות התיקונים שלה
    position = {}  # fault_id -> כמה תיקונים שלה כבר עברנו
    repairs = []
    for row in rows:
        fault_id = row["fault_id"]
        if fault_id not in outcomes:
            outcomes[fault_id] = _repair_outcomes(conn, fault_id)
        index = position.get(fault_id, 0)
        position[fault_id] = index + 1
        failed, note = outcomes[fault_id][index] if index < len(outcomes[fault_id]) else (False, None)
        repairs.append({**dict(row), "failed": failed, "failed_note": note})
    return sorted(repairs, key=lambda r: (r["date"], r["id"]))


def collect_facts(conn, fault_id):
    """כל מה שההודעה צריכה, ורק מה שקיים במסד. זורקת FaultNotFound / FaultError."""
    fault = get_fault(conn, fault_id)
    if fault is None:
        raise FaultNotFound("התקלה לא נמצאה")
    if not can_prepare_message(fault):
        raise FaultError("אפשר להכין הודעה לטכנאי רק לתקלת מזגן שעדיין פעילה")
    ac = conn.execute("SELECT * FROM acs WHERE id = ?", (fault["ac_id"],)).fetchone()
    return {
        "ac": {"tag": ac["tag"], "room_id": ac["room_id"], "floor": fault["floor"],
               "manufacturer": ac["manufacturer"], "model": ac["model"], "year": ac["year"]},
        "fault": {"description": fault["description"], "opened_at": fault["opened_at"],
                  "auto_detected": fault["source"] == "auto", "status": fault["status"],
                  "status_label": fault["status_label"]},
        "repairs": _repairs_of_ac(conn, ac["id"]),
        "replacement_reasons": reasons_for(conn, ac),
    }


def _text(value):
    return NOT_ENTERED if value is None or value == "" else str(value)


def _repair_line(repair):
    day = date.fromisoformat(repair["date"]).strftime("%d.%m.%Y")
    details = []
    if repair["technician"]:
        details.append(f"טכנאי: {repair['technician']}")
    if repair["cost"] is not None:
        details.append(f"עלות: {_money(repair['cost'])} ₪")
    line = f"- {day}: {repair['work_done']}" + (f" ({', '.join(details)})" if details else "")
    if repair["failed"]:
        line += "\n  הבדיקה אחרי התיקון נכשלה והתקלה נפתחה מחדש"
        if repair["failed_note"]:
            line += f": {repair['failed_note']}"
    return line


def render_template(facts):
    """הופכת את העובדות להודעה בעברית, מתבנית קבועה."""
    ac, fault = facts["ac"], facts["fault"]
    opened = datetime.fromisoformat(fault["opened_at"]).strftime("%d.%m.%Y %H:%M")
    detection = "זוהתה אוטומטית על ידי המערכת" if fault["auto_detected"] else "נרשמה על ידי אב הבית"
    status = fault["status_label"] + (" (טרם אושרה)" if fault["status"] == SUSPECT else "")

    lines = [
        "שלום,",
        "אבקש בדיקה וטיפול במזגן שלהלן.",
        "",
        "פרטי המזגן:",
        f"- תג: {ac['tag']}",
        f"- חדר: {ac['room_id']} (קומה {ac['floor']})",
        f"- יצרן: {_text(ac['manufacturer'])}",
        f"- דגם: {_text(ac['model'])}",
        f"- שנה: {_text(ac['year'])}",
        "",
        "התקלה:",
        f"- תסמין: {fault['description']}",
        f"- נפתחה: {opened}",
        f"- איך נמצאה: {detection}",
        f"- סטטוס: {status}",
        "",
        "היסטוריית תיקונים של המזגן:",
        *(_repair_line(r) for r in facts["repairs"]),
    ]
    if not facts["repairs"]:
        lines.append("- אין תיקונים קודמים רשומים")
    if facts["replacement_reasons"]:
        lines += ["", "המלצה: כדאי לשקול החלפה של המזגן.",
                  *(f"- {reason}" for reason in facts["replacement_reasons"])]
    lines += ["", "תודה."]
    return "\n".join(lines)


def build_message(conn, fault_id):
    """ההודעה לטכנאי על התקלה. כאן אפשר יהיה להחליף את render_template בקריאה ל-AI."""
    return render_template(collect_facts(conn, fault_id))
