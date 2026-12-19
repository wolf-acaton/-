"""תקלת חיישן (אישיו #41, FR-33 חלק ב', BR-18b).

רץ אחרי כל קריאת חיישנים, לפי הזמן שלה (כמו שאר הכללים):
1. חיישן בחדר ששלח את הקריאה, שלא הגיע ממנו ערך sensor_fault_after_min (15) דקות: "תקלת חיישן".
   החיישנים: presence, room_temp, temp:<מזגן>, ו-current:<מזגן> רק במזגן עם חיישן זרם.
2. לוח של חדר אחר שלא שלח שום דבר 15 דקות (ושלח בעבר): "תקלת חיישן" על controller.
3. חיישנים סותרים 15 דקות ברצף: חיישן הזרם אומר שהמזגן כבוי, אבל ליד המזגן יוצא אוויר קר.
   המזגן כנראה עובד, וחיישן הזרם הוא התקול. (זרם דולק בלי אוויר קר הוא חשד לתקלת מזגן, #32.)

התקלה נפתחת ב-create_fault (kind="sensor"): פעם אחת לכל חיישן, התראה לאב הבית, והמזגן לא מסומן תקול.
"""

from datetime import datetime, timedelta

from api.settings import read_rule
from faults import create_fault
from presence_sensor import NO_AUTO_OFF_NOTE
from room_state import RUNNING_MIN_AMPS, RUNNING_MIN_TEMP_DROP

RULE = "BR-18b"
CONTROLLER = "controller"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _minutes(since, now):
    return int((now - datetime.fromisoformat(since)).total_seconds() // 60)


def _open(conn, room_id, sensor, description, now):
    result = create_fault(conn, "sensor", "auto", description, room_id=room_id, sensor=sensor,
                          timestamp=_iso(now))
    return [("sensor_fault", room_id, sensor)] if result["created"] else []


def _last_value(conn, room_id, ac_id, column, now):
    ac_clause = "ac_id IS NULL" if ac_id is None else "ac_id = ?"
    params = (room_id,) + (() if ac_id is None else (ac_id,)) + (_iso(now),)
    row = conn.execute(
        f"SELECT MAX(timestamp) AS t FROM sensor_readings WHERE room_id = ? AND {ac_clause} "
        f"AND {column} IS NOT NULL AND timestamp <= ?",
        params,
    ).fetchone()
    return row["t"]


def _room_sensors(conn, room_id):
    sensors = [("presence", None, "presence"), ("room_temp", None, "temperature")]
    for ac in conn.execute("SELECT id, has_current_sensor FROM acs WHERE room_id = ? ORDER BY id", (room_id,)):
        sensors.append((f"temp:{ac['id']}", ac["id"], "temperature"))
        if ac["has_current_sensor"]:
            sensors.append((f"current:{ac['id']}", ac["id"], "current_amps"))
    return sensors


def _silent_sensors(conn, room_id, now, limit):
    first = conn.execute(
        "SELECT MIN(timestamp) AS t FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND timestamp <= ?",
        (room_id, _iso(now)),
    ).fetchone()["t"]
    if first is None:
        return []
    done = []
    for name, ac_id, column in _room_sensors(conn, room_id):
        last = _last_value(conn, room_id, ac_id, column, now)
        since = last or first
        minutes = _minutes(since, now)
        if minutes >= limit:
            what = f"לא הגיע נתון {minutes} דקות" if last else f"לא הגיע ממנו אף נתון מאז {since[11:16]}"
            if name == "presence":
                what += f". {NO_AUTO_OFF_NOTE}"  # אישיו #30: אב הבית יודע שהכיבוי האוטומטי בחדר מושהה
            done += _open(conn, room_id, name, what, now)
    return done


def _silent_controllers(conn, now, limit):
    done = []
    cutoff = _iso(now - timedelta(minutes=limit))
    rows = conn.execute(
        "SELECT room_id, MAX(timestamp) AS t FROM sensor_readings WHERE ac_id IS NULL "
        "GROUP BY room_id HAVING MAX(timestamp) <= ?",
        (cutoff,),
    ).fetchall()
    for row in rows:
        minutes = _minutes(row["t"], now)
        done += _open(conn, row["room_id"], CONTROLLER,
                      f"הלוח של החדר לא שלח נתונים {minutes} דקות", now)
    return done


def _current_contradicts(conn, room_id, ac_id, now, limit):
    rows = conn.execute(
        "SELECT a.timestamp, a.current_amps, a.temperature AS near, r.temperature AS room "
        "FROM sensor_readings a JOIN sensor_readings r "
        "ON r.room_id = a.room_id AND r.timestamp = a.timestamp AND r.ac_id IS NULL "
        "WHERE a.ac_id = ? AND a.timestamp <= ? ORDER BY a.timestamp DESC",
        (ac_id, _iso(now)),
    ).fetchall()
    streak_start = None
    for row in rows:
        if None in (row["current_amps"], row["near"], row["room"]):
            break
        off_by_current = row["current_amps"] < RUNNING_MIN_AMPS
        cold_air = row["near"] <= row["room"] - RUNNING_MIN_TEMP_DROP
        if not (off_by_current and cold_air):
            break
        streak_start = row["timestamp"]
    if streak_start is None or _minutes(streak_start, now) < limit:
        return []
    return _open(conn, room_id, f"current:{ac_id}",
                 "חיישן הזרם אומר שהמזגן כבוי, אבל ליד המזגן יוצא אוויר קר. כנראה חיישן הזרם לא תקין",
                 now)


def run_sensor_health(conn, room_id, timestamp):
    """מריצים אחרי כל קריאת חיישנים. מחזירה רשימה של התקלות שנפתחו עכשיו."""
    rule = read_rule(conn, RULE)
    if not rule or not rule["is_active"]:
        return []
    limit = rule["params"].get("sensor_fault_after_min", 15)
    now = datetime.fromisoformat(str(timestamp).replace("Z", ""))
    if now.tzinfo is not None:
        now = now.replace(tzinfo=None)

    done = _silent_sensors(conn, room_id, now, limit)
    done += _silent_controllers(conn, now, limit)
    for ac in conn.execute("SELECT id FROM acs WHERE room_id = ? AND has_current_sensor = 1", (room_id,)):
        done += _current_contradicts(conn, room_id, ac["id"], now, limit)
    return done
