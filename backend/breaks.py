"""הפסקות, סוף היום ונוכחות בלי שיעור (אישיו #43, FR-07, BR-08).

רץ אחרי כל קריאת חיישנים מחדר, לפי הזמן שלה, כשאין שיעור בחדר (בזמן שיעור: חדר ריק, #21):
1. הפסקה קצרה (עד short_break_max_min, 15 דקות): לא עושים כלום, המזגן נשאר דולק.
2. הפסקה ארוכה: החיישן מחליט. יש בנות: נשאר דולק. החדר ריק: נכבה.
3. אחרי השיעור האחרון של היום בחדר:
   - החדר ריק: נכבה.
   - בנות נשארו (עדיין בחדר short_break_max_min דקות אחרי סוף השיעור): לא מכבים, והתראה למזכירת השנתון
     ולאב הבית. כשהחדר מתרוקן, נכבה אחרי stayed_off_after_min (15) דקות.
4. נוכחות בלי שיעור (למשל קבוצת לימוד): לא מדליקים כלום, רק התראה למזכירת השנתון ולאב הבית,
   שיכולות לשלוח פקודה מהלוח. התראה אחת לכל פעם שמישהי נכנסת. בערב ההתראה נשמרת ב"התראות הערב".
   לא נחשב "בלי שיעור": הפסקה, short_break_max_min הדקות שלפני שיעור (הבנות מגיעות),
   ו-short_break_max_min הדקות שאחרי השיעור האחרון (יוצאות, או חוזרות לרגע).

מה מכבים: רק מזגן שנשאר דולק מהשיעור. לא נוגעים במזגן ש:
- הודלק בשלט (BR-17, "השלט בכיתה גובר", אישיו #28),
- הודלק מהלוח בתוך תוקף הפקודה (BR-11),
- הודלק אחרי שהשיעור נגמר (למשל קירור מראש לשיעור הבא, #20, או הגנה על חדר מחשבים, #39).
חיישן נוכחות בלי נתון: לא עושים כלום (#30).
"""

from datetime import datetime, timedelta

from alerts import CARETAKER, GRADE_SECRETARY, create_alert
from api.settings import read_rule
from commands import send_command
from computer_room_protection import acs_kept_on
from room_state import room_state

RULE = "BR-08"
PANEL_RULE = "BR-11"
STAYED = "stayed_after_lessons"
NO_LESSON = "presence_no_lesson"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _local(timestamp):
    moment = datetime.fromisoformat(str(timestamp).replace("Z", ""))
    return moment.replace(tzinfo=None)


def _at(day, hhmm):
    return datetime.fromisoformat(f"{day}T{hhmm}:00")


# ---------- השיעורים והנוכחות ----------

def lessons_today(conn, room_id, day):
    """השיעורים של היום בחדר שלא בוטלו, לפי שעה: [(התחלה, סוף)]."""
    rows = conn.execute(
        "SELECT start_time, end_time FROM lessons WHERE room_id = ? AND date = ? AND is_cancelled = 0 "
        "ORDER BY start_time",
        (room_id, day.isoformat()),
    ).fetchall()
    return [(_at(day, r["start_time"]), _at(day, r["end_time"])) for r in rows]


def _presence_now(conn, room_id, now):
    """True / False מהקריאה האחרונה עד now, או None כשאין נתון."""
    row = conn.execute(
        "SELECT presence FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND timestamp <= ? "
        "ORDER BY timestamp DESC, id DESC LIMIT 1",
        (room_id, _iso(now)),
    ).fetchone()
    if row is None or row["presence"] is None:
        return None
    return bool(row["presence"])


def _same_since(conn, room_id, now, present):
    """ממתי הנוכחות בחדר היא present ברציפות (הקריאה הראשונה ברצף)."""
    rows = conn.execute(
        "SELECT timestamp, presence FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND timestamp <= ? "
        "ORDER BY timestamp DESC, id DESC",
        (room_id, _iso(now)),
    ).fetchall()
    since = None
    for row in rows:
        if row["presence"] is None or bool(row["presence"]) != present:
            break
        since = row["timestamp"]
    return datetime.fromisoformat(since) if since else None


def _was_present_between(conn, room_id, start, end):
    row = conn.execute(
        "SELECT 1 FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND presence = 1 "
        "AND timestamp >= ? AND timestamp <= ? LIMIT 1",
        (room_id, _iso(start), _iso(end)),
    ).fetchone()
    return row is not None


# ---------- התראות ----------

def _alert_once(conn, alert_type, room_id, since, message, now):
    """התראה אחת לכל רצף נוכחות: לא שולחים שוב אם כבר נשלחה מאז since."""
    sent = conn.execute(
        "SELECT 1 FROM alerts WHERE type = ? AND room_id = ? AND timestamp >= ? LIMIT 1",
        (alert_type, room_id, _iso(since)),
    ).fetchone()
    if sent:
        return []
    create_alert(conn, alert_type, message, [GRADE_SECRETARY, CARETAKER], room_id=room_id, timestamp=_iso(now))
    return [(alert_type, room_id)]


def _no_lesson_alert(conn, room_id, now):
    since = _same_since(conn, room_id, now, True)
    return _alert_once(
        conn, NO_LESSON, room_id, since,
        f"יש נוכחות בחדר {room_id} בלי שיעור. המערכת לא מדליקה מזגן לבד: אפשר לשלוח פקודה מהלוח.",
        now,
    )


# ---------- כיבוי ----------

def _last_on_off(conn, ac_id):
    return conn.execute(
        "SELECT * FROM decisions WHERE ac_id = ? AND action IN ('on', 'off') ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()


def _left_on_from_lesson(conn, ac_id, lesson_end, now):
    """המזגן דולק כי נשאר מהשיעור, ולא כי מישהי הדליקה אותו בכוונה."""
    last = _last_on_off(conn, ac_id)
    if last is None:
        return True  # אין החלטה ביומן: כמו בכיבוי של חדר ריק (#21)
    if last["action"] != "on":
        return False  # היומן אומר כבוי והחיישנים אומרים דולק: כנראה הדלקה בשלט שעוד לא נרשמה
    if last["source"] == "remote":
        return False  # BR-17: השלט בכיתה גובר
    if last["timestamp"] >= _iso(lesson_end):
        return False  # הודלק אחרי השיעור: קירור מראש, הגנה על חדר מחשבים, פקודה מהלוח
    if last["source"] == "dashboard":
        valid = read_rule(conn, PANEL_RULE)["params"].get("valid_min", 60)
        if datetime.fromisoformat(last["timestamp"]) + timedelta(minutes=valid) > now:
            return False  # BR-11: פקודה מהלוח עדיין בתוקף
    return True


def _already_handled(conn, ac_id, since):
    """כבר החלטנו לכבות את המזגן הזה מאז since (גם "הייתי עושה..." במעקב בלבד), או שיש פקודה בדרך."""
    pending = conn.execute(
        "SELECT 1 FROM commands WHERE ac_id = ? AND status = 'pending'", (ac_id,)
    ).fetchone()
    if pending:
        return True
    decided = conn.execute(
        "SELECT 1 FROM decisions WHERE ac_id = ? AND rule_code = ? AND action = 'off' AND timestamp >= ?",
        (ac_id, RULE, _iso(since)),
    ).fetchone()
    return decided is not None


def _turn_off(conn, room, lesson_end, now, reason):
    kept_on = acs_kept_on(conn)
    done = []
    for ac in room_state(conn, room, now)["acs"]:
        if not ac["running"] or ac["id"] in kept_on:
            continue
        if not _left_on_from_lesson(conn, ac["id"], lesson_end, now):
            continue
        if _already_handled(conn, ac["id"], lesson_end):
            continue
        send_command(conn, ac["id"], "off", reason, "auto", rule_code=RULE)
        done.append(("off", ac["id"]))
    return done


# ---------- הכלל ----------

def run_breaks(conn, room_id, timestamp):
    """מריצים אחרי כל קריאה מחדר. מחזירה רשימה של מה שנעשה (לבדיקות ולהדגמה)."""
    now = _local(timestamp)
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if room is None:
        return []
    lessons = lessons_today(conn, room_id, now.date())
    if any(start <= now < end for start, end in lessons):
        return []  # בזמן שיעור: חדר ריק וחזרה לחדר (#21)
    present = _presence_now(conn, room_id, now)
    if present is None:
        return []  # אין נתון מחיישן הנוכחות (#30)

    rule = read_rule(conn, RULE)
    params = rule["params"]
    short_break = params.get("short_break_max_min", 15)
    previous = max((end for _, end in lessons if end <= now), default=None)
    upcoming = min((start for start, _ in lessons if start > now), default=None)

    if previous is not None and upcoming is not None:  # הפסקה
        gap_min = (upcoming - previous).total_seconds() / 60
        if present or gap_min <= short_break or not rule["is_active"]:
            return []
        return _turn_off(conn, room, previous, now, f"הפסקה ארוכה ({int(gap_min)} דקות) והחדר ריק")

    if previous is not None:  # אחרי השיעור האחרון
        grace_end = previous + timedelta(minutes=short_break)
        if present:
            since = _same_since(conn, room_id, now, True)
            if now < grace_end:
                return []  # עוד מתארגנות לצאת, או חזרו לרגע (למשל לקחת משהו ששכחו)
            if since > previous:
                return _no_lesson_alert(conn, room_id, now)  # נכנסו אחרי שהחדר התרוקן
            off_after = params.get("stayed_off_after_min", 15)
            running = any(ac["running"] for ac in room_state(conn, room, now)["acs"])
            what = (f"המזגן נשאר דולק כל עוד יש נוכחות, ונכבה {off_after} דקות אחרי שהחדר מתרוקן."
                    if running else "אין מזגן דולק בחדר.")
            return _alert_once(
                conn, STAYED, room_id, since, f"בחדר {room_id} יש בנות אחרי השיעור האחרון. {what}", now,
            )
        if not rule["is_active"]:
            return []
        if _was_present_between(conn, room_id, grace_end, now):  # בנות נשארו ויצאו
            empty_since = _same_since(conn, room_id, now, False)
            off_after = params.get("stayed_off_after_min", 15)
            empty_min = (now - empty_since).total_seconds() / 60
            if empty_min < off_after:
                return []
            return _turn_off(conn, room, previous, now,
                             f"הבנות שנשארו אחרי השיעור האחרון יצאו, והחדר ריק {int(empty_min)} דקות")
        return _turn_off(conn, room, previous, now, "השיעור האחרון נגמר והחדר ריק")

    # לפני השיעור הראשון, או יום בלי שיעורים בחדר
    if not present:
        return []
    if upcoming is not None and upcoming - now <= timedelta(minutes=short_break):
        return []  # הבנות מגיעות לשיעור
    return _no_lesson_alert(conn, room_id, now)
