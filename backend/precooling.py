"""קירור מראש לפי תחזית מזג האוויר (אישיו #20, FR-04, BR-01 עד BR-03, טמפרטורת יעד BR-05).

רץ אחרי כל קריאת חיישנים מחדר, לפי הזמן של הקריאה (כמו כיבוי הלילה של #22 ו-BR-10 של #39).
לפני הכול: אם עברה שעה מהמשיכה הקודמת, מושכים תחזית חדשה (weather.py).

הטמפרטורה בחוץ של שיעור = התחזית לשעה שבה השיעור מתחיל (שיעור ב-08:50 → התחזית של 08:00).
- BR-01: מעל outside_min (30°): acs (2) מזגנים, minutes_before (15) דקות לפני השיעור.
- BR-02: בין outside_min ל-outside_max (26° עד 30°, כולל): מזגן אחד, 10 דקות לפני.
- BR-03: מתחת ל-outside_below (26°): אין קירור מראש. בזמן השיעור, כשבחדר יותר מ-
  turn_on_in_lesson_above (24°) ואף מזגן לא דולק, מדליקים מזגן אחד.
  גם כשאין תחזית לשעה הזאת (המשיכה נכשלה) עובדים כך, כי אז לא יודעים שחם.
- כל ההדלקות: קירור לטמפרטורת היעד cool_setpoint של BR-05 (24°).

מזגנים: קודם הראשי, ומזגן תקול (status = faulty) לא נבחר. מזגן שכבר דולק לפי היומן נספר.
פעם אחת לכל שיעור: אם מישהי כיבתה בשלט אחרי הקירור מראש, לא מדליקים שוב.
אם מישהי שינתה מזגן בשלט בזמן השיעור, BR-03 לא מדליק עד סוף השיעור (אישיו #28).
גם הקירור מראש לשיעור הבא מחכה לסוף השיעור הזה (נמצא בבדיקה הכוללת, #49).

מערכת השעות (אישיו #9) מגיעה לטבלה lessons. הקוד קורא ממנה בכל ריצה רק את השיעורים של היום
שלא בוטלו (is_cancelled = 0), ולכן שיעור שבוטל לא מקבל קירור. שיעור שבוטל אחרי שהקירור מראש
כבר התחיל: המזגנים שהקירור מראש הדליק נכבים.
במצב "מעקב בלבד" רק נרשם ביומן "הייתי עושה..." (send_command מטפלת בזה).
כלל שכבוי במסך הכללים לא פועל.
כמה דקות לפני השיעור להתחיל: הזמן הקבוע של הכלל, או כשההגדרה precool_learning דולקת, הזמן שהחדר למד (precool_learning.py).
מזגן שכובה מהלוח בתוך התוקף (BR-11, אישיו #40) לא נבחר: מדליקים מזגן אחר בחדר, אם יש.
"""

from datetime import datetime, time, timedelta

from api.settings import read_rule
from board_command import rules_may_act
from commands import send_command
from precool_learning import PRECOOL_RULES, minutes_before
from remote_control import remote_change_in_lesson
from weather import outside_temp_at, refresh_forecast

IN_LESSON_RULE = "BR-03"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _at(day, hhmm):
    return datetime.combine(day, time.fromisoformat(hhmm))


def todays_lessons(conn, room_id, day):
    """השיעורים של החדר בתאריך day שלא בוטלו, לפי שעת ההתחלה."""
    return conn.execute(
        "SELECT start_time, end_time, subject FROM lessons "
        "WHERE room_id = ? AND date = ? AND is_cancelled = 0 ORDER BY start_time",
        (room_id, day.isoformat()),
    ).fetchall()


def precool_plan(conn, outside):
    """(קוד הכלל, כמה מזגנים, כמה דקות לפני) לפי הטמפרטורה בחוץ, או None כשאין קירור מראש."""
    if outside is None:
        return None
    very_hot, hot = read_rule(conn, "BR-01"), read_rule(conn, "BR-02")
    if outside > very_hot["params"]["outside_min"]:
        rule = very_hot
    elif hot["params"]["outside_min"] <= outside <= hot["params"]["outside_max"]:
        rule = hot
    else:
        return None
    if not rule["is_active"]:
        return None
    return rule["code"], rule["params"]["acs"], rule["params"]["minutes_before"]


def _room_acs(conn, room_id):
    """המזגנים שאפשר להדליק, קודם הראשי."""
    return conn.execute(
        "SELECT id, is_on FROM acs WHERE room_id = ? AND status != 'faulty' ORDER BY is_main DESC, id",
        (room_id,),
    ).fetchall()


def _may_turn_on(conn, acs, now):
    """המזגנים הכבויים שהכללים יכולים להדליק: לא אלה שכובו מהלוח בתוך התוקף (BR-11)."""
    return [ac["id"] for ac in acs if not ac["is_on"] and rules_may_act(conn, ac["id"], now)]


def _setpoint(conn):
    return read_rule(conn, "BR-05")["params"]["cool_setpoint"]


def _turn_on(conn, ac_id, rule_code, reason):
    send_command(conn, ac_id, "on", reason, "auto", rule_code=rule_code, setpoint=_setpoint(conn), mode="cool")
    return (ac_id, "on")


def _done_since(conn, room_id, rule_codes, since):
    """המזגנים בחדר שאחד הכללים כבר הדליק מאז since (גם "הייתי עושה...")."""
    marks = ",".join("?" * len(rule_codes))
    rows = conn.execute(
        f"SELECT DISTINCT d.ac_id FROM decisions d JOIN acs a ON a.id = d.ac_id "
        f"WHERE a.room_id = ? AND d.action = 'on' AND d.rule_code IN ({marks}) AND d.timestamp >= ?",
        (room_id, *rule_codes, _iso(since)),
    ).fetchall()
    return {r["ac_id"] for r in rows}


# ---------- לפני השיעור: BR-01, BR-02 ----------

def _precool(conn, room_id, now, lesson):
    start = _at(now.date(), lesson["start_time"])
    if now >= start:
        return []
    outside = outside_temp_at(conn, start)
    plan = precool_plan(conn, outside)
    if plan is None:
        return []
    code, needed, fixed_minutes = plan
    minutes = minutes_before(conn, room_id, fixed_minutes)  # נלמד לחדר (הגדרה precool_learning), ואם לא: הקבוע של היום
    window_start = start - timedelta(minutes=minutes)
    if now < window_start or _done_since(conn, room_id, PRECOOL_RULES, window_start):
        return []
    if remote_change_in_lesson(conn, room_id, now):
        return []  # מישהי כיבתה בשלט בשיעור שעוד נמשך: מחכים לסופו, ואז מקררים לשיעור הבא (#28, #49)
    acs = _room_acs(conn, room_id)
    missing = needed - sum(1 for ac in acs if ac["is_on"])
    reason = f"קירור מראש: בחוץ צפויות {outside:g}°, שיעור ב-{lesson['start_time']}"
    if needed > 1:
        reason += f" (יום חם מאוד: {needed} מזגנים)"
    off = _may_turn_on(conn, acs, now)
    return [_turn_on(conn, ac_id, code, reason) for ac_id in off[:max(missing, 0)]]


def _cancel_precool(conn, room_id, now, lessons):
    """מזגן שהקירור מראש הדליק לשיעור שבוטל בינתיים: מכבים, כל עוד השיעור עוד לא היה אמור להתחיל."""
    actions = []
    for ac in conn.execute("SELECT id FROM acs WHERE room_id = ? AND is_on = 1 ORDER BY id", (room_id,)):
        last = conn.execute(
            "SELECT action, rule_code, timestamp FROM decisions "
            "WHERE ac_id = ? AND action IN ('on', 'off') AND would_do = 0 ORDER BY id DESC LIMIT 1",
            (ac["id"],),
        ).fetchone()
        if last is None or last["action"] != "on" or last["rule_code"] not in PRECOOL_RULES:
            continue
        turned_on = datetime.fromisoformat(last["timestamp"])
        fixed = read_rule(conn, last["rule_code"])["params"]["minutes_before"]
        until = turned_on + timedelta(minutes=minutes_before(conn, room_id, fixed))
        if turned_on.date() != now.date() or now >= until:
            continue  # השיעור כבר התחיל (או שעבר), מכאן הכללים של החדר בשיעור מטפלים
        still_planned = any(turned_on <= _at(now.date(), lesson["start_time"]) <= until for lesson in lessons)
        if not still_planned:
            send_command(conn, ac["id"], "off", "השיעור בוטל: מבטלים את הקירור מראש", "auto",
                         rule_code=last["rule_code"])
            actions.append((ac["id"], "off"))
    return actions


# ---------- בזמן השיעור: BR-03 ----------

def _latest_room_reading(conn, room_id):
    return conn.execute(
        "SELECT presence, temperature FROM sensor_readings "
        "WHERE room_id = ? AND ac_id IS NULL ORDER BY timestamp DESC, id DESC LIMIT 1",
        (room_id,),
    ).fetchone()


def _cool_in_lesson(conn, room_id, now, lesson):
    start, end = _at(now.date(), lesson["start_time"]), _at(now.date(), lesson["end_time"])
    if not start <= now < end:
        return []
    rule = read_rule(conn, IN_LESSON_RULE)
    outside = outside_temp_at(conn, start)
    if not rule["is_active"] or (outside is not None and outside >= rule["params"]["outside_below"]):
        return []  # ביום חם הקירור מראש כבר הדליק
    if remote_change_in_lesson(conn, room_id, now):
        return []  # מישהי שינתה בשלט בשיעור הזה: לא מתערבים עד סוף השיעור (BR-17, אישיו #28)
    reading = _latest_room_reading(conn, room_id)
    if reading is None or reading["temperature"] is None or reading["presence"] == 0:
        return []  # חדר ריק: אין למה לקרר
    above = rule["params"]["turn_on_in_lesson_above"]
    if reading["temperature"] <= above:
        return []
    acs = _room_acs(conn, room_id)
    if not acs or any(ac["is_on"] for ac in acs) or _done_since(conn, room_id, (IN_LESSON_RULE,), start):
        return []
    off = _may_turn_on(conn, acs, now)
    if not off:
        return []
    outside_text = f"בחוץ {outside:g}°" if outside is not None else "אין תחזית"
    reason = f"בחדר {reading['temperature']:g}°, מעל {above:g}° בזמן שיעור ({outside_text})"
    return [_turn_on(conn, off[0], IN_LESSON_RULE, reason)]


# ---------- נקודת הכניסה ----------

def run_precooling(conn, room_id, timestamp):
    """נקראת אחרי כל קריאת חיישנים מחדר. מחזירה את הפקודות שנשלחו: [(ac_id, action), ...]."""
    refresh_forecast(conn)
    now = datetime.fromisoformat(str(timestamp)).replace(tzinfo=None)
    lessons = todays_lessons(conn, room_id, now.date())
    actions = _cancel_precool(conn, room_id, now, lessons)
    for lesson in lessons:
        actions += _precool(conn, room_id, now, lesson)
        actions += _cool_in_lesson(conn, room_id, now, lesson)
    return actions
