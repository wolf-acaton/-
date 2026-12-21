"""זיהוי אוטומטי של חשד לתקלה במזגן (אישיו #32, FR-26, BR-14).

אף אחד לא צריך לדווח: אחרי כל קריאת חיישנים מחדר המערכת בודקת את המזגנים שלו,
ופותחת תקלה בסטטוס "חשד" (דרך create_fault, שגם שולחת את ההתראות) בשלושה מקרים:

1. "לא מקרר": המדחס עובד 20 דקות ברציפות (חיישן הזרם), אבל הטמפרטורה לא משתנה.
   שני מקורות: הזרם אומר שהמזגן עובד, והטמפרטורה אומרת שאין לזה השפעה.
   - יש חיישן ליד המזגן: האוויר שיוצא ממנו לא קר (וגם לא חם) מהחדר ב-3° לפחות, בכל הקריאות.
     הבדיקה בשני הכיוונים, כדי שהחלפה לחימום בשלט לא תיראה כתקלה.
   - אין חיישן ליד המזגן: טמפרטורת החדר לא ירדה (בחימום: לא עלתה) בכל הזמן הזה.
   "המדחס עובד" = זרם של 60% לפחות מהזרם הרגיל של המזגן לפי ההספק שלו.
   מזגן שהגיע לטמפרטורה והמדחס שלו נח צורך מעט זרם, ולכן לא נחשד.
   במזגן בלי חיישן זרם אין מקור שני, ולכן המקרה הזה לא נבדק בו.

2. "לא מגיב לפקודות": פקודת הדלקה או כיבוי ב-IR לא בוצעה גם אחרי שליחה חוזרת
   (commands_without_response פקודות, אישיו #17). נקרא מ-commands._fail.
   כל החיישנים שיש למזגן (זרם, טמפרטורה ליד המזגן) צריכים להסכים שהמזגן לא שינה מצב.
   חיישנים שסותרים זה את זה הם עניין של "תקלת חיישן" (#41), לא של המזגן.
   פקודות ממסר (קונטקטור) לא נחשבות: אם הקונטקטור לא נותק, זו לא תקלה במזגן.

3. "צריכת חשמל חריגה": זרם של 150% לפחות מהרגיל במשך 15 דקות,
   והחיישן ליד המזגן מאשר שהמזגן באמת עובד (אחרת זה חיישן זרם שמשקר).

שינוי בשלט אינו תקלה (BR-17): כיבוי בשלט מוריד את הזרם, ושינוי טמפרטורה בשלט עוצר את המדחס,
ולכן אף אחד מהם לא נראה כמו המקרים למעלה.

אחרי שאב הבית סגר תקלה (למשל "התראת שווא"), אותו מצב שנמשך מאז לא פותח חשד חדש.
חשד חדש נפתח רק אחרי שהמצב נקטע (המזגן קירר, כובה, או המדחס נח) ומתחיל שוב.
לא משווים לשעת הסגירה, כי היא לפי שעון השרת והקריאות לפי השעון של הלוח (או של הסימולטור). לכל מזגן יש לכל היותר תקלה פעילה אחת מזיהוי אוטומטי.

חיישן שיש לו "תקלת חיישן" פעילה (#41) לא נחשב מקור: בלי חיישן זרם תקין לא בודקים "לא מקרר",
וחיישן טמפרטורה תקול לא נספר.

הערכים מהכלל BR-14 במסך הכללים. כשהכלל כבוי לא נפתח חשד (השליחה החוזרת של #17 נשארת).

ניקוי: מזגן מלוכלך מקרר חלש, ולכן נראה כמו "לא מקרר". כשנפתח חשד כזה, בודקים כמה שעות עבד המזגן
מאז הניקוי האחרון מול סף הניקוי (BR-15). מ-80% מהסף ומעלה, החשד אומר שכדאי לנקות,
ושייתכן שיש גם תקלה נוספת. החשד נפתח כרגיל, רק עם ההערה.
"""

import json
import math
from datetime import datetime, timedelta

from cleaning import get_rule as cleaning_rule
from decision_log import get_work_hours
from faults import create_fault
from room_state import RUNNING_MIN_AMPS

RULE = "BR-14"
COOL_SETPOINT_RULE = "BR-05"
DEFAULTS = {
    "no_temp_drop_min": 20,
    "commands_without_response": 2,
    "abnormal_amps_percent": 150,
    "abnormal_min": 15,
}
MAX_COMMAND_ATTEMPTS = 5   # גבול עליון לערך במסך, כדי שמספר ענק לא ישאיר פקודה תלויה

VOLTS = 230
COMPRESSOR_SHARE = 0.6             # המדחס עובד: לפחות 60% מהזרם הרגיל
COMPRESSOR_MIN_AMPS_NO_RATING = 3.0  # כשלא ידוע ההספק של המזגן
AIR_EFFECT_DEG = 3.0               # אוויר שקר או חם מהחדר ב-3° לפחות = המזגן משפיע
ROOM_MIN_CHANGE = 0.5              # בלי חיישן ליד המזגן: ירידה של חצי מעלה לפחות = מקרר
SETPOINT_MARGIN = 1.0              # בלי זרם: "לא דולק" רק כשהחדר רחוק מהיעד, אחרת אולי המדחס סתם נח
LOOKBACK_HOURS = 24                # הכי רחוק שבודקים אם זה עדיין אותו מצב מתקלה שנסגרה
MAX_GAP_MIN = 10                   # קריאה כל 5 דקות. פער גדול יותר = חסרים נתונים, מתחילים לספור מחדש
DEFAULT_COOL_SETPOINT = 24.0
CLEANING_HINT_SHARE = 0.8          # מ-80% מסף הניקוי ומעלה, החשד ל"לא מקרר" ממליץ גם לנקות

NO_COOLING = "no_cooling"
NO_RESPONSE = "no_response"
ABNORMAL_POWER = "abnormal_power"


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _parse(value):
    return datetime.fromisoformat(str(value)).replace(tzinfo=None)


def _positive(value, default):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        if not math.isfinite(value) or value <= 0:
            return default
    except OverflowError:
        return default
    return value


def rule_params(conn):
    """הערכים של BR-14 (עם ברירות מחדל לערך חסר או לא תקין), או None כשהכלל כבוי."""
    row = conn.execute("SELECT params, is_active FROM rules WHERE code = ?", (RULE,)).fetchone()
    if row is None:
        params = {}
    else:
        if not row["is_active"]:
            return None
        try:
            params = json.loads(row["params"]) or {}
        except (TypeError, ValueError):
            params = {}
        if not isinstance(params, dict):
            params = {}
    return {key: _positive(params.get(key), default) for key, default in DEFAULTS.items()}


def command_attempts(conn):
    """כמה פעמים שולחים פקודה לפני שמחליטים שהמזגן לא מגיב (BR-14, ברירת מחדל 2).

    נקרא גם כשהכלל כבוי: השליחה החוזרת היא חלק מאימות הביצוע (6.6), לא רק מהזיהוי.
    """
    row = conn.execute("SELECT params FROM rules WHERE code = ?", (RULE,)).fetchone()
    try:
        params = json.loads(row["params"]) if row else {}
    except (TypeError, ValueError):
        params = {}
    value = params.get("commands_without_response") if isinstance(params, dict) else None
    value = _positive(value, DEFAULTS["commands_without_response"])
    return max(1, min(MAX_COMMAND_ATTEMPTS, int(value)))


# ---------- נתונים ----------

def _ac_readings(conn, ac_id, since, until):
    """הקריאות של המזגן (מהישנה לחדשה) עם טמפרטורת החדר מאותה הודעה."""
    rows = conn.execute(
        "SELECT a.timestamp, a.current_amps AS amps, a.temperature AS near, r.temperature AS room "
        "FROM sensor_readings a "
        "LEFT JOIN sensor_readings r ON r.room_id = a.room_id AND r.timestamp = a.timestamp "
        "AND r.ac_id IS NULL "
        "WHERE a.ac_id = ? AND a.timestamp > ? AND a.timestamp <= ? ORDER BY a.timestamp, a.id",
        (ac_id, since, until),
    ).fetchall()
    # אם הגיעו שתי הודעות באותו זמן, לוקחים את האחרונה
    by_time = {}
    for r in rows:
        by_time[r["timestamp"]] = r
    return list(by_time.values())


def _normal_amps(ac):
    if ac["power_kw"] is None or ac["power_kw"] <= 0:
        return None
    return ac["power_kw"] * 1000 / VOLTS


def _compressor_amps(ac):
    normal = _normal_amps(ac)
    if normal is None:
        return COMPRESSOR_MIN_AMPS_NO_RATING
    return max(RUNNING_MIN_AMPS, normal * COMPRESSOR_SHARE)


def _last_closed_opened_at(conn, ac_id):
    """מתי נפתחה התקלה האחרונה של המזגן שכבר נסגרה (למשל "התראת שווא"), או None."""
    row = conn.execute(
        "SELECT opened_at FROM faults WHERE kind = 'ac' AND ac_id = ? AND status = 'closed' "
        "ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()
    return _parse(row["opened_at"]) if row and row["opened_at"] else None


def _active_ac_fault(conn, ac_id):
    return conn.execute(
        "SELECT 1 FROM faults WHERE kind = 'ac' AND ac_id = ? AND status != 'closed' LIMIT 1", (ac_id,)
    ).fetchone() is not None


def _bad_sensors(conn, room_id):
    """החיישנים בחדר שיש להם "תקלת חיישן" פעילה (#41): לא סומכים עליהם."""
    rows = conn.execute(
        "SELECT sensor FROM faults WHERE kind = 'sensor' AND room_id = ? AND status != 'closed'", (room_id,)
    ).fetchall()
    return {r["sensor"] for r in rows}


def _trusted(rows, ac_id, bad):
    """הקריאות בלי ערכים מחיישנים תקולים."""
    if not ({f"temp:{ac_id}", "room_temp"} & bad):
        return rows
    out = []
    for r in rows:
        r = dict(r)
        if f"temp:{ac_id}" in bad:
            r["near"] = None
        if "room_temp" in bad:
            r["room"] = None
        out.append(r)
    return out


def _mode_and_setpoint(conn, ac_id):
    """המצב והיעד האחרונים שהמערכת שלחה למזגן. בלי פקודה: קירור, ליעד של BR-05."""
    mode = conn.execute(
        "SELECT mode FROM commands WHERE ac_id = ? AND mode IS NOT NULL ORDER BY id DESC LIMIT 1", (ac_id,)
    ).fetchone()
    setpoint = conn.execute(
        "SELECT setpoint FROM commands WHERE ac_id = ? AND setpoint IS NOT NULL ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()
    value = setpoint["setpoint"] if setpoint else None
    if value is None:
        rule = conn.execute("SELECT params FROM rules WHERE code = ?", (COOL_SETPOINT_RULE,)).fetchone()
        try:
            value = json.loads(rule["params"]).get("cool_setpoint") if rule else None
        except (TypeError, ValueError, AttributeError):
            value = None
        value = _positive(value, DEFAULT_COOL_SETPOINT)
    return (mode["mode"] if mode else "cool"), value


def _streak(rows, matches, now):
    """הקריאות הרצופות האחרונות שעונות על matches, עד now. [] אם הקריאה של now לא עונה."""
    streak = []
    later = None
    for row in reversed(rows):
        moment = _parse(row["timestamp"])
        if later is None:
            if moment != now:
                return []
        elif (later - moment) > timedelta(minutes=MAX_GAP_MIN):
            break
        if not matches(row):
            break
        streak.append(row)
        later = moment
    streak.reverse()
    return streak


def _lasted(streak, now, minutes):
    return bool(streak) and now - _parse(streak[0]["timestamp"]) >= timedelta(minutes=minutes)


def _fmt(value):
    return f"{value:.1f}".rstrip("0").rstrip(".")


# ---------- 1. פועל בלי ירידה בטמפרטורה ----------

def _no_effect(row, compressor_amps):
    if row["amps"] is None or row["room"] is None or row["amps"] < compressor_amps:
        return False
    if row["near"] is None:
        return True  # נבדק אחר כך לפי טמפרטורת החדר
    return abs(row["near"] - row["room"]) < AIR_EFFECT_DEG


def _check_no_cooling(conn, ac, rows, now, params):
    minutes = params["no_temp_drop_min"]
    compressor = _compressor_amps(ac)
    streak = _streak(rows, lambda r: _no_effect(r, compressor), now)
    if not _lasted(streak, now, minutes):
        return None
    first, last = streak[0], streak[-1]
    if any(r["near"] is None for r in streak):
        mode, _ = _mode_and_setpoint(conn, ac["id"])
        change = last["room"] - first["room"]
        if mode == "heat" and change >= ROOM_MIN_CHANGE:
            return None
        if mode != "heat" and change <= -ROOM_MIN_CHANGE:
            return None
        temps = f"החדר {_fmt(first['room'])}° ועכשיו {_fmt(last['room'])}°"
    else:
        temps = f"האוויר ליד המזגן {_fmt(last['near'])}° והחדר {_fmt(last['room'])}°"
    lasted = int((now - _parse(first["timestamp"])).total_seconds() // 60)
    return (f"פועל {lasted} דקות בלי ירידה בטמפרטורה: המדחס צורך {_fmt(last['amps'])} אמפר, "
            f"אבל {temps}"), _parse(first["timestamp"])


def _cleaning_hint(conn, ac_id, now):
    """הערה לחשד "לא מקרר" כשהמזגן קרוב לסף הניקוי או עבר אותו. אחרת None."""
    threshold = cleaning_rule(conn)["every_work_hours"]
    hours = get_work_hours(conn, ac_id=ac_id, now=_iso(now))[0]["hours_since_cleaning"]
    if hours < threshold * CLEANING_HINT_SHARE:
        return None
    percent = round(hours / threshold * 100)
    return (f"עברו {hours:.0f} שעות עבודה מאז הניקוי האחרון ({percent}% מסף הניקוי של {threshold:g} שעות). "
            f"כדאי לנקות את המזגן, ויכול להיות שיש גם תקלה נוספת.")


# ---------- 3. צריכת חשמל חריגה ----------

def _check_abnormal_power(ac, rows, now, params):
    normal = _normal_amps(ac)
    if normal is None:
        return None
    limit = normal * params["abnormal_amps_percent"] / 100

    def matches(row):
        return (row["amps"] is not None and row["amps"] >= limit and row["near"] is not None
                and row["room"] is not None and abs(row["near"] - row["room"]) >= AIR_EFFECT_DEG)

    streak = _streak(rows, matches, now)
    if not _lasted(streak, now, params["abnormal_min"]):
        return None
    lasted = int((now - _parse(streak[0]["timestamp"])).total_seconds() // 60)
    return (f"צריכת חשמל חריגה: {_fmt(streak[-1]['amps'])} אמפר במשך {lasted} דקות "
            f"(הרגיל למזגן הזה: עד {_fmt(normal)} אמפר)"), _parse(streak[0]["timestamp"])


# ---------- נקודות הכניסה ----------

def _open_suspect(conn, ac_id, description, timestamp):
    result = create_fault(conn, kind="ac", source="auto", ac_id=ac_id, description=description,
                          timestamp=timestamp)
    return result if result["created"] else None


def run_fault_detection(conn, room_id, timestamp):
    """נקראת אחרי כל קריאת חיישנים מחדר. מחזירה את החשדות שנפתחו: [{ac_id, fault_id, kind}]."""
    params = rule_params(conn)
    if params is None:
        return []
    now = _parse(timestamp)
    window = max(params["no_temp_drop_min"], params["abnormal_min"]) + MAX_GAP_MIN
    opened = []
    bad = _bad_sensors(conn, room_id)
    for ac in conn.execute(
        "SELECT id, power_kw, has_current_sensor FROM acs WHERE room_id = ? ORDER BY id", (room_id,)
    ).fetchall():
        if not ac["has_current_sensor"] or f"current:{ac['id']}" in bad or _active_ac_fault(conn, ac["id"]):
            continue  # בלי חיישן זרם תקין אין מקור שני
        previous = _last_closed_opened_at(conn, ac["id"])
        since = now - timedelta(minutes=window)
        if previous is not None and previous < since:
            since = max(previous, now - timedelta(hours=LOOKBACK_HOURS))
        rows = _trusted(_ac_readings(conn, ac["id"], _iso(since - timedelta(minutes=MAX_GAP_MIN)), _iso(now)),
                        ac["id"], bad)
        for kind, found in (
            (NO_COOLING, _check_no_cooling(conn, ac, rows, now, params)),
            (ABNORMAL_POWER, _check_abnormal_power(ac, rows, now, params)),
        ):
            if found is None:
                continue
            description, started = found
            if previous is not None and started <= previous:
                continue  # אותו מצב שכבר נבדק ונסגר (למשל "התראת שווא"): לא פותחים שוב
            if kind == NO_COOLING:
                hint = _cleaning_hint(conn, ac["id"], now)
                if hint:
                    description = f"{description}. {hint}"
            result = _open_suspect(conn, ac["id"], description, _iso(now))
            if result:
                opened.append({"ac_id": ac["id"], "fault_id": result["id"], "kind": kind})
            break
    return opened


def _sensor_votes(conn, command, timestamp):
    """מה כל חיישן של המזגן אומר בקריאה של timestamp: האם הפקודה לא בוצעה. True / False / None."""
    row = conn.execute(
        "SELECT a.current_amps AS amps, a.temperature AS near, r.temperature AS room "
        "FROM sensor_readings a "
        "LEFT JOIN sensor_readings r ON r.room_id = a.room_id AND r.timestamp = a.timestamp "
        "AND r.ac_id IS NULL "
        "WHERE a.ac_id = ? AND a.timestamp = ? ORDER BY a.id DESC LIMIT 1",
        (command["ac_id"], timestamp),
    ).fetchone()
    if row is None:
        return []
    room_id = conn.execute("SELECT room_id FROM acs WHERE id = ?", (command["ac_id"],)).fetchone()["room_id"]
    row = _trusted([row], command["ac_id"], _bad_sensors(conn, room_id))[0]
    if f"current:{command['ac_id']}" in _bad_sensors(conn, room_id):
        row = dict(row, amps=None)
    expected_on = command["action"] == "on"
    votes = []
    if row["amps"] is not None:
        running = row["amps"] >= RUNNING_MIN_AMPS
        votes.append(running != expected_on)
    if row["near"] is not None and row["room"] is not None:
        effect = abs(row["near"] - row["room"]) >= AIR_EFFECT_DEG
        if expected_on and not effect:
            # אוויר בלי השפעה יכול להיות גם מזגן דולק שהמדחס שלו נח. זה נחשב רק כשהחדר רחוק מהיעד.
            mode, setpoint = _mode_and_setpoint(conn, command["ac_id"])
            if command["mode"] is not None:
                mode = command["mode"]
            if command["setpoint"] is not None:
                setpoint = command["setpoint"]
            far = (row["room"] <= setpoint - SETPOINT_MARGIN if mode == "heat"
                   else row["room"] >= setpoint + SETPOINT_MARGIN)
            votes.append(True if far else None)
        else:
            votes.append(effect != expected_on)
    return [v for v in votes if v is not None]


def on_command_failed(conn, command, attempts, timestamp):
    """נקראת מ-commands כשפקודה לא בוצעה גם אחרי השליחות החוזרות.

    מחזירה {"id", "created"} כשנפתח חשד, אחרת None (ואז commands שולחת את ההתראה הרגילה).
    """
    if command["channel"] != "ir" or command["action"] not in ("on", "off"):
        return None
    if rule_params(conn) is None or _active_ac_fault(conn, command["ac_id"]):
        return None
    votes = _sensor_votes(conn, command, timestamp)
    if not votes or not all(votes):
        return None
    word = "הדלקה" if command["action"] == "on" else "כיבוי"
    description = (f"לא מגיב לפקודות: {attempts} פקודות {word} בלי תגובה, "
                   f"והחיישנים מראים שהמזגן לא שינה מצב")
    return _open_suspect(conn, command["ac_id"], description, timestamp)
