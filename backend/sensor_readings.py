from datetime import datetime, timedelta
from urllib.parse import urlsplit

KEEP_DAYS = 365
STALE_MINUTES = 15


class ReadingError(Exception):
    pass


def _parse_time(value):
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        raise ReadingError(f"זמן לא תקין: {value}") from None


def _to_int_bool(value):
    if value is None:
        return None
    return 1 if value else 0


def _valid_board_url(url):
    """כתובת http תקינה של לוח, עם שם מחשב ופורט מספרי (אם יש). כתובת פגומה לא נשמרת."""
    try:
        parts = urlsplit(url)
        _ = parts.port  # זורק ValueError על פורט לא מספרי
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def save_message(conn, message):
    room_id = str(message.get("room_id", ""))
    room = conn.execute("SELECT id FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if room is None:
        raise ReadingError(f"החדר {room_id} לא קיים")

    stamp = _parse_time(message.get("timestamp"))
    timestamp = stamp.isoformat(timespec="seconds")

    room_acs = {r["id"] for r in conn.execute("SELECT id FROM acs WHERE room_id = ?", (room_id,))}
    acs = message.get("acs") or []
    for ac in acs:
        if ac.get("ac_id") not in room_acs:
            raise ReadingError(f"המזגן {ac.get('ac_id')} לא שייך לחדר {room_id}")

    command_url = message.get("command_url")
    if command_url and _valid_board_url(str(command_url)):
        conn.execute("UPDATE rooms SET command_url = ? WHERE id = ?", (str(command_url).rstrip("/"), room_id))

    conn.execute(
        "INSERT INTO sensor_readings (timestamp, room_id, ac_id, presence, temperature, current_amps) "
        "VALUES (?, ?, NULL, ?, ?, NULL)",
        (timestamp, room_id, _to_int_bool(message.get("presence")), message.get("room_temp")),
    )
    for ac in acs:
        conn.execute(
            "INSERT INTO sensor_readings (timestamp, room_id, ac_id, presence, temperature, current_amps) "
            "VALUES (?, ?, ?, NULL, ?, ?)",
            (timestamp, room_id, ac["ac_id"], ac.get("temp_near_ac"), ac.get("current_amps")),
        )

    cutoff = (stamp - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM sensor_readings WHERE timestamp < ?", (cutoff,))
    return 1 + len(acs)


def latest_time(conn):
    row = conn.execute("SELECT MAX(timestamp) t FROM sensor_readings").fetchone()
    return datetime.fromisoformat(row["t"]) if row["t"] else None


def current_time(conn):
    """השעה של המערכת: הקריאה האחרונה של החיישנים (השעון של הסימולטור), ואם אין – השעה במחשב."""
    return latest_time(conn) or datetime.now()


def controllers_status(conn, room_ids, now=None):
    now = now or latest_time(conn)
    last_by_room = {
        r["room_id"]: r["t"]
        for r in conn.execute(
            "SELECT room_id, MAX(timestamp) t FROM sensor_readings WHERE ac_id IS NULL GROUP BY room_id"
        )
    }
    result = []
    for room_id in room_ids:
        last = last_by_room.get(room_id)
        if last is None or now is None:
            minutes = None
            stale = True
        else:
            minutes = int((now - datetime.fromisoformat(last)).total_seconds() // 60)
            stale = minutes >= STALE_MINUTES
        result.append({
            "room_id": room_id,
            "last_reading": last,
            "minutes_since": minutes,
            "is_stale": stale,
        })
    return result
