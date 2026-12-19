"""השלט בכיתה גובר (אישיו #28, FR-29, BR-17, BR-13).

1. שינוי בשלט בזמן שיעור: המערכת לא מתערבת עד סוף השיעור, רק רושמת ביומן
   (את הרישום עושה detect_remote_changes ב-commands.py, עם המקור "שלט").
   כללים שמדליקים מזגן בזמן שיעור שואלים את remote_change_in_lesson לפני שהם פועלים.
   כך תלמידה שכיבתה בשלט ב-10:20 נשארת עם מזגן כבוי עד סוף השיעור: בלי פקודה חוזרת ובלי "חשד לתקלה".
2. BR-17: מזגן שהודלק בשלט (קירור או חימום) נשאר דולק כל עוד יש נוכחות, ונכבה 15 דקות אחרי שהחדר התרוקן.
3. BR-13: מזגן שהודלק בשלט בחדר ריק בלי שיעור נכבה אחרי 15 דקות, עם התראה לאב הבית.

בזמן שיעור, חדר שהתרוקן מטופל ב-BR-06 (empty_room.py, אישיו #21): התראה אחרי 5 דקות וכיבוי אחרי 15.
כאן מטפלים רק במה שקורה מחוץ לשיעור. מזגן שנשאר דולק מהשיעור (לא בשלט) מטופל בהפסקות, BR-08
(breaks.py, אישיו #43), שלא נוגע במזגן שהודלק בשלט. מזגן שהגנה על חדר מחשבים (#39) מחזיקה דולק לא נכבה כאן.

רץ אחרי כל קריאת חיישנים מחדר, לפי הזמן שלה. כלל שכבוי במסך הכללים לא פועל.
במצב "מעקב בלבד" רק נרשם "הייתי עושה..." (send_command מטפלת בזה), ולא חוזרים על זה בכל קריאה.
"""

from datetime import datetime

from alerts import CARETAKER, create_alert
from api.settings import read_rule
from commands import send_command
from computer_room_protection import acs_kept_on
from empty_room import current_lesson, empty_since

REMOTE_RULE = "BR-17"
EMPTY_ROOM_RULE = "BR-13"
REMOTE_ON_EMPTY_ROOM_ALERT = "remote_on_empty_room"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _now(timestamp):
    now = datetime.fromisoformat(str(timestamp).replace("Z", ""))
    return now.replace(tzinfo=None) if now.tzinfo is not None else now


def _lesson_start(lesson):
    return f"{lesson['date']}T{lesson['start_time']}:00"


def remote_change_in_lesson(conn, room_id, now):
    """True כשמישהי שינתה מזגן בחדר בשלט מאז שהשיעור הנוכחי התחיל.

    עד סוף השיעור המערכת לא מתערבת: כללים שמדליקים או מכבים בזמן שיעור (למשל BR-03) לא פועלים.
    """
    lesson = current_lesson(conn, room_id, now)
    if lesson is None:
        return False
    row = conn.execute(
        "SELECT 1 FROM decisions d JOIN acs a ON a.id = d.ac_id WHERE a.room_id = ? AND d.source = 'remote' "
        "AND d.would_do = 0 AND d.timestamp >= ? AND d.timestamp <= ? LIMIT 1",
        (room_id, _lesson_start(lesson), _iso(now)),
    ).fetchone()
    return row is not None


def _remote_on_time(conn, ac_id):
    """מתי המזגן הודלק בשלט, אם זה המצב שלו עכשיו לפי היומן. אחרת None."""
    last = conn.execute(
        "SELECT action, source, timestamp FROM decisions WHERE ac_id = ? AND action IN ('on', 'off') "
        "AND would_do = 0 ORDER BY timestamp DESC, id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()
    if last is None or last["action"] != "on" or last["source"] != "remote":
        return None
    return datetime.fromisoformat(last["timestamp"])


def _already_handled(conn, ac_id, since):
    """כבר כיבינו (או רשמנו "הייתי עושה...") את המזגן הזה מאז שהודלק בשלט."""
    row = conn.execute(
        "SELECT 1 FROM decisions WHERE ac_id = ? AND action = 'off' AND rule_code IN (?, ?) AND timestamp >= ?",
        (ac_id, REMOTE_RULE, EMPTY_ROOM_RULE, _iso(since)),
    ).fetchone()
    return row is not None


def _someone_was_there(conn, room_id, since, now):
    """האם הייתה נוכחות בחדר מאז שהמזגן הודלק בשלט (אז זה BR-17, ולא BR-13)."""
    row = conn.execute(
        "SELECT 1 FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND presence = 1 "
        "AND timestamp >= ? AND timestamp <= ? LIMIT 1",
        (room_id, _iso(since), _iso(now)),
    ).fetchone()
    return row is not None


def _active(conn, code):
    rule = read_rule(conn, code)
    return rule if rule and rule["is_active"] else None


def run_remote_rules(conn, room_id, timestamp):
    """מריצים אחרי כל קריאה מחדר. מחזירה רשימה של מה שנעשה: [(ac_id, action, rule_code), ...]."""
    now = _now(timestamp)
    if current_lesson(conn, room_id, now) is not None:
        return []  # בזמן שיעור: לא מתערבים בשלט. חדר ריק בשיעור מטופל ב-BR-06

    since_empty = empty_since(conn, room_id, now)
    if since_empty is None:
        return []  # יש נוכחות, או שחיישן הנוכחות לא שלח נתון: לא מכבים

    done = []
    kept_on = acs_kept_on(conn)  # הגנה על חדר מחשבים (#39) גוברת: לא מכבים מזגן שהיא מחזיקה דולק
    acs = conn.execute("SELECT id, tag FROM acs WHERE room_id = ? AND is_on = 1 ORDER BY id", (room_id,))
    for ac in acs.fetchall():
        if ac["id"] in kept_on:
            continue
        turned_on = _remote_on_time(conn, ac["id"])
        if turned_on is None or _already_handled(conn, ac["id"], turned_on):
            continue
        # BR-13 רק כשהודלק בחדר ריק בלי שיעור. הודלק בזמן שיעור, או שהייתה נוכחות מאז: BR-17
        was_there = (current_lesson(conn, room_id, turned_on) is not None
                     or _someone_was_there(conn, room_id, turned_on, now))
        code = REMOTE_RULE if was_there else EMPTY_ROOM_RULE
        rule = _active(conn, code)
        if rule is None:
            continue
        minutes = rule["params"].get("remote_on_off_after_empty_min" if was_there else "off_after_min", 15)
        empty_min = (now - max(since_empty, turned_on)).total_seconds() / 60
        if empty_min < minutes:
            continue

        if was_there:
            reason = f"הודלק בשלט, והחדר ריק כבר {int(empty_min)} דקות"
        else:
            reason = f"הודלק בשלט בחדר ריק בלי שיעור, ועברו {int(empty_min)} דקות"
        result = send_command(conn, ac["id"], "off", reason, "auto", rule_code=code)
        if not was_there and not result["monitoring_only"]:
            create_alert(
                conn, REMOTE_ON_EMPTY_ROOM_ALERT,
                f"המזגן {ac['tag']} בחדר {room_id} הודלק בשלט בחדר ריק בלי שיעור, וכובה אחרי {int(empty_min)} דקות",
                [CARETAKER], room_id=room_id, ac_id=ac["id"], timestamp=_iso(now),
            )
        done.append((ac["id"], "off", code))
    return done
