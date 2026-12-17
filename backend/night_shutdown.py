"""כיבוי לילה (אישיו #22, FR-08, BR-12).

רץ בכל קריאת חיישנים, לפי הזמן שלה (כמו בדיקת הפקודות של #17):
1. בשעת הסגירה: פקודת כיבוי לכל המזגנים, גם בחדרי המחשבים.
2. מזגן שהכיבוי שלו אומת בחיישנים: ניתוק הקונטקטור, חוץ מחדרי המחשבים (כדי ש-BR-10 יוכל להדליק בלילה).
   כיבוי שנכשל: לא מנתקים, ההתראה של #17 מספיקה.
   כיבוי שלא אומת כי אין נתוני חיישן: לא מנתקים, ואחרי sensor_fault_after_min (BR-18b) התראה לאב הבית.
3. בשעת החיבור בבוקר: מחברים את הקונטקטורים שנותקו.
4. באותן דקות אחרי החיבור: מזגן שנדלק מעצמו כשהחשמל חזר (Auto Restart) מכובה.

שעת הסגירה נקראת רק דרך closing_time_for. שעה לפני שעת החיבור היא אחרי חצות של אותו ערב.
הקוד לא בודק את מצב "מעקב בלבד": כיבוי הלילה פועל גם בו, כרשת ביטחון.
כש-BR-12 כבוי במסך אין כיבוי לילה, אבל קונטקטורים שכבר נותקו מחוברים בבוקר.
"""

from datetime import datetime, time, timedelta

from alerts import CARETAKER, create_alert
from api.settings import closing_time_for, read_rule, read_setting
from commands import send_command, sensor_states, transmit_all

RULE = "BR-12"
NO_DATA_ALERT = "night_off_unverified"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _at(day, hhmm):
    return datetime.combine(day, time.fromisoformat(hhmm))


def night_of(conn, day):
    """(תחילת הלילה, סוף הלילה) של הערב בתאריך day."""
    reconnect = read_setting(conn, "night_reconnect_time")
    closing = closing_time_for(conn, day)
    start = _at(day, closing)
    if closing < reconnect:  # אחרי חצות
        start += timedelta(days=1)
    return start, _at(day + timedelta(days=1), reconnect)


def current_night(conn, now):
    """הלילה ש-now בתוכו, או None ביום."""
    for day in (now.date() - timedelta(days=1), now.date()):
        start, end = night_of(conn, day)
        if start <= now < end:
            return start, end
    return None


def _send(conn, ac_id, action, reason, outbox):
    send_command(conn, ac_id, action, reason, "system", rule_code=RULE, outbox=outbox)
    return (ac_id, action)


# ---------- בלילה ----------

def _turn_all_off(conn, night_start, outbox):
    """פעם אחת בלילה: פקודת כיבוי לכל המזגנים."""
    done = conn.execute(
        "SELECT 1 FROM decisions WHERE rule_code = ? AND action = 'off' AND timestamp >= ?",
        (RULE, _iso(night_start)),
    ).fetchone()
    if done:
        return []
    acs = conn.execute("SELECT id FROM acs ORDER BY id").fetchall()
    return [_send(conn, ac["id"], "off", "כיבוי לילה: שעת הסגירה", outbox) for ac in acs]


def _night_off_commands(conn, night_start, status):
    """פקודות הכיבוי של הלילה הזה בסטטוס מסוים, עם פרטי המזגן והחדר."""
    return conn.execute(
        "SELECT c.ac_id, d.timestamp, a.can_remote_power, r.is_computer_room "
        "FROM commands c JOIN decisions d ON d.id = c.decision_id "
        "JOIN acs a ON a.id = c.ac_id JOIN rooms r ON r.id = a.room_id "
        "WHERE d.rule_code = ? AND c.action = 'off' AND c.status = ? AND d.timestamp >= ? "
        "ORDER BY c.ac_id",
        (RULE, status, _iso(night_start)),
    ).fetchall()


def _logged_since(conn, ac_id, action, since):
    """האם נרשמה ביומן פעולה כזאת על המזגן מאז since."""
    row = conn.execute(
        "SELECT 1 FROM decisions WHERE ac_id = ? AND action = ? AND timestamp >= ? AND would_do = 0",
        (ac_id, action, since),
    ).fetchone()
    return row is not None


def _alerted_since(conn, ac_id, since):
    row = conn.execute(
        "SELECT 1 FROM alerts WHERE ac_id = ? AND type = ? AND timestamp >= ?", (ac_id, NO_DATA_ALERT, since)
    ).fetchone()
    return row is not None


def _disconnect_verified(conn, night_start, except_computer_rooms, outbox):
    """מזגן שכבה (אומת בחיישנים) ויש לו קונטקטור: מנתקים. חדרי מחשבים לא, אם הכלל אומר כך."""
    actions = []
    for c in _night_off_commands(conn, night_start, "verified"):
        if not c["can_remote_power"] or (c["is_computer_room"] and except_computer_rooms):
            continue
        if _logged_since(conn, c["ac_id"], "relay_off", _iso(night_start)):
            continue
        actions.append(_send(conn, c["ac_id"], "relay_off", "כיבוי לילה: המזגן כבה, מנתקים את הקונטקטור", outbox))
    return actions


def _alert_no_sensor_data(conn, night_start, now, wait_min):
    """כיבוי שלא אומת אחרי wait_min דקות, כי אין נתוני חיישן: התראה אחת לאב הבית."""
    deadline = _iso(now - timedelta(minutes=wait_min))
    for c in _night_off_commands(conn, night_start, "pending"):
        if c["timestamp"] > deadline or _alerted_since(conn, c["ac_id"], _iso(night_start)):
            continue
        create_alert(
            conn, NO_DATA_ALERT,
            f"כיבוי לילה: אין נתוני חיישן מהמזגן {c['ac_id']} כבר {wait_min} דקות, ולכן לא ידוע אם כבה. "
            "הקונטקטור לא נותק",
            [CARETAKER], ac_id=c["ac_id"], timestamp=_iso(now),
        )


# ---------- בבוקר ----------

def _reconnect(conn, outbox):
    """מחברים כל קונטקטור שהפעולה האחרונה עליו היא ניתוק של כיבוי הלילה."""
    rows = conn.execute(
        "SELECT d.ac_id FROM decisions d JOIN acs a ON a.id = d.ac_id "
        "WHERE d.id = (SELECT MAX(x.id) FROM decisions x "
        "              WHERE x.ac_id = d.ac_id AND x.action IN ('relay_off', 'relay_on') AND x.would_do = 0) "
        "AND d.action = 'relay_off' AND d.rule_code = ? AND a.can_remote_power ORDER BY d.ac_id",
        (RULE,),
    ).fetchall()
    return [_send(conn, r["ac_id"], "relay_on", "כיבוי לילה: בוקר, מחברים את הקונטקטור", outbox) for r in rows]


def _turn_off_auto_restarted(conn, now, wait_min, outbox):
    """בדקות שאחרי החיבור: מזגן שהחיישנים מראים שנדלק מעצמו – מכבים."""
    rows = conn.execute(
        "SELECT ac_id, timestamp FROM decisions "
        "WHERE rule_code = ? AND action = 'relay_on' AND timestamp >= ? ORDER BY ac_id",
        (RULE, _iso(now - timedelta(minutes=wait_min))),
    ).fetchall()
    actions = []
    for r in rows:
        # כבר כובה, או שמישהו הדליק אותו בכוונה אחרי החיבור: זה לא Auto Restart.
        if any(_logged_since(conn, r["ac_id"], action, r["timestamp"]) for action in ("off", "on")):
            continue
        states = sensor_states(conn, r["ac_id"], 1)
        if states and states[0][0] > r["timestamp"] and states[0][1] is True:
            actions.append(_send(conn, r["ac_id"], "off",
                                 "כיבוי לילה: המזגן נדלק מעצמו כשהחשמל חזר בבוקר (Auto Restart)", outbox))
    return actions


# ---------- נקודת הכניסה ----------

def run_night_shutdown(conn, timestamp, outbox=None):
    """נקראת אחרי כל קריאת חיישנים. מחזירה את הפקודות: [(ac_id, action), ...].

    outbox: ראו send_command. בלעדיו הפקודות נשלחות מיד, אחת אחרי השנייה."""
    deferred = [] if outbox is None else outbox
    actions = _run(conn, timestamp, deferred)
    if outbox is None:
        transmit_all(deferred)
    return actions


def _run(conn, timestamp, outbox):
    # השעה המקומית של הקריאה. בלי אזור זמן, כדי להשוות לשעות שבהגדרות.
    now = datetime.fromisoformat(str(timestamp)).replace(tzinfo=None)
    rule = read_rule(conn, RULE)
    wait_min = read_rule(conn, "BR-18b")["params"]["sensor_fault_after_min"]
    night = current_night(conn, now)
    if night is None:
        actions = _reconnect(conn, outbox)
        if rule["is_active"]:
            actions += _turn_off_auto_restarted(conn, now, wait_min, outbox)
        return actions
    if not rule["is_active"]:
        return []
    night_start = night[0]
    actions = _turn_all_off(conn, night_start, outbox)
    actions += _disconnect_verified(conn, night_start, rule["params"]["except_computer_rooms"], outbox)
    _alert_no_sensor_data(conn, night_start, now, wait_min)
    return actions
