"""הגנה על חדרי מחשבים (אישיו #39, FR-12, BR-10).

רץ אחרי כל קריאת חיישנים מחדר, לפי הזמן שלה (כמו כיבוי הלילה של #22):
1. חדר מחשבים ריק שהגיע ל-on_at (30°): מדליקים מזגן אחד. הראשי, ואם הוא תקול – השני.
2. המזגן ש-BR-10 הדליק נכבה כשהחדר ירד ל-off_at (28°), או כששעות הפעילות של הכלל נגמרו.
   מכבים רק אם החדר עדיין ריק: אם בנות נכנסו, המזגן נשאר דולק.

"ריק": חיישן הנוכחות לא מזהה אף אחת, או שאין ממנו נתון (הדלקה מגינה על המחשבים,
ו-BR-18a אוסר רק לכבות בגלל חיישן נוכחות שלא עובד).
שעות הפעילות (active_from עד active_until) נקבעות במסך הכללים. שתי שעות שוות = כל היום.
טווח שבו active_from מאוחר מ-active_until עובר את חצות (למשל 06:00 עד 01:00).
במצב "מעקב בלבד" הכלל רק רושם ביומן "הייתי עושה..." (send_command מטפלת בזה).
פקודה מהלוח בתוקף (BR-11, אישיו #40) חוסמת רק את המזגן שלה: הכלל יכול להדליק את המזגן השני.
"""

from datetime import datetime

from api.settings import read_rule
from board_command import rules_may_act
from commands import send_command
from room_state import room_state

RULE = "BR-10"


def in_active_hours(now, active_from, active_until):
    """האם השעה של now בתוך שעות הפעילות. שעת ההתחלה בפנים, שעת הסיום בחוץ."""
    hhmm = now.strftime("%H:%M")
    if active_from == active_until:
        return True
    if active_from < active_until:
        return active_from <= hhmm < active_until
    return hhmm >= active_from or hhmm < active_until  # עובר את חצות


def turned_on_by_rule(conn, ac_id):
    """האם הפעולה האחרונה של הדלקה או כיבוי על המזגן היא הדלקה של BR-10 (גם "הייתי עושה...")."""
    last = conn.execute(
        "SELECT action, rule_code FROM decisions "
        "WHERE ac_id = ? AND action IN ('on', 'off') ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()
    return last is not None and last["action"] == "on" and last["rule_code"] == RULE


def acs_kept_on(conn):
    """המזגנים ש-BR-10 הדליק ועדיין דולקים לפי היומן. כיבוי הלילה מדלג עליהם.

    "הייתי עושה..." לא משנה את is_on, ולכן לא נחשב. כש-BR-10 כבוי: אף מזגן.
    """
    if not read_rule(conn, RULE)["is_active"]:
        return set()
    on = conn.execute("SELECT id FROM acs WHERE is_on = 1").fetchall()
    return {ac["id"] for ac in on if turned_on_by_rule(conn, ac["id"])}


def _send(conn, ac_id, action, reason):
    send_command(conn, ac_id, action, reason, "auto", rule_code=RULE)
    return (ac_id, action)


def _ac_to_turn_on(acs):
    """המזגן הראשי, ואם הוא תקול – השני. None אם כולם תקולים."""
    working = [ac for ac in acs if ac["status"] != "faulty"]
    working.sort(key=lambda ac: not ac["is_main"])
    return working[0] if working else None


def _turn_on_if_hot(conn, state, free, on_at):
    """free: המזגנים שהכלל יכול לגעת בהם. מזגן דולק כלשהו בחדר (גם מהלוח) מספיק."""
    temp = state["temperature"]
    if temp is None or temp < on_at or any(ac["running"] for ac in state["acs"]):
        return []
    ac = _ac_to_turn_on(free)
    if ac is None:
        return []
    return [_send(conn, ac["id"], "on", f"הגנה על חדר מחשבים: החדר ריק וחם ({temp:g}°)")]


def _off_reason(state, off_at, active):
    """למה לכבות את המזגן ש-BR-10 הדליק, או None אם הוא נשאר דולק."""
    if not active:
        return "הגנה על חדר מחשבים: שעות הפעילות של הכלל נגמרו"
    if state["temperature"] is not None and state["temperature"] <= off_at:
        return f"הגנה על חדר מחשבים: החדר התקרר ({state['temperature']:g}°)"
    return None


def run_computer_room_protection(conn, room_id, timestamp):
    """נקראת אחרי כל קריאת חיישנים. מחזירה את הפקודות שנשלחו: [(ac_id, action), ...]."""
    rule = read_rule(conn, RULE)
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if not rule["is_active"] or not room["is_computer_room"]:
        return []
    state = room_state(conn, room)
    if state["presence"]:
        return []  # יש בנות בחדר: הכלל לא מדליק ולא מכבה
    # פקודה מהלוח בתוקף (BR-11, אישיו #40): לא נוגעים במזגן הזה, רק באחרים
    free = [ac for ac in state["acs"] if rules_may_act(conn, ac["id"])]

    params = rule["params"]
    now = datetime.fromisoformat(str(timestamp)).replace(tzinfo=None)
    active = in_active_hours(now, params["active_from"], params["active_until"])
    ours = [ac for ac in free if turned_on_by_rule(conn, ac["id"])]
    if ours:
        reason = _off_reason(state, params["off_at"], active)
        return [_send(conn, ac["id"], "off", reason) for ac in ours] if reason else []
    if not active:
        return []
    return _turn_on_if_hot(conn, state, free, params["on_at"])
