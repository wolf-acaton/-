"""חיישן נוכחות לא שולח נתונים (אישיו #30, FR-33 חלק א', BR-18a).

כשחיישן הנוכחות לא שולח נתונים, המערכת לא מכבה מזגנים בחדר, ושולחת התראה לאב הבית.

1. לא מכבים: כל כלל שמכבה בגלל חדר ריק בודק את הנוכחות, ובלי נתון הוא לא עושה כלום:
   חדר ריק בשיעור (BR-06, empty_room.py), הפסקות וסוף היום (BR-08, breaks.py),
   ומזגן שהודלק בשלט (BR-17 / BR-13, remote_control.py). הבדיקות של האישיו הזאת מוודאות את זה.
   (כיבוי הלילה, BR-12, לא תלוי בנוכחות ונשאר.)
2. התראה לאב הבית, sensor_fault_after_min (15) דקות אחרי הנתון האחרון מהחיישן (הערך והספירה כמו ב-BR-18b):
   - כש"תקלת חיישן" (BR-18b, sensor_health.py, אישיו #41) פעילה, היא פותחת תקלה עם התראה לאב הבית,
     ובתיאור שלה כתוב שהמערכת לא מכבה מזגנים בחדר. לא שולחים התראה שנייה על אותו דבר.
   - כש-BR-18b כבויה במסך הכללים, ההתראה נשלחת מכאן (פעם אחת לכל פעם שהחיישן משתתק).

כש-BR-18a כבוי במסך הכללים לא נשלחת ההתראה מכאן. גם אז לא מכבים בלי נתון: עדיף מזגן דולק
מכיבוי של כיתה מלאה.
"""

from datetime import datetime

from alerts import CARETAKER, create_alert
from api.settings import read_rule

RULE = "BR-18a"
SENSOR_RULE = "BR-18b"
ALERT = "presence_sensor_silent"
DEFAULT_AFTER_MIN = 15
NO_AUTO_OFF_NOTE = "עד שהחיישן יחזור, המערכת לא מכבה מזגנים בחדר הזה (BR-18a)"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _now(timestamp):
    now = datetime.fromisoformat(str(timestamp).replace("Z", ""))
    return now.replace(tzinfo=None) if now.tzinfo is not None else now


def silent_since(conn, room_id, now):
    """ממתי חיישן הנוכחות בחדר שותק, או None אם הקריאה האחרונה כוללת נוכחות.

    כמו ב"תקלת חיישן" (#41): סופרים מהנתון האחרון שהגיע מהחיישן. אם לא הגיע ממנו אף נתון, מהקריאה הראשונה.
    """
    rows = conn.execute(
        "SELECT timestamp, presence FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND timestamp <= ? "
        "ORDER BY timestamp DESC, id DESC",
        (room_id, _iso(now)),
    ).fetchall()
    if not rows or rows[0]["presence"] is not None:
        return None
    since = rows[0]["timestamp"]
    for row in rows:
        since = row["timestamp"]
        if row["presence"] is not None:
            break  # הנתון האחרון שהגיע
    return datetime.fromisoformat(since)


def _after_min(conn):
    rule = read_rule(conn, SENSOR_RULE)
    return rule["params"].get("sensor_fault_after_min", DEFAULT_AFTER_MIN) if rule else DEFAULT_AFTER_MIN


def _sensor_fault_handles_it(conn):
    """"תקלת חיישן" (#41) פעילה: היא פותחת תקלה עם התראה, ואין צורך בעוד התראה."""
    rule = read_rule(conn, SENSOR_RULE)
    return bool(rule and rule["is_active"])


def run_presence_sensor(conn, room_id, timestamp):
    """מריצים אחרי כל קריאה מחדר (אחרי sensor_health). מחזירה [(סוג, חדר)] של מה שנשלח עכשיו."""
    rule = read_rule(conn, RULE)
    if not rule or not rule["is_active"] or _sensor_fault_handles_it(conn):
        return []
    now = _now(timestamp)
    since = silent_since(conn, room_id, now)
    if since is None:
        return []
    minutes = int((now - since).total_seconds() // 60)
    if minutes < _after_min(conn):
        return []
    sent = conn.execute(
        "SELECT 1 FROM alerts WHERE type = ? AND room_id = ? AND timestamp >= ? LIMIT 1",
        (ALERT, room_id, _iso(since)),
    ).fetchone()
    if sent:
        return []
    create_alert(
        conn, ALERT,
        f"חיישן הנוכחות בחדר {room_id} לא שולח נתונים כבר {minutes} דקות. {NO_AUTO_OFF_NOTE}",
        [CARETAKER], room_id=room_id, timestamp=_iso(now),
    )
    return [(ALERT, room_id)]
