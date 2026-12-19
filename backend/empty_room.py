"""חדר ריק וחזרה לחדר (אישיו #21, FR-05, FR-06, BR-06, BR-07, BR-21).

רץ אחרי כל קריאת חיישנים מחדר, לפי הזמן שלה (כמו כיבוי הלילה של #22):
1. יש שיעור, עברו 15 הדקות הראשונות שלו, והחדר ריק 5 דקות: התראת "חדר ריק" לאב הבית ולמזכירת השנתון.
2. ריק 15 דקות, ואף אחת לא לחצה "להשאיר פועל": המזגנים הדולקים נכבים.
3. הבנות חזרו והשיעור עוד נמשך: נדלק שוב רק מזגן שכובה בגלל החדר הריק
   (כיבוי אוטומטי, או "לכבות עכשיו" מההתראה). מזגן שכובה בשלט לא נדלק.

השיעורים נקראים רק דרך current_lesson, מטבלת lessons (שאישיו #9 ממלאת).
חיישן נוכחות שלא שלח נתון: לא עושים כלום (אישיו #30).

פקודה מהלוח בתוקף (BR-11, אישיו #40): לא נוגעים במזגן הזה. כשכל המזגנים שאפשר לכבות בחדר
בשליטת הלוח, גם לא שולחים התראה. כשהתוקף נגמר, סופרים את הזמן שהחדר ריק מסוף התוקף.
"""

from datetime import datetime, timedelta

from alerts import CARETAKER, EMPTY_ROOM, GRADE_SECRETARY, create_alert, same_event_ids, set_outcome
from api.settings import read_rule
from board_command import board_command_ended, rules_may_act
from commands import send_command
from room_state import room_state

RULE = "BR-06"
RETURN_RULE = "BR-07"
KEEP_ON_RULE = "BR-21"
KEEP_ON_PREFIX = "הושאר פועל"
AUTO_OFF_OUTCOME = "כובה אוטומטית אחרי 15 דקות"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def current_lesson(conn, room_id, now):
    """השיעור שמתקיים עכשיו בחדר (שורה מ-lessons), או None."""
    hhmm = now.strftime("%H:%M")
    return conn.execute(
        "SELECT * FROM lessons WHERE room_id = ? AND date = ? AND is_cancelled = 0 "
        "AND start_time <= ? AND end_time > ? ORDER BY start_time LIMIT 1",
        (room_id, now.date().isoformat(), hhmm, hhmm),
    ).fetchone()


def _lesson_start(lesson):
    return datetime.fromisoformat(f"{lesson['date']}T{lesson['start_time']}:00")


def empty_since(conn, room_id, now):
    """ממתי החדר ריק ברציפות, לפי הקריאות. None אם יש נוכחות עכשיו או שאין נתון."""
    rows = conn.execute(
        "SELECT timestamp, presence FROM sensor_readings "
        "WHERE room_id = ? AND ac_id IS NULL AND timestamp <= ? ORDER BY timestamp DESC",
        (room_id, _iso(now)),
    ).fetchall()
    since = None
    for row in rows:
        if row["presence"] is None:
            break
        if row["presence"]:
            break
        since = row["timestamp"]
    return datetime.fromisoformat(since) if since else None


def _present_now(conn, room_id, now):
    row = conn.execute(
        "SELECT presence FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND timestamp <= ? "
        "ORDER BY timestamp DESC LIMIT 1",
        (room_id, _iso(now)),
    ).fetchone()
    return row is not None and row["presence"] == 1


def _alert_since(conn, room_id, since):
    return conn.execute(
        "SELECT * FROM alerts WHERE type = ? AND room_id = ? AND timestamp >= ? ORDER BY id LIMIT 1",
        (EMPTY_ROOM, room_id, _iso(since)),
    ).fetchone()


def _kept_on(conn, room_id, lesson):
    row = conn.execute(
        "SELECT 1 FROM alerts WHERE type = ? AND room_id = ? AND timestamp >= ? AND outcome LIKE ?",
        (EMPTY_ROOM, room_id, _iso(_lesson_start(lesson)), KEEP_ON_PREFIX + "%"),
    ).fetchone()
    return row is not None


def _last_on_off(conn, ac_id):
    return conn.execute(
        "SELECT * FROM decisions WHERE ac_id = ? AND action IN ('on', 'off') ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()


def _turned_off_for_empty_room(conn, ac_id, since):
    last = _last_on_off(conn, ac_id)
    return (last is not None and last["action"] == "off" and last["rule_code"] == RULE
            and not last["would_do"] and last["timestamp"] >= _iso(since))


def _board_only(acs, free):
    """יש בחדר מזגן בשליטת הלוח (BR-11), ואין מזגן דולק אחר ש-BR-06 יכול לכבות."""
    return len(free) < len(acs) and not any(ac["running"] for ac in free)


def run_empty_room(conn, room_id, timestamp):
    """מריצים אחרי כל קריאה מחדר. מחזירה רשימה של מה שנעשה (לבדיקות ולהדגמה)."""
    rule = read_rule(conn, RULE)
    if not rule or not rule["is_active"]:
        return []
    params = rule["params"]
    now = datetime.fromisoformat(str(timestamp).replace("Z", ""))
    if now.tzinfo is not None:
        now = now.replace(tzinfo=None)

    lesson = current_lesson(conn, room_id, now)
    if lesson is None:
        return []
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if room is None:
        return []

    if _present_now(conn, room_id, now):
        return _turn_back_on(conn, room, lesson)

    grace_end = _lesson_start(lesson) + timedelta(minutes=params.get("grace_first_min", 15))
    if now < grace_end:
        return []
    since = empty_since(conn, room_id, now)
    if since is None:
        return []
    acs = room_state(conn, room, now)["acs"]
    free = [ac for ac in acs if rules_may_act(conn, ac["id"], now)]
    if _board_only(acs, free):
        return []
    since = max(since, grace_end)
    board_end = board_command_ended(conn, [ac["id"] for ac in free if ac["running"]], now)
    if board_end is not None:
        since = max(since, board_end)  # הכלל מתחיל לספור מסוף התוקף של הפקודה מהלוח
    empty_min = (now - since).total_seconds() / 60

    done = []
    alert = _alert_since(conn, room_id, since)
    if alert is None and empty_min >= params.get("alert_after_min", 5):
        off_after = params.get("off_after_min", 15) - params.get("alert_after_min", 5)
        create_alert(
            conn, EMPTY_ROOM,
            f"חדר {room_id} ריק {int(empty_min)} דקות בזמן שיעור. "
            f"המזגנים ייכבו בעוד {off_after} דקות",
            [CARETAKER, GRADE_SECRETARY], room_id=room_id, timestamp=_iso(now),
        )
        alert = _alert_since(conn, room_id, since)
        done.append(("alert", room_id))

    if empty_min < params.get("off_after_min", 15) or _kept_on(conn, room_id, lesson):
        return done

    turned_off = []
    for ac in free:
        if not ac["running"] or _turned_off_for_empty_room(conn, ac["id"], since):
            continue
        send_command(conn, ac["id"], "off", f"החדר ריק {int(empty_min)} דקות בזמן שיעור",
                     "auto", rule_code=RULE)
        turned_off.append(ac["id"])
        done.append(("off", ac["id"]))
    if alert is not None and not alert["outcome"] and turned_off:
        set_outcome(conn, same_event_ids(conn, alert), AUTO_OFF_OUTCOME)
    return done


def _turn_back_on(conn, room, lesson):
    rule = read_rule(conn, RETURN_RULE)
    if not rule or not rule["is_active"]:
        return []
    done = []
    lesson_start = _lesson_start(lesson)
    for ac in room_state(conn, room)["acs"]:
        if _turned_off_for_empty_room(conn, ac["id"], lesson_start):
            send_command(conn, ac["id"], "on", "הבנות חזרו לחדר והשיעור עוד נמשך",
                         "auto", rule_code=RETURN_RULE)
            done.append(("on", ac["id"]))
    return done
