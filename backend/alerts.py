from datetime import datetime, timedelta

from mailer import send_urgent_alert_mail

KEEP_DAYS = 30

CARETAKER = "caretaker"
GRADE_SECRETARY = "grade_secretary"
MANAGEMENT = "management"
TARGETS = {CARETAKER, GRADE_SECRETARY, MANAGEMENT}

EVENING_RULE = "BR-20a"
DEFAULT_EVENING_ENDS = "07:00"

EMPTY_ROOM = "empty_room"
EMPTY_ROOM_MINUTES_TO_OFF = 10
# חדר ריק בלי שיעור אחרי שהתוקף של הדלקה מהלוח נגמר (#40). אותם כפתורים, בלי ספירה לאחור:
# המערכת לא מכבה לבד
BOARD_COMMAND_EXPIRED = "board_command_expired"
# סוגי ההתראות שאפשר להגיב להן ב"לכבות עכשיו" / "להשאיר פועל", והכלל שנרשם ביומן כשמכבים
RESPONSE_RULES = {EMPTY_ROOM: "BR-06", BOARD_COMMAND_EXPIRED: "BR-11"}

# סוגי ההתראות שתמיד דחופות (#120). זו הרשימה היחידה: הממשק מקבל מהשרת את is_urgent_type,
# והמייל (#121) נשלח לפיה. התראה שנוצרה עם urgent=True (#46) דחופה גם אם הסוג שלה לא כאן.
URGENT_TYPES = frozenset({
    EMPTY_ROOM,
    "fault_suspect",
    "sensor_fault",
    "room_all_faulty",
    "command_failed",
    "night_off_unverified",
    "timetable_unavailable",
    "presence_sensor_silent",
    "repair_failed",
})


def is_urgent_type(alert_type, urgent=False):
    """האם ההתראה דחופה: מקפיצה חלון, התראת דפדפן ומייל (#120, #121)."""
    return bool(urgent) or alert_type in URGENT_TYPES


class AlertError(ValueError):
    pass


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _room_of(conn, room_id, ac_id):
    if ac_id is not None:
        row = conn.execute(
            "SELECT r.* FROM acs a JOIN rooms r ON r.id = a.room_id WHERE a.id = ?", (ac_id,)
        ).fetchone()
        if row is None:
            raise AlertError(f"המזגן {ac_id} לא קיים")
        if room_id is not None and row["id"] != room_id:
            raise AlertError(f"המזגן {ac_id} לא נמצא בחדר {room_id}")
        return row
    if room_id is not None:
        row = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        if row is None:
            raise AlertError(f"החדר {room_id} לא קיים")
        return row
    return None


def _recipients(conn, targets, room):
    """user_id -> השורה שלה (id, role, email), כל נמענת פעם אחת."""
    users = []
    if CARETAKER in targets:
        users += conn.execute(
            "SELECT id, role, email FROM users WHERE role = 'caretaker' AND is_active = 1"
        ).fetchall()
    if MANAGEMENT in targets:
        users += conn.execute(
            "SELECT id, role, email FROM users WHERE role = 'management' AND is_active = 1"
        ).fetchall()
    if GRADE_SECRETARY in targets and room is not None and room["grade_id"] is not None:
        users += conn.execute(
            "SELECT id, role, email FROM users WHERE role = 'secretary' AND is_active = 1 AND grade_id = ?",
            (room["grade_id"],),
        ).fetchall()
    return {u["id"]: u for u in users}


def _evening_starts(conn, room, day):
    """הערב מתחיל אחרי השיעור האחרון באותו יום, לפי מערכת השעות.

    קודם השיעור האחרון בחדר עצמו. בחדר שאין בו שיעור באותו יום (למשל חדר מחשבים),
    השיעור האחרון בכל הסמינר. ביום בלי שיעורים בכלל אין "ערב" לפי שעת סיום.
    """
    query = "SELECT MAX(end_time) AS t FROM lessons WHERE date = ? AND is_cancelled = 0"
    if room is not None:
        row = conn.execute(query + " AND room_id = ?", (day, room["id"])).fetchone()
        if row["t"]:
            return row["t"][:5]
    row = conn.execute(query, (day,)).fetchone()
    return row["t"][:5] if row["t"] else None


def is_evening_for_room(conn, room, timestamp):
    rule = conn.execute("SELECT is_active FROM rules WHERE code = ?", (EVENING_RULE,)).fetchone()
    if rule is None or not rule["is_active"]:
        return False
    moment = datetime.fromisoformat(timestamp)
    hhmm = moment.strftime("%H:%M")
    row = conn.execute("SELECT value FROM settings WHERE key = 'evening_ends'").fetchone()
    ends = row["value"] if row else DEFAULT_EVENING_ENDS
    if hhmm < ends:
        return True
    starts = _evening_starts(conn, room, moment.date().isoformat())
    return starts is not None and hhmm >= starts


def create_alert(conn, alert_type, message, targets, room_id=None, ac_id=None,
                 is_evening=None, timestamp=None, urgent=False):
    """שומרת התראה לכל נמענת ומחזירה את המספרים שלהן.

    urgent=True: התראה דחופה (למשל שני המזגנים בחדר תקולים, #46). בממשק היא מסומנת "דחוף".
    גם התראה דחופה נשמרת בערב ברשימת "התראות הערב", כמו כל התראה (סעיף 6.5 באפיון).
    התראה דחופה (is_urgent_type) נשלחת גם במייל לכל נמענת שיש לה כתובת (#121), גם בערב.
    """
    targets = set(targets)
    unknown = targets - TARGETS
    if unknown or not targets:
        raise AlertError(f"נמענות לא מוכרות: {sorted(unknown)}")
    if not message or not message.strip():
        raise AlertError("להתראה חייבת להיות הודעה")

    room = _room_of(conn, room_id, ac_id)
    if room is not None:
        room_id = room["id"]
    timestamp = timestamp or _now()
    if is_evening is None:
        is_evening = is_evening_for_room(conn, room, timestamp)

    ids = []
    recipients = _recipients(conn, targets, room)
    for user_id, user in recipients.items():
        cur = conn.execute(
            "INSERT INTO alerts (timestamp, type, room_id, ac_id, recipient_role, recipient_user_id, "
            "message, is_evening, is_urgent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (timestamp, alert_type, room_id, ac_id, user["role"], user_id, message.strip(),
             1 if is_evening else 0, 1 if urgent else 0),
        )
        ids.append(cur.lastrowid)

    if is_urgent_type(alert_type, urgent):
        addresses = [u["email"] for u in recipients.values() if u["email"]]
        send_urgent_alert_mail(addresses, message.strip(), room_id, timestamp)

    cutoff = (datetime.fromisoformat(timestamp) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM alerts WHERE timestamp < ?", (cutoff,))
    return ids


def set_outcome(conn, alert_ids, outcome):
    if not outcome or not outcome.strip():
        raise AlertError("צריך לכתוב מה קרה בסוף")
    ids = list(alert_ids)
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    cur = conn.execute(f"UPDATE alerts SET outcome = ? WHERE id IN ({marks})", (outcome.strip(), *ids))
    return cur.rowcount


def _since(now, days=KEEP_DAYS):
    now = datetime.fromisoformat(now) if now else datetime.now()
    return (now - timedelta(days=days)).isoformat(timespec="seconds")


def alerts_for_user(conn, user_id, unread_only=False, limit=100, now=None):
    sql = "SELECT * FROM alerts WHERE recipient_user_id = ? AND timestamp >= ?"
    params = [user_id, _since(now)]
    if unread_only:
        sql += " AND is_read = 0"
    sql += " ORDER BY timestamp DESC, id DESC LIMIT ?"
    params.append(limit)
    return [dict(r) for r in conn.execute(sql, params)]


def unread_count(conn, user_id, now=None):
    row = conn.execute(
        "SELECT COUNT(*) n FROM alerts WHERE recipient_user_id = ? AND is_read = 0 AND timestamp >= ?",
        (user_id, _since(now)),
    ).fetchone()
    return row["n"]


def mark_read(conn, alert_id, user_id):
    cur = conn.execute(
        "UPDATE alerts SET is_read = 1 WHERE id = ? AND recipient_user_id = ?", (alert_id, user_id)
    )
    return cur.rowcount == 1


def same_event_ids(conn, alert):
    rows = conn.execute(
        "SELECT id FROM alerts WHERE timestamp = ? AND type = ? AND message = ? "
        "AND room_id IS ? AND ac_id IS ?",
        (alert["timestamp"], alert["type"], alert["message"], alert["room_id"], alert["ac_id"]),
    ).fetchall()
    return [r["id"] for r in rows]
