import http.client
import json
import logging
import os
import secrets
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime

from alerts import CARETAKER, create_alert
from command_signature import signed_headers
from decision_log import record_decision
from device_keys import MissingSecret, command_key
from fault_detection import SETPOINT_MARGIN, _mode_and_setpoint, command_attempts, on_command_failed
from room_state import running_by_sensors
from sensor_readings import current_time

# 127.0.0.1 ולא localhost: ב-Windows כל פנייה ל-localhost מנסה קודם IPv6 ומחכה כשתי שניות
DEFAULT_HARDWARE_URL = "http://127.0.0.1:8100"
# כמה פעמים שולחים פקודה לפני שמחליטים שהמזגן לא מגיב: commands_without_response בכלל BR-14 (ברירת מחדל 2)
REMOTE_READINGS_NEEDED = 2

IR_ACTIONS = {"on", "off", "set"}
RELAY_ACTIONS = {"relay_on", "relay_off"}
EXPECTED_RUNNING = {"on": True, "off": False, "relay_off": False}

# מצב "מעקב בלבד" (אישיו #23, FR-15): לא שולחים פקודות, רק רושמים ביומן "הייתי עושה...".
# כיבוי הלילה (BR-12) נשלח גם במצב הזה, כרשת ביטחון: כיבוי, ניתוק הקונטקטור וחיבור מחדש בבוקר.
NIGHT_SHUTOFF_RULE = "BR-12"
NIGHT_SHUTOFF_ACTIONS = {"off", "relay_off", "relay_on"}


class CommandError(ValueError):
    pass


class RoomPayload(dict):
    """גוף הפקודה, ולידו החדר שלה: transmit צריכה אותו כדי לבחור מפתח, והוא לא נשלח ללוח."""

    def __init__(self, room_id, **fields):
        super().__init__(**fields)
        self.room_id = room_id


def hardware_url():
    return os.environ.get("AKLIMA_HARDWARE_URL", DEFAULT_HARDWARE_URL)


def room_command_url(conn, ac_id):
    row = conn.execute(
        "SELECT r.command_url FROM acs a JOIN rooms r ON r.id = a.room_id WHERE a.id = ?", (ac_id,)
    ).fetchone()
    if row is not None and row["command_url"]:
        return row["command_url"]
    return hardware_url()


def transmit(payload, url):
    """שולחת פקודה ללוח, חתומה במפתח הפקודות של החדר (#115). payload: RoomPayload."""
    log = logging.getLogger("uvicorn.error")
    # nonce: שתי פקודות זהות באותה שנייה (שליחה חוזרת וכיבוי הלילה) מקבלות חתימות שונות,
    # אחרת הלוח חושב שהשנייה היא הקלטה של הראשונה ודוחה אותה. הלוח מתעלם מהשדה עצמו.
    data = json.dumps({**payload, "nonce": secrets.token_hex(8)}).encode("utf-8")
    try:
        signed = signed_headers(command_key(payload.room_id), data)
    except MissingSecret as e:
        log.warning("command to room %s was not sent: %s", payload.room_id, e)
        return False
    req = urllib.request.Request(
        url + "/command", data=data, method="POST",
        headers={"Content-Type": "application/json", **signed},
    )
    try:
        with urllib.request.urlopen(req, timeout=3):
            return True
    except urllib.error.HTTPError as e:
        if e.code == 401:
            log.warning("room %s refused a command (401): its COMMAND_KEY or its clock is wrong", payload.room_id)
        return False
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError):
        # ValueError / InvalidURL: כתובת פגומה של לוח. מזגן אחד לא מקבל את הפקודה, והשאר כן
        return False


_outbox = ContextVar("outbox", default=None)


@contextmanager
def deferred_send():
    """פקודות שנוצרות בתוך הבלוק נשלחות רק בסופו, אחרי שהמסד נשמר ושוחרר.

        with deferred_send(), connect() as conn:   # הסדר חשוב: המסד נסגר לפני השליחה

    כך המסד לא נשאר נעול בזמן שמחכים ללוחות: בכיבוי הלילה יש עשרות פקודות, ולוח שלא עונה מעכב
    כל פקודה עד 3 שניות, ובינתיים קריאות החיישנים נכשלות ב-"database is locked".
    בתוך הבלוק delivered הוא None. אם הבלוק נכשל, המסד מתבטל ושום פקודה לא נשלחת.
    """
    outbox = []
    token = _outbox.set(outbox)
    try:
        yield
    finally:
        _outbox.reset(token)
    transmit_all(outbox)


def transmit_all(outbox):
    """שולחת במקביל. פקודות לאותו מזגן נשלחות לפי הסדר."""
    queues = {}
    for payload, url in outbox:
        queues.setdefault((url, payload["ac_id"]), []).append(payload)
    if not queues:
        return

    def send(item):
        (url, _), payloads = item
        for payload in payloads:
            transmit(payload, url)

    with ThreadPoolExecutor(max_workers=min(16, len(queues))) as pool:
        list(pool.map(send, queues.items()))


def _dispatch(payload, url):
    """שולחת עכשיו, או שומרת לסוף הבלוק של deferred_send (ואז מחזירה None)."""
    outbox = _outbox.get()
    if outbox is None:
        return transmit(payload, url)
    outbox.append((payload, url))
    return None


def monitoring_only(conn):
    """האם מצב "מעקב בלבד" פעיל. ההגדרה נקבעת במסך ההגדרות (רק אב הבית משנה)."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'monitoring_only'").fetchone()
    return row is not None and row["value"] == "1"


def is_night_shutoff(action, rule_code):
    """פקודה של כיבוי הלילה, שנשלחת גם במצב "מעקב בלבד"."""
    return rule_code == NIGHT_SHUTOFF_RULE and action in NIGHT_SHUTOFF_ACTIONS


def _now(conn):
    return current_time(conn).isoformat(timespec="seconds")


def _payload(command, room_id):
    payload = RoomPayload(room_id, ac_id=command["ac_id"])
    if command["channel"] == "relay":
        payload["action"] = "on" if command["action"] == "relay_on" else "off"
        payload["channel"] = "relay"
    else:
        payload["action"] = command["action"]
        if command["setpoint"] is not None:
            payload["setpoint"] = command["setpoint"]
        if command["mode"] is not None:
            payload["mode"] = command["mode"]
    return payload


def send_command(conn, ac_id, action, reason, source, rule_code=None, user_id=None,
                 setpoint=None, mode=None):
    ac = conn.execute("SELECT id, room_id, can_remote_power FROM acs WHERE id = ?", (ac_id,)).fetchone()
    if ac is None:
        raise CommandError(f"אין מזגן כזה: {ac_id}")
    if action in RELAY_ACTIONS:
        if not ac["can_remote_power"]:
            raise CommandError(f"למזגן {ac_id} אין ממסר על הקונטקטור")
        channel = "relay"
    elif action in IR_ACTIONS:
        channel = "ir"
    else:
        raise CommandError(f"פעולה לא מוכרת: {action}")
    if action == "set" and setpoint is None and mode is None:
        raise CommandError("בפקודת set צריך טמפרטורה או מצב")

    sent_at = _now(conn)
    if monitoring_only(conn) and not is_night_shutoff(action, rule_code):
        decision_id = record_decision(conn, ac_id, action, reason, source, rule_code=rule_code,
                                      user_id=user_id, timestamp=sent_at, would_do=True)
        return {"command_id": None, "channel": channel, "status": "not_sent", "delivered": False,
                "monitoring_only": True, "decision_id": decision_id}

    decision_id = record_decision(conn, ac_id, action, reason, source, rule_code=rule_code,
                                  user_id=user_id, timestamp=sent_at)
    conn.execute(
        "UPDATE commands SET status = 'replaced', checked_at = ? WHERE ac_id = ? AND status = 'pending'",
        (sent_at, ac_id),
    )
    status = "pending" if action in EXPECTED_RUNNING else "sent"
    cur = conn.execute(
        "INSERT INTO commands (ac_id, action, channel, setpoint, mode, decision_id, sent_at, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (ac_id, action, channel, setpoint, mode, decision_id, sent_at, status),
    )
    command = conn.execute("SELECT * FROM commands WHERE id = ?", (cur.lastrowid,)).fetchone()
    delivered = _dispatch(_payload(command, ac["room_id"]), room_command_url(conn, ac_id))
    return {"command_id": command["id"], "channel": channel, "status": status, "delivered": delivered,
            "monitoring_only": False, "decision_id": decision_id}


# מזגן בלי חיישן זרם שהמערכת חושבת שהוא דולק, והאוויר לידו לא קר, בחדר שכבר קרוב ליעד:
# אי אפשר לדעת אם הוא כבוי או שהמדחס שלו סתם נח (הגיע ליעד). זה לא "כבוי".
# (כמו בזיהוי התקלות של #32: "לא דולק" רק כשהחדר רחוק מהיעד.)
IDLE = "idle"


def _maybe_idle(conn, ac_id, row, believed_on):
    """האם "לא דולק" של הקריאה הזאת יכול להיות מזגן דולק שהמדחס שלו נח."""
    if not believed_on or row["current_amps"] is not None or row["room_temp"] is None:
        return False
    mode, setpoint = _mode_and_setpoint(conn, ac_id)
    if mode == "heat":
        return row["room_temp"] > setpoint - SETPOINT_MARGIN
    return row["room_temp"] < setpoint + SETPOINT_MARGIN


def sensor_states(conn, ac_id, limit, believed_on=False):
    """[(timestamp, True / False / None / IDLE)], מהקריאה האחרונה אחורה.

    believed_on: המערכת חושבת שהמזגן דולק (פקודת הדלקה, או is_on). רק אז יכול לצאת IDLE.
    """
    rows = conn.execute(
        "SELECT a.timestamp, a.temperature, a.current_amps, r.temperature AS room_temp "
        "FROM sensor_readings a "
        "LEFT JOIN sensor_readings r ON r.room_id = a.room_id AND r.timestamp = a.timestamp "
        "AND r.ac_id IS NULL "
        "WHERE a.ac_id = ? ORDER BY a.timestamp DESC, a.id DESC LIMIT ?",
        (ac_id, limit),
    ).fetchall()
    states = []
    for r in rows:
        running = running_by_sensors(r["current_amps"], r["temperature"], r["room_temp"])
        if running is False and _maybe_idle(conn, ac_id, r, believed_on):
            running = IDLE
        states.append((r["timestamp"], running))
    return states


def _word(command):
    return "הדלקה" if EXPECTED_RUNNING[command["action"]] else "כיבוי"


def _record_actual_state(conn, command, reason, timestamp):
    """הפקודה לא בוצעה: היומן חוזר למצב האמיתי של המזגן."""
    actual = "off" if EXPECTED_RUNNING[command["action"]] else "on"
    record_decision(conn, command["ac_id"], actual, reason, "system", timestamp=timestamp)


def _cancel(conn, command, timestamp):
    """במצב "מעקב בלבד" לא שולחים שוב פקודה שלא בוצעה (חוץ מכיבוי הלילה)."""
    conn.execute("UPDATE commands SET status = 'cancelled', checked_at = ? WHERE id = ?",
                 (timestamp, command["id"]))
    _record_actual_state(
        conn, command,
        f"פקודת ה{_word(command)} לא בוצעה, ולא נשלחה שוב כי המערכת במצב \"מעקב בלבד\"",
        timestamp,
    )


def _fail(conn, command, timestamp):
    conn.execute("UPDATE commands SET status = 'failed', checked_at = ? WHERE id = ?",
                 (timestamp, command["id"]))
    word = _word(command)
    # מזגן שלא מגיב לפקודות: חשד לתקלה (אישיו #32, BR-14). ההתראה על החשד מחליפה את ההתראה הרגילה,
    # כדי שאב הבית לא יקבל שתי התראות על אותו דבר.
    suspect = on_command_failed(conn, command, command["attempts"], timestamp)
    if suspect is None:
        create_alert(
            conn, "command_failed",
            f"המזגן {command['ac_id']} לא הגיב לפקודת {word}, גם אחרי שליחה חוזרת",
            [CARETAKER], ac_id=command["ac_id"], timestamp=timestamp,
        )
    _record_actual_state(conn, command, f"הפקודה לא בוצעה: המזגן לא הגיב לפקודת {word}", timestamp)


def verify_commands(conn, room_id, timestamp):
    pending = conn.execute(
        "SELECT c.*, d.rule_code FROM commands c JOIN acs a ON a.id = c.ac_id "
        "LEFT JOIN decisions d ON d.id = c.decision_id "
        "WHERE a.room_id = ? AND c.status = 'pending' AND c.sent_at < ? ORDER BY c.id",
        (room_id, timestamp),
    ).fetchall()
    monitoring = monitoring_only(conn) if pending else False
    max_attempts = command_attempts(conn) if pending else None
    results = []
    for command in pending:
        states = sensor_states(conn, command["ac_id"], 1, believed_on=EXPECTED_RUNNING[command["action"]])
        if not states or states[0][0] != timestamp or states[0][1] is None:
            continue
        if states[0][1] == IDLE:
            # אין זרם, והחדר כבר קר: אי אפשר לאמת. לא שולחים שוב ולא מתריעים (#17, נמצא בבדיקה הכוללת #49)
            conn.execute("UPDATE commands SET status = 'sent', checked_at = ? WHERE id = ?",
                         (timestamp, command["id"]))
            results.append((command["id"], "unverified"))
        elif states[0][1] == EXPECTED_RUNNING[command["action"]]:
            conn.execute("UPDATE commands SET status = 'verified', checked_at = ? WHERE id = ?",
                         (timestamp, command["id"]))
            results.append((command["id"], "verified"))
        elif monitoring and not is_night_shutoff(command["action"], command["rule_code"]):
            _cancel(conn, command, timestamp)
            results.append((command["id"], "cancelled"))
        elif command["attempts"] < max_attempts:
            conn.execute("UPDATE commands SET attempts = attempts + 1, sent_at = ? WHERE id = ?",
                         (timestamp, command["id"]))
            _dispatch(_payload(command, room_id), room_command_url(conn, command["ac_id"]))
            results.append((command["id"], "resent"))
        else:
            _fail(conn, command, timestamp)
            results.append((command["id"], "failed"))
    return results


def detect_remote_changes(conn, room_id, timestamp):
    acs = conn.execute("SELECT id, is_on FROM acs WHERE room_id = ? ORDER BY id", (room_id,)).fetchall()
    changed = []
    for ac in acs:
        busy = conn.execute(
            "SELECT 1 FROM commands WHERE ac_id = ? AND status = 'pending'", (ac["id"],)
        ).fetchone()
        if busy:
            continue
        states = sensor_states(conn, ac["id"], REMOTE_READINGS_NEEDED, believed_on=bool(ac["is_on"]))
        if len(states) < REMOTE_READINGS_NEEDED or states[0][0] != timestamp:
            continue
        values = {running for _, running in states}
        if len(values) != 1 or None in values or IDLE in values:
            continue  # IDLE: אולי רק המדחס נח, זה לא כיבוי בשלט
        running = values.pop()
        if running == bool(ac["is_on"]):
            continue
        action = "on" if running else "off"
        record_decision(conn, ac["id"], action, "שינוי בשלט בכיתה", "remote", timestamp=timestamp)
        changed.append((ac["id"], action))
    return changed


def process_reading(conn, room_id, timestamp):
    stamp = datetime.fromisoformat(str(timestamp)).isoformat(timespec="seconds")
    verified = verify_commands(conn, room_id, stamp)
    remote = detect_remote_changes(conn, room_id, stamp)
    return {"commands": verified, "remote_changes": remote}
