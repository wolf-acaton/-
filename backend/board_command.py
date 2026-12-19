"""פקודה מהלוח עם תוקף (אישיו #40, FR-10, BR-11).

הדלקה או כיבוי מהלוח (המסך, source="dashboard") גוברים על הכללים למשך valid_min דקות
(60 כברירת מחדל, משתנה במסך הכללים ב-BR-11). אחרי זה המערכת חוזרת לכללים.
ההרשאות (אב הבית בכל הבניין, מזכירה רק בחדרי השנתון שלה) ב-api/commands.py.

הפקודה בתוקף כל עוד היא הפעולה האחרונה ביומן של המזגן. פעולה אחרת אחריה מסיימת אותה:
שינוי בשלט (BR-17), כיבוי הלילה (BR-12), או פקודה שלא בוצעה (היומן חוזר למצב האמיתי).
כש-BR-11 כבוי במסך, לפקודה מהלוח אין תוקף, והכללים חלים מיד.

שימוש מ"המוח" (מנוע הכללים): לפני פעולה אוטומטית על מזגן בודקים

    from board_command import rules_may_act

    if rules_may_act(conn, "101-A"):
        send_command(conn, "101-A", "off", "החדר ריק 15 דקות", source="auto", rule_code="BR-06")

הכללים שבודקים: חדר ריק וחזרה לחדר (BR-06, BR-07), קירור מראש (BR-01 עד BR-03), הפסקות (BR-08),
הגנה על חדרי מחשבים (BR-10). כיבוי הלילה (BR-12) לא בודק: הוא גובר על פקודה מהלוח.

"נבדקת שוב": אחרי כל קריאת חיישנים, recheck_expired בודקת מזגנים שהודלקו מהלוח ושהתוקף שלהם נגמר.
אם אין שיעור בחדר, החדר ריק והמזגן עדיין דולק, נשלחת התראת board_command_expired (עם הכפתורים
"לכבות עכשיו" / "להשאיר פועל", בלי ספירה לאחור) לאב הבית ולמזכירת השנתון. פעם אחת לכל פקודה.
בזמן שיעור BR-06 מטפל בחדר, וסופר את הזמן שהחדר ריק מסוף התוקף (board_command_ended).
"""

from datetime import datetime, timedelta

from alerts import BOARD_COMMAND_EXPIRED, CARETAKER, GRADE_SECRETARY, create_alert
from api.settings import read_rule
from sensor_readings import current_time

RULE = "BR-11"
ACTIONS = {"on", "off"}  # התוקף חל על הדלקה וכיבוי


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def valid_minutes(conn):
    """כמה דקות פקודה מהלוח בתוקף. 0 כש-BR-11 כבוי במסך."""
    rule = read_rule(conn, RULE)
    if not rule["is_active"]:
        return 0
    return rule["params"]["valid_min"]


def _last_decision(conn, ac_id):
    return conn.execute(
        "SELECT * FROM decisions WHERE ac_id = ? ORDER BY timestamp DESC, id DESC LIMIT 1", (ac_id,)
    ).fetchone()


def _board_command(conn, ac_id, minutes):
    """הפקודה מהלוח שהיא הפעולה האחרונה ביומן של המזגן, עם זמן הסיום שלה. None אם אין."""
    last = _last_decision(conn, ac_id)
    if last is None or last["source"] != "dashboard" or last["action"] not in ACTIONS:
        return None
    if last["rule_code"] is not None:
        return None  # "לכבות עכשיו" מהתראת חדר ריק (rule_code=BR-06) הוא לא פקודה מהלוח עם תוקף
    until = datetime.fromisoformat(last["timestamp"]) + timedelta(minutes=minutes)
    return {"action": last["action"], "since": last["timestamp"], "until": _iso(until),
            "user_id": last["user_id"]}


def active_board_command(conn, ac_id, now=None, minutes=None):
    """הפקודה מהלוח שעדיין בתוקף למזגן, או None.

    מחזירה {"action": "on"/"off", "since": ..., "until": ..., "user_id": ...}.
    now: השעה של המערכת (datetime). ברירת המחדל: הקריאה האחרונה של החיישנים.
    minutes: התוקף בדקות, כשכבר קראו אותו (valid_minutes). אחרת נקרא מ-BR-11.
    """
    now = now or current_time(conn)
    if minutes is None:
        minutes = valid_minutes(conn)
    command = _board_command(conn, ac_id, minutes)
    if command is None or _iso(now) >= command["until"]:
        return None
    return command


def rules_may_act(conn, ac_id, now=None):
    """האם הכללים יכולים לפעול על המזגן עכשיו (אין פקודה מהלוח בתוקף)."""
    return active_board_command(conn, ac_id, now) is None


def board_command_ended(conn, ac_ids, now):
    """מתי נגמר התוקף של ההדלקה מהלוח שנגמרה אחרונה במזגנים האלה (datetime), או None.

    נחשבת רק הדלקה שהיא עדיין הפעולה האחרונה ביומן של המזגן, כלומר אף כלל לא פעל עליו מאז.
    כיבוי מהלוח שנגמר לא מתחיל את הספירה מחדש: אין מה לכבות.
    """
    minutes = valid_minutes(conn)
    ends = []
    for ac_id in ac_ids:
        command = _board_command(conn, ac_id, minutes)
        if command is not None and command["action"] == "on" and _iso(now) >= command["until"]:
            ends.append(datetime.fromisoformat(command["until"]))
    return max(ends, default=None)


def _already_rechecked(conn, room_id, until):
    return conn.execute(
        "SELECT 1 FROM alerts WHERE type = ? AND room_id = ? AND timestamp >= ? LIMIT 1",
        (BOARD_COMMAND_EXPIRED, room_id, until),
    ).fetchone() is not None


def recheck_expired(conn, room_id, timestamp):
    """בדיקה חוזרת של הדלקה מהלוח שהתוקף שלה נגמר (נקראת אחרי כל קריאת חיישנים).

    חדר ריק ומזגן שעדיין דולק: התראת "חדר ריק" לאב הבית ולמזכירת השנתון.
    בזמן שיעור לא בודקים: BR-06 (empty_room.py) מטפל בחדר.
    חדר בלי נתון נוכחות לא נבדק (BR-18a: לא מכבים כשחיישן הנוכחות לא שולח).
    מחזירה את המזגנים שנשלחה עליהם התראה.
    """
    from empty_room import current_lesson  # שני המודולים האלה משתמשים במודול הזה
    from room_state import room_state

    now = datetime.fromisoformat(str(timestamp))
    stamp = _iso(now)
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if room is None or current_lesson(conn, room_id, now) is not None:
        return []
    state = room_state(conn, room, now)
    if state["presence"] is not False:
        return []

    minutes = valid_minutes(conn)
    expired = []
    for ac in state["acs"]:
        if not ac["running"]:
            continue
        command = _board_command(conn, ac["id"], minutes)
        if command is None or command["action"] != "on" or stamp < command["until"]:
            continue
        if not _already_rechecked(conn, room_id, command["until"]):
            expired.append(ac["id"])
    if not expired:
        return []

    acs_text = f"המזגן {expired[0]} עדיין דולק" if len(expired) == 1 else \
        f"המזגנים {', '.join(expired)} עדיין דולקים"
    create_alert(
        conn, BOARD_COMMAND_EXPIRED,
        f"חדר {room_id} ריק, ו{acs_text}: התוקף של ההדלקה מהלוח ({minutes} דקות) נגמר",
        [CARETAKER, GRADE_SECRETARY], room_id=room_id, timestamp=stamp,
    )
    return expired
