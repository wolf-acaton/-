"""גיבוי בלי שרת (אישיו #16): כיבוי הלילה (BR-12) וההגנה על חדרי מחשבים (BR-10) גם ברכיב בחדר.

שני כיוונים, שניהם דרך POST /api/sensors/readings:
1. השרת -> הרכיב: בתשובה לכל הודעת חיישנים השרת שולח ב-"backup" את מה שהרכיב צריך
   כדי לפעול לבד (backup_settings). הרכיב שומר את זה בזיכרון הקבוע.
2. הרכיב -> השרת: מה שהרכיב עשה לבד מגיע בשדה "offline_actions" של ההודעה,
   והשרת רושם אותו ביומן עם המקור system (record_offline_actions).
   הרישום נעשה לפני בדיקת "שינוי בשלט", אחרת כיבוי של הרכיב ייראה כמו לחיצה על השלט.

הרכיב פועל רק כשהשרת לא ענה 10 דקות. כשהשרת זמין, השרת מחליט לבד.
"""

import time
from datetime import datetime, timedelta

from alerts import CARETAKER, create_alert
from api.settings import read_rule, read_setting
from commands import monitoring_only, send_command
from computer_room_protection import acs_kept_on, turned_on_by_rule
from decision_log import DecisionError, record_decision
from night_shutdown import current_night

EXCEPTION_DAYS = 7  # חריגים לשעת הסגירה לשבוע קדימה, למקרה שהשרת לא זמין כמה ימים
OFFLINE_AFTER_MIN = 10  # הרכיב פועל לבד רק אחרי 10 דקות בלי תשובה (כמו ברכיב ובסימולטור)
NO_SERVER = "בוצע ברכיב בלי שרת"

# (הכלל, למה) -> הפעולה והסיבה ביומן. הרכיב שולח רק את הקוד, והטקסט נשאר בשרת.
REASONS = {
    ("BR-12", "closing"): ("off", "כיבוי לילה: שעת הסגירה"),
    ("BR-12", "disconnect"): ("relay_off", "כיבוי לילה: המזגן כבה, מנתקים את הקונטקטור"),
    ("BR-12", "reconnect"): ("relay_on", "כיבוי לילה: בוקר, מחברים את הקונטקטור"),
    ("BR-12", "auto_restart"): ("off", "כיבוי לילה: המזגן נדלק מעצמו כשהחשמל חזר בבוקר (Auto Restart)"),
    ("BR-10", "hot"): ("on", "הגנה על חדר מחשבים: החדר ריק וחם"),
    ("BR-10", "cooled"): ("off", "הגנה על חדר מחשבים: החדר התקרר"),
    ("BR-10", "hours_over"): ("off", "הגנה על חדר מחשבים: שעות הפעילות של הכלל נגמרו"),
}
# כיבוי הלילה ברכיב לא הצליח גם אחרי ניסיון שני: כמו פקודה שנכשלה בשרת (_fail ב-commands.py)
CLOSING_FAILED = ("BR-12", "closing_failed")


def _night_disconnected(conn, room_id):
    """מזגנים בחדר שהפעולה האחרונה על הקונטקטור שלהם היא ניתוק של כיבוי הלילה: לחבר בבוקר.

    אותה בדיקה כמו _reconnect ב-night_shutdown.py.
    """
    rows = conn.execute(
        "SELECT d.ac_id FROM decisions d JOIN acs a ON a.id = d.ac_id "
        "WHERE a.room_id = ? AND d.would_do = 0 AND d.id = (SELECT MAX(x.id) FROM decisions x "
        "    WHERE x.ac_id = d.ac_id AND x.would_do = 0 AND x.action IN ('relay_off', 'relay_on')) "
        "AND d.action = 'relay_off' AND d.rule_code = 'BR-12' ORDER BY d.ac_id",
        (room_id,),
    ).fetchall()
    return [r["ac_id"] for r in rows]


def _night_start(conn, now):
    night = current_night(conn, now)
    return night[0].isoformat(timespec="seconds") if night else None


def _night_off_done(conn, room_id, now):
    """תחילת הלילה הנוכחי, אם כיבוי הלילה כבר נשלח בו למזגנים של החדר. אחרת None."""
    start = _night_start(conn, now)
    if start is None:
        return None
    done = conn.execute("SELECT 1 FROM decisions d JOIN acs a ON a.id = d.ac_id WHERE a.room_id = ? "
                        "AND d.rule_code = 'BR-12' AND d.action = 'off' AND d.timestamp >= ?",
                        (room_id, start)).fetchone()
    return start if done else None


def backup_settings(conn, room_id, timestamp):
    """מה שהרכיב בחדר צריך כדי לפעול לבד. timestamp: הזמן של הודעת החיישנים."""
    now = datetime.fromisoformat(str(timestamp)).replace(tzinfo=None)
    room = conn.execute("SELECT is_computer_room FROM rooms WHERE id = ?", (room_id,)).fetchone()
    acs = conn.execute("SELECT id, is_main, status, is_on FROM acs WHERE room_id = ? ORDER BY is_main DESC, id",
                       (room_id,)).fetchall()
    first, last = (now.date() + timedelta(days=d) for d in (-1, EXCEPTION_DAYS))
    exceptions = conn.execute("SELECT date, closing_time FROM closing_exceptions WHERE date BETWEEN ? AND ?",
                              (first.isoformat(), last.isoformat())).fetchall()
    night, protection = read_rule(conn, "BR-12"), read_rule(conn, "BR-10")
    # המזגן ש-BR-10 הדליק (כמו acs_kept_on, רק לחדר הזה). BR-10 מדליק רק בחדרי מחשבים
    kept_on = [ac["id"] for ac in acs if ac["is_on"] and turned_on_by_rule(conn, ac["id"])] \
        if room["is_computer_room"] and protection["is_active"] else []
    return {
        # בשביל השעון של הרכיב: כך הוא יודע מה השעה גם כשאין לו אינטרנט, והחתימה על פקודות (#115) תקפה.
        # שניות מאז 1970 ולא שעה מקומית: במעבר לשעון חורף יש שעה שחוזרת פעמיים.
        "server_epoch": int(time.time()),
        "computer_room": bool(room["is_computer_room"]),
        "monitoring_only": monitoring_only(conn),
        "night_shutdown": {
            "active": night["is_active"],
            "closing_time": read_setting(conn, "closing_time"),
            "closing_exceptions": {r["date"]: r["closing_time"] for r in exceptions},
            "reconnect_time": read_setting(conn, "night_reconnect_time"),
            "except_computer_rooms": night["params"]["except_computer_rooms"],
            "auto_restart_check_min": read_rule(conn, "BR-18b")["params"]["sensor_fault_after_min"],
            "done_for_night": _night_off_done(conn, room_id, now),
            "disconnected": _night_disconnected(conn, room_id),
        },
        "protection": {
            "active": protection["is_active"],
            **{k: protection["params"][k] for k in ("on_at", "off_at", "active_from", "active_until")},
            "turned_on": kept_on,
        },
        "acs": [{"ac_id": ac["id"], "main": bool(ac["is_main"]), "faulty": ac["status"] == "faulty"}
                for ac in acs],
    }


def _already_recorded(conn, ac_id, action, rule_code, timestamp):
    row = conn.execute(
        "SELECT 1 FROM decisions WHERE ac_id = ? AND action = ? AND rule_code = ? AND timestamp = ? "
        "AND source = 'system' AND reason LIKE ?",
        (ac_id, action, rule_code, timestamp, f"%{NO_SERVER}%"),
    ).fetchone()
    return row is not None


def _closing_failed(conn, ac_id, timestamp):
    """התראה לאב הבית, והיומן חוזר למצב האמיתי: המזגן דולק."""
    exists = conn.execute("SELECT 1 FROM alerts WHERE ac_id = ? AND type = 'command_failed' AND timestamp = ?",
                          (ac_id, timestamp)).fetchone()
    if exists:
        return False
    create_alert(conn, "command_failed",
                 f"המזגן {ac_id} לא הגיב לפקודת כיבוי לילה ברכיב שבחדר (בלי שרת), גם אחרי שליחה חוזרת",
                 [CARETAKER], ac_id=ac_id, timestamp=timestamp)
    record_decision(conn, ac_id, "on", f"הפקודה לא בוצעה: המזגן לא הגיב לפקודת כיבוי ({NO_SERVER})", "system",
                    timestamp=timestamp)
    return True


def _close_if_missed(conn, room_id, timestamp):
    """כיבוי הלילה של השרת בודק אם הלילה "כבר נסגר" לכל הבניין יחד. אחרי שרכיב אחד דיווח שסגר
    את החדר שלו, השרת היה מדלג על כל השאר. לכן: כשמגיעה הודעה מחדר, ובלילה הזה כבר נשלח כיבוי
    (בשרת או ברכיב) אבל לא למזגנים של החדר הזה – השרת סוגר אותם עכשיו."""
    start = _night_start(conn, datetime.fromisoformat(timestamp))
    if start is None or not read_rule(conn, "BR-12")["is_active"]:
        return
    closed = "SELECT 1 FROM decisions d WHERE d.rule_code = 'BR-12' AND d.action = 'off' AND d.timestamp >= ?"
    if conn.execute(closed, (start,)).fetchone() is None:
        return  # הלילה עוד לא נסגר בכלל: night_shutdown יסגור את כל הבניין
    missed = conn.execute(f"SELECT id FROM acs a WHERE a.room_id = ? AND NOT EXISTS ({closed} AND d.ac_id = a.id) "
                          "ORDER BY id", (room_id, start)).fetchall()
    kept_on = acs_kept_on(conn) if missed else set()
    for ac in missed:
        if ac["id"] not in kept_on:
            send_command(conn, ac["id"], "off", "כיבוי לילה: שעת הסגירה", "system", rule_code="BR-12")


def record_offline_actions(conn, room_id, items, message_timestamp):
    """רושמת ביומן את מה שהרכיב עשה לבד. מחזירה כמה נרשמו.

    פריט לא תקין לא נרשם, אבל גם לא מפיל את ההודעה: אחרת הרכיב היה שולח אותו שוב ושוב.
    פריט שכבר נרשם (הרכיב לא קיבל את התשובה ושלח שוב) לא נרשם פעמיים.
    """
    room_acs = {r["id"] for r in conn.execute("SELECT id FROM acs WHERE room_id = ?", (room_id,))}
    message_time = datetime.fromisoformat(str(message_timestamp)).replace(tzinfo=None).isoformat(timespec="seconds")
    computer_room = conn.execute("SELECT is_computer_room FROM rooms WHERE id = ?", (room_id,)).fetchone()[0]
    # הרכיב פועל לבד רק כשהשרת לא שמע ממנו 10 דקות. פעולה שזמנה לא בתוך פער כזה לא נרשמת:
    # כך קשה יותר לזייף "דיווח מהרכיב" בזמן שהרכיב האמיתי שולח הודעות כרגיל.
    previous = conn.execute("SELECT MAX(timestamp) FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL "
                            "AND timestamp < ?", (room_id, message_time)).fetchone()[0]
    earliest = (datetime.fromisoformat(previous) + timedelta(minutes=OFFLINE_AFTER_MIN)).isoformat(
        timespec="seconds") if previous else ""
    recorded = 0
    for item in items or []:
        if not isinstance(item, dict):
            continue
        rule_code, why, ac_id = item.get("rule"), item.get("why"), item.get("ac_id")
        if not all(isinstance(v, str) for v in (rule_code, why, ac_id)) or ac_id not in room_acs:
            continue
        # בלי שעון הרכיב לא יודע מתי זה קרה: רושמים את זמן ההודעה
        try:
            timestamp = datetime.fromisoformat(str(item.get("timestamp") or message_time))
        except ValueError:
            continue
        timestamp = timestamp.replace(tzinfo=None).isoformat(timespec="seconds")
        if not earliest <= timestamp <= message_time:
            continue
        if rule_code == "BR-10" and not computer_room:
            continue
        if (rule_code, why) == CLOSING_FAILED:
            recorded += _closing_failed(conn, ac_id, timestamp)
            continue
        if (rule_code, why) not in REASONS:
            continue
        action, reason = REASONS[(rule_code, why)]
        if _already_recorded(conn, ac_id, action, rule_code, timestamp):
            continue
        try:
            record_decision(conn, ac_id, action, f"{reason} ({NO_SERVER})", "system", rule_code=rule_code,
                            timestamp=timestamp, would_do=bool(item.get("would_do")))
        except DecisionError:
            continue
        recorded += 1
    _close_if_missed(conn, room_id, message_time)
    return recorded
