"""המצב העדכני של כל חדר (אישיו #12).

לכל חדר: נוכחות וטמפרטורה מהקריאה האחרונה של החיישנים, ולכל מזגן:
המצב לפי היומן (is_on), המצב לפי החיישנים (running_by_sensors), הטמפרטורה ליד המזגן והזרם.

למה שני מצבים? היומן יודע מה המערכת עשתה. אבל אם מישהי הדליקה או כיבתה בשלט,
רק החיישנים יודעים. לכן "running" לוקח את החיישנים כשיש להם תשובה, ואחרת את היומן.
"""

from datetime import datetime

from board_command import active_board_command, valid_minutes
from sensor_readings import STALE_MINUTES, latest_time

# כבוי ≈ 0.05 אמפר, דולק עם מאוורר בלבד ≈ 0.4, מדחס עובד ≈ 8–14. מעל 0.2 = דולק.
RUNNING_MIN_AMPS = 0.2
# בלי מד זרם: אוויר שיוצא מהמזגן קר מהחדר ב-3° לפחות = המזגן מקרר.
# (מזגן דולק שהמדחס שלו נח כרגע ייראה כאן כבוי עד שהמדחס יחזור לעבוד.)
RUNNING_MIN_TEMP_DROP = 3.0


def _latest_room_reading(conn, room_id):
    return conn.execute(
        "SELECT timestamp, presence, temperature FROM sensor_readings "
        "WHERE room_id = ? AND ac_id IS NULL ORDER BY timestamp DESC, id DESC LIMIT 1",
        (room_id,),
    ).fetchone()


def _latest_ac_reading(conn, ac_id):
    return conn.execute(
        "SELECT timestamp, temperature, current_amps FROM sensor_readings "
        "WHERE ac_id = ? ORDER BY timestamp DESC, id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()


def running_by_sensors(current_amps, temp_near_ac, room_temp):
    """True / False לפי החיישנים, או None כשאין מספיק נתונים."""
    if current_amps is not None:
        return current_amps >= RUNNING_MIN_AMPS
    if temp_near_ac is not None and room_temp is not None:
        return temp_near_ac <= room_temp - RUNNING_MIN_TEMP_DROP
    return None


def main_working_ac(acs, avoid=()):
    """המזגן הראשי, ואם הוא תקול – השני. None אם כולם תקולים. acs: רשימת "acs" של room_state.

    avoid: מזגנים שיש להם חשד לתקלה (אישיו #33). הם נבחרים רק אם אין מזגן אחר שאינו תקול.
    """
    working = [ac for ac in acs if ac["status"] != "faulty"]
    working.sort(key=lambda ac: (ac["id"] in avoid, not ac["is_main"]))
    return working[0] if working else None


def power_connected(conn, ac, by_sensors, reading_time):
    """האם החשמל של המזגן מחובר, לפי פקודת הממסר האחרונה (אישיו #24).

    None: למזגן אין ממסר. ניתוק ידני בלוח החשמל לא ידוע לשרת.
    """
    if not ac["can_remote_power"]:
        return None
    last = conn.execute(
        "SELECT action, sent_at FROM commands WHERE ac_id = ? AND channel = 'relay' "
        "AND status NOT IN ('failed', 'cancelled') ORDER BY id DESC LIMIT 1",
        (ac["id"],),
    ).fetchone()
    if last is None or last["action"] != "relay_off":
        return True
    # קריאה שהגיעה אחרי הניתוק ומראה שהמזגן עובד: הוא בעצם מחובר
    return bool(by_sensors) and reading_time > last["sent_at"]


def _board_command_out(conn, ac_id, now, minutes):
    """פקודה מהלוח שבתוקף (אישיו #40): {"action", "until"}, או None."""
    if now is None:
        return None
    command = active_board_command(conn, ac_id, now, minutes)
    return None if command is None else {"action": command["action"], "until": command["until"]}


def room_state(conn, room, now=None, board_minutes=None):
    """room: שורה מהטבלה rooms. מחזירה dict עם כל המצב של החדר.

    board_minutes: התוקף של פקודה מהלוח (BR-11), כשכבר קראו אותו. אחרת נקרא מהמסד.
    """
    if now is None:
        now = latest_time(conn)
    if board_minutes is None:
        board_minutes = valid_minutes(conn)
    reading = _latest_room_reading(conn, room["id"])
    room_temp = reading["temperature"] if reading else None
    last = reading["timestamp"] if reading else None
    if last is None or now is None:
        stale = True
    else:
        stale = (now - datetime.fromisoformat(last)).total_seconds() >= STALE_MINUTES * 60

    acs = []
    for ac in conn.execute(
        "SELECT id, tag, is_main, status, is_on, power_kw, can_remote_power, has_current_sensor, needs_check "
        "FROM acs WHERE room_id = ? ORDER BY is_main DESC, id",
        (room["id"],),
    ):
        r = _latest_ac_reading(conn, ac["id"])
        temp_near = r["temperature"] if r else None
        amps = r["current_amps"] if r else None
        by_sensors = running_by_sensors(amps, temp_near, room_temp)
        acs.append({
            "id": ac["id"],
            "tag": ac["tag"],
            "is_main": None if ac["is_main"] is None else bool(ac["is_main"]),  # None = עוד לא נקבע
            "needs_check": bool(ac["needs_check"]),  # חסרים פרטים בסקר או "לבדוק"
            "status": ac["status"],                 # ok / suspect / faulty
            "is_on": bool(ac["is_on"]),             # לפי היומן
            "running_by_sensors": by_sensors,       # לפי החיישנים (None = לא ידוע)
            "running": by_sensors if by_sensors is not None else bool(ac["is_on"]),
            "temp_near_ac": temp_near,
            "current_amps": amps,
            "power_kw": ac["power_kw"],
            "can_remote_power": bool(ac["can_remote_power"]),
            "power_connected": power_connected(conn, ac, by_sensors, r["timestamp"] if r else None),
            # פקודה מהלוח שגוברת על הכללים עד "until" (BR-11). None = הכללים חלים
            "board_command": _board_command_out(conn, ac["id"], now, board_minutes),
        })

    return {
        "id": room["id"],
        "name": room["name"],                       # לחדר בלי מספר ("תפוח"); אחרת None
        "floor": room["floor"],
        "grade_id": room["grade_id"],
        "is_computer_room": bool(room["is_computer_room"]),
        "presence": None if not reading or reading["presence"] is None else bool(reading["presence"]),
        "temperature": room_temp,
        "last_reading": last,
        "sensors_stale": stale,
        "acs_running": sum(1 for a in acs if a["running"]),
        "acs": acs,
    }


def rooms_state(conn, rooms):
    """המצב של רשימת חדרים (שורות מהטבלה rooms)."""
    now = latest_time(conn)
    minutes = valid_minutes(conn)
    return [room_state(conn, room, now, minutes) for room in rooms]
