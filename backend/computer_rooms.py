"""הגנה על חדרי מחשבים (אישיו #39, FR-12, BR-10).

רץ בכל קריאת חיישנים של חדר מחשבים, בכל שעה: ביום, בלילה ובחופש, כדי שהמחשבים לא ייהרסו מחום.
- הטמפרטורה בחדר הגיעה ל-on_at (ברירת מחדל 30°) ואף מזגן לא פועל: מדליקים מזגן אחד.
- הטמפרטורה ירדה ל-off_at (ברירת מחדל 28°): מכבים את המזגן שהכלל הדליק, אם אין אף אחת בחדר.
  מזגן שהבנות הדליקו בשלט, או שהכלל הדליק ובינתיים נכנסו בנות, לא מכובה.
- בשבת ובחג המערכת סגורה לגמרי (holidays.py): הכלל לא שולח כלום.

איזה מזגן מדליקים: מזגן תקין קודם (ראשי לפני משני), אחר כך מזגן בחשד. מזגן תקול לא מדליקים.
מזגן שהפקודה אליו נכשלה הלילה/היום מדלגים עליו, והכלל מנסה את המזגן הבא.
אין מזגן שאפשר להדליק: התראה אחת לאב הבית.
"""

from datetime import datetime, timedelta

from alerts import CARETAKER, create_alert
from api.settings import read_rule
from commands import send_command
from holidays import system_closed
from room_state import room_state

RULE = "BR-10"
NO_AC_ALERT = "computer_room_hot"
# כמה זמן מחכים לפני שמנסים שוב מזגן אחר (הפקודה עוד בבדיקה)
WAIT_FOR_COMMAND_MIN = 15


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _last_rule_decision(conn, ac_id):
    """הפעולה האחרונה על המזגן (on/off), ואם הכלל הזה עשה אותה."""
    return conn.execute(
        "SELECT action, rule_code, timestamp, would_do FROM decisions "
        "WHERE ac_id = ? AND action IN ('on', 'off') ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()


def _turned_on_by_rule(conn, ac_id):
    last = _last_rule_decision(conn, ac_id)
    return last is not None and last["action"] == "on" and last["rule_code"] == RULE


def _waiting_for_rule_on(conn, ac_ids, now):
    """הכלל כבר הדליק מזגן בחדר בדקות האחרונות (הפקודה עוד בבדיקה, או "הייתי עושה" במעקב בלבד)."""
    since = _iso(now - timedelta(minutes=WAIT_FOR_COMMAND_MIN))
    marks = ",".join("?" * len(ac_ids))
    row = conn.execute(
        f"SELECT 1 FROM decisions WHERE ac_id IN ({marks}) AND rule_code = ? AND action = 'on' "
        "AND timestamp >= ? LIMIT 1",
        (*ac_ids, RULE, since),
    ).fetchone()
    return row is not None


def _failed_recently(conn, ac_id, now):
    row = conn.execute(
        "SELECT 1 FROM commands WHERE ac_id = ? AND action = 'on' AND status = 'failed' AND sent_at >= ? LIMIT 1",
        (ac_id, _iso(now - timedelta(hours=12))),
    ).fetchone()
    return row is not None


def _pick_ac(conn, acs, now):
    order = {"ok": 0, "suspect": 1}
    usable = [a for a in acs if a["status"] in order and not _failed_recently(conn, a["id"], now)]
    usable.sort(key=lambda a: (order[a["status"]], 0 if a["is_main"] else 1, a["id"]))
    return usable[0] if usable else None


def _alerted_since(conn, room_id, since):
    row = conn.execute(
        "SELECT 1 FROM alerts WHERE room_id = ? AND type = ? AND timestamp >= ?", (room_id, NO_AC_ALERT, since)
    ).fetchone()
    return row is not None


def run_computer_room_protection(conn, room_id, timestamp):
    """נקראת אחרי כל קריאת חיישנים. מחזירה את הפקודות שנשלחו: [(ac_id, action), ...]."""
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if room is None or not room["is_computer_room"]:
        return []
    rule = read_rule(conn, RULE)
    if not rule["is_active"]:
        return []
    now = datetime.fromisoformat(str(timestamp)).replace(tzinfo=None)
    if system_closed(conn, now):
        return []

    on_at = rule["params"]["on_at"]
    off_at = min(rule["params"]["off_at"], on_at)   # הגנה מערכים הפוכים
    state = room_state(conn, room, now)
    temp = state["temperature"]
    if temp is None or not state["acs"]:
        return []   # אין טמפרטורה: לא מחליטים (תקלת חיישן מטופלת ב-BR-18)

    running = [a for a in state["acs"] if a["running"]]
    if temp >= on_at:
        if running or _waiting_for_rule_on(conn, [a["id"] for a in state["acs"]], now):
            return []
        ac = _pick_ac(conn, state["acs"], now)
        if ac is None:
            if not _alerted_since(conn, room_id, _iso(now - timedelta(hours=12))):
                create_alert(conn, NO_AC_ALERT,
                             f"חדר המחשבים {room_id} הגיע ל-{temp:.1f}° ואין מזגן תקין להדליק",
                             [CARETAKER], room_id=room_id, timestamp=_iso(now))
            return []
        send_command(conn, ac["id"], "on", f"הגנה על חדר מחשבים: {temp:.1f}°, מ-{on_at}° מדליקים מזגן",
                     "auto", rule_code=RULE)
        return [(ac["id"], "on")]

    if temp <= off_at and state["presence"] is not True:
        actions = []
        for ac in running:
            if _turned_on_by_rule(conn, ac["id"]):
                send_command(conn, ac["id"], "off",
                             f"הגנה על חדר מחשבים: החדר ירד ל-{temp:.1f}°, מכבים", "auto", rule_code=RULE)
                actions.append((ac["id"], "off"))
        return actions
    return []
