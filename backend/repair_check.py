"""בדיקה אחרי תיקון (אישיו #45, FR-21, BR-19b).

אב הבית רושם תיקון (record_repair ב-faults.py), והתקלה עוברת ל"תוקן ובבדיקה".
מכאן המערכת בודקת לבד, אחרי כל קריאת חיישנים, לפי הזמן של הקריאות (כמו שאר הכללים):

תקלת מזגן: בהפעלה הבאה של המזגן.
- המזגן עבד check_min דקות (15), והאוויר לידו קר מהחדר ב-3° לפחות: התיקון הצליח.
  (בלי חיישן ליד המזגן: החדר התקרר בחצי מעלה.) התקלה נסגרת ("תוקן") ונכנסת להיסטוריה.
- המזגן עבד check_min דקות בלי שום ירידה בטמפרטורה: התיקון לא הצליח.
- פקודת הדלקה שלא בוצעה גם אחרי שליחה חוזרת (#17): המזגן לא מגיב, התיקון לא הצליח.
- הפעלה קצרה שנגמרה לפני check_min: אם כבר ראו קירור, התיקון הצליח. אחרת מחכים להפעלה הבאה.
בחימום (מצב heat) אותו דבר, רק שהאוויר חם והחדר מתחמם.

תקלת חיישן: החיישן שולח שוב נתונים במשך check_min דקות, ולא שתק אחר כך: התיקון הצליח.
חיישן ששותק sensor_fault_after_min דקות (BR-18b) גם אחרי התיקון: התיקון לא הצליח.
בחיישן זרם בודקים גם שהוא כבר לא סותר את האוויר הקר ליד המזגן.

תיקון שלא הצליח: התקלה חוזרת ל"פתוחה" עם ההערה "התיקון לא הצליח", ואב הבית מקבל התראה.

מסתכלים רק על קריאות שהגיעו אחרי רישום התיקון (repairs.check_from), כך שנתונים ישנים לא נספרים.
כשהכלל BR-19b כבוי, או check_on_next_run כבוי, לא בודקים.
"""

import math
from datetime import datetime, timedelta

from alerts import CARETAKER, create_alert
from api.settings import read_rule
from fault_detection import (AIR_EFFECT_DEG, MAX_GAP_MIN, ROOM_MIN_CHANGE, _ac_readings,
                             _bad_sensors, _mode_and_setpoint, _trusted)
from faults import FIX_FAILED_NOTE, apply_action
from room_state import RUNNING_MIN_AMPS, RUNNING_MIN_TEMP_DROP, running_by_sensors

RULE = "BR-19b"
SENSOR_RULE = "BR-18b"
DEFAULT_CHECK_MIN = 15
DEFAULT_SILENT_MIN = 15

PASSED = "passed"
FAILED = "failed"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _parse(value):
    return datetime.fromisoformat(str(value).replace("Z", "")).replace(tzinfo=None)


def _minutes(start, end):
    return int((end - start).total_seconds() // 60)


def _number(value, default):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        return value if math.isfinite(value) and value > 0 else default
    except OverflowError:
        return default


def _params(conn):
    """כמה דקות בודקים, וכמה דקות שתיקה של חיישן נחשבות תקלה. None כשהבדיקה כבויה."""
    rule = read_rule(conn, RULE)
    if not rule or not rule["is_active"] or rule["params"].get("check_on_next_run") is False:
        return None
    sensor_rule = read_rule(conn, SENSOR_RULE)
    silent = sensor_rule["params"].get("sensor_fault_after_min") if sensor_rule else None
    return {
        "check_min": _number(rule["params"].get("check_min"), DEFAULT_CHECK_MIN),
        "silent_min": _number(silent, DEFAULT_SILENT_MIN),
    }


def _waiting(conn):
    """התקלות שמחכות לבדיקה, עם הזמן שממנו בודקים (מהתיקון האחרון שלהן)."""
    return conn.execute(
        "SELECT f.id, f.kind, f.ac_id, f.room_id, f.sensor, r.id AS repair_id, r.check_from "
        "FROM faults f JOIN repairs r ON r.id = (SELECT MAX(id) FROM repairs WHERE fault_id = f.id) "
        "WHERE f.status = 'fixed_testing' ORDER BY f.id"
    ).fetchall()


# ---------- תקלת מזגן ----------

def _failed_on_command(conn, ac_id, check_from, now):
    return conn.execute(
        "SELECT 1 FROM commands WHERE ac_id = ? AND channel = 'ir' AND action = 'on' AND status = 'failed' "
        "AND checked_at > ? AND checked_at <= ? LIMIT 1",
        (ac_id, check_from, _iso(now)),
    ).fetchone() is not None


def _runs(rows):
    """מחלקת את הקריאות להפעלות: קריאות רצופות שבהן המזגן עובד. מחזירה [(קריאות, נגמרה?)]."""
    runs, current, last_time = [], [], None
    for row in rows:
        moment = _parse(row["timestamp"])
        working = running_by_sensors(row["amps"], row["near"], row["room"])
        gap = last_time is not None and moment - last_time > timedelta(minutes=MAX_GAP_MIN)
        if current and (not working or gap):
            runs.append((current, True))
            current = []
        if working:
            current.append(row)
        last_time = moment
    if current:
        runs.append((current, False))
    return runs


def _cooling_seen(run, heat):
    """האם ראו שהמזגן משפיע: אוויר קר (בחימום: חם) ליד המזגן.

    רק כשאין חיישן ליד המזגן מסתכלים על טמפרטורת החדר, כי מזגן אחר באותו חדר יכול לקרר אותו.
    """
    near_rows = [row for row in run if row["near"] is not None and row["room"] is not None]
    if near_rows:
        for row in near_rows:
            effect = row["near"] - row["room"] if heat else row["room"] - row["near"]
            if effect >= AIR_EFFECT_DEG:
                return True
        return False
    rooms = [row["room"] for row in run if row["room"] is not None]
    if len(rooms) >= 2:
        change = rooms[-1] - rooms[0]
        return change >= ROOM_MIN_CHANGE if heat else change <= -ROOM_MIN_CHANGE
    return False


def _check_ac(conn, fault, now, params):
    """(PASSED / FAILED, הסבר) או None כשעוד אין תשובה."""
    check_from = fault["check_from"]
    if _failed_on_command(conn, fault["ac_id"], check_from, now):
        return FAILED, "המזגן לא הגיב לפקודת הדלקה גם אחרי שליחה חוזרת"
    rows = _ac_readings(conn, fault["ac_id"], check_from, _iso(now))
    rows = _trusted(rows, fault["ac_id"], _bad_sensors(conn, fault["room_id"]))
    mode, _ = _mode_and_setpoint(conn, fault["ac_id"])
    heat = mode == "heat"
    word = "מחמם" if heat else "מקרר"
    for run, ended in _runs(rows):
        lasted = _minutes(_parse(run[0]["timestamp"]), _parse(run[-1]["timestamp"]))
        long_enough = lasted >= params["check_min"]
        if not (long_enough or ended):
            return None  # המזגן עובד עכשיו, ועוד לא עברו מספיק דקות
        if _cooling_seen(run, heat):
            return PASSED, f"המזגן הופעל אחרי התיקון והוא {word}"
        if long_enough:
            return FAILED, f"המזגן עבד {lasted} דקות אחרי התיקון, והטמפרטורה לא השתנתה"
        # הפעלה קצרה בלי תשובה: מחכים להפעלה הבאה
    return None


# ---------- תקלת חיישן ----------

def _sensor_values(conn, fault, check_from, now):
    """הזמנים של הקריאות שבהן החיישן שלח ערך, מאז התיקון."""
    sensor = fault["sensor"]
    if sensor == "controller":
        ac_id, column = None, "timestamp"
    elif sensor == "presence":
        ac_id, column = None, "presence"
    elif sensor == "room_temp":
        ac_id, column = None, "temperature"
    elif sensor.startswith("temp:"):
        ac_id, column = sensor[5:], "temperature"
    elif sensor.startswith("current:"):
        ac_id, column = sensor[8:], "current_amps"
    else:
        return None
    ac_clause = "ac_id IS NULL" if ac_id is None else "ac_id = ?"
    params = (fault["room_id"],) + (() if ac_id is None else (ac_id,)) + (check_from, _iso(now))
    rows = conn.execute(
        f"SELECT DISTINCT timestamp FROM sensor_readings WHERE room_id = ? AND {ac_clause} "
        f"AND {column} IS NOT NULL AND timestamp > ? AND timestamp <= ? ORDER BY timestamp",
        params,
    ).fetchall()
    return [_parse(r["timestamp"]) for r in rows]


def _current_still_contradicts(conn, ac_id, since, now):
    """חיישן הזרם עדיין אומר "כבוי" בזמן שליד המזגן יוצא אוויר קר."""
    row = conn.execute(
        "SELECT 1 FROM sensor_readings a JOIN sensor_readings r "
        "ON r.room_id = a.room_id AND r.timestamp = a.timestamp AND r.ac_id IS NULL "
        "WHERE a.ac_id = ? AND a.timestamp >= ? AND a.timestamp <= ? "
        "AND a.current_amps < ? AND a.temperature <= r.temperature - ? LIMIT 1",
        (ac_id, _iso(since), _iso(now), RUNNING_MIN_AMPS, RUNNING_MIN_TEMP_DROP),
    ).fetchone()
    return row is not None


def _check_sensor(conn, fault, now, params):
    check_from = fault["check_from"]
    values = _sensor_values(conn, fault, check_from, now)
    if values is None:
        return None
    silent_since = values[-1] if values else _parse(check_from)
    silent = _minutes(silent_since, now)
    if silent >= params["silent_min"]:
        return FAILED, f"גם אחרי התיקון לא הגיע מהחיישן נתון {silent} דקות"
    if not values or _minutes(values[0], now) < params["check_min"]:
        return None
    if fault["sensor"].startswith("current:") and _current_still_contradicts(
            conn, fault["sensor"][8:], values[0], now):
        return FAILED, "חיישן הזרם עדיין אומר שהמזגן כבוי, בזמן שליד המזגן יוצא אוויר קר"
    return PASSED, f"החיישן שולח נתונים כבר {_minutes(values[0], now)} דקות"


# ---------- נקודת הכניסה ----------

def _place(fault):
    if fault["kind"] == "ac":
        return f"מזגן {fault['ac_id']}"
    return f"חיישן {fault['sensor']} בחדר {fault['room_id']}"


def _finish(conn, fault, result, reason, now):
    stamp = _iso(now)
    if result == PASSED:
        apply_action(conn, fault["id"], "fix_verified", note=f"הבדיקה אחרי התיקון עברה: {reason}",
                     timestamp=stamp)
        return
    apply_action(conn, fault["id"], "fix_failed", note=f"{FIX_FAILED_NOTE}: {reason}", timestamp=stamp)
    create_alert(conn, "repair_failed",
                 f"התיקון של {_place(fault)} לא הצליח: {reason}. התקלה נפתחה מחדש",
                 {CARETAKER}, room_id=fault["room_id"], ac_id=fault["ac_id"], timestamp=stamp)


def run_repair_check(conn, room_id, timestamp):
    """נקראת אחרי כל קריאת חיישנים. מחזירה [{fault_id, result, reason}] של הבדיקות שהסתיימו עכשיו.

    תקלות של החדר ששלח נבדקות כאן. תקלה על לוח שלא שולח (controller) נבדקת מכל חדר,
    כי לוח שותק לא שולח קריאות שיפעילו את הבדיקה.
    """
    params = _params(conn)
    if params is None:
        return []
    now = _parse(timestamp)
    done = []
    for fault in _waiting(conn):
        if fault["room_id"] != room_id and fault["sensor"] != "controller":
            continue
        if fault["check_from"] is None:
            # תיקון שנרשם לפני שהייתה העמודה (מסד שעודכן ב-db.upgrade): בודקים מהקריאה הזאת והלאה
            conn.execute("UPDATE repairs SET check_from = ? WHERE id = ?", (_iso(now), fault["repair_id"]))
            continue
        check = _check_ac if fault["kind"] == "ac" else _check_sensor
        found = check(conn, fault, now, params)
        if found is None:
            continue
        result, reason = found
        _finish(conn, fault, result, reason, now)
        done.append({"fault_id": fault["id"], "result": result, "reason": reason})
    return done
