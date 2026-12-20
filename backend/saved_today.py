"""כמה המערכת חסכה היום (אישיו #116), והספק משוער למזגן שלא הוזן לו הספק.

החיסכון: כל פעם שהמערכת מכבה מזגן לפי אחד הכללים שחוסכים חשמל, הזמן שבו הוא נשאר כבוי נספר.
- הכללים (SAVING_RULES): חדר ריק BR-06, הפסקה וסוף יום BR-08, מזגן אחד מספיק BR-09,
  כיבוי לילה BR-12, מזגן שהודלק בשלט מחוץ לשיעור BR-13.
- הזמן נספר עד שהמזגן נדלק שוב (מכל מקור), ולכל היותר עד שעת הסגירה של אותו יום.
  בכיבוי לילה: עד שעת החיבור מחדש בבוקר (06:00).
- רק הזמן של היום (מחצות עד עכשיו). כיבוי לילה מאתמול נספר מחצות עד הבוקר.
- לא נספר: כיבוי בשלט, מהלוח, או בגלל תקלה – זה לא חיסכון של המערכת.
- במצב "מעקב בלבד" לא מכבים באמת, ולכן נספר גם מה היה נחסך: ההחלטות "הייתי עושה..." (would_do).
  (כיבוי הלילה קורה גם במצב הזה, והוא נספר כרגיל.)

השקלים: שעות × הספק המזגן × מחיר קוט"ש. מזגן שלא הוזן לו הספק (בסקר או בכרטיס המזגן)
מחושב לפי ההגדרה "הספק משוער" (default_power_kw, ברירת מחדל 2.5 kW).
"""

from collections import defaultdict
from datetime import datetime, time, timedelta

from api.settings import closing_time_for, read_setting
from sensor_readings import current_time

SAVING_RULES = {"BR-06", "BR-08", "BR-09", "BR-12", "BR-13"}
NIGHT_RULE = "BR-12"
SYSTEM_SOURCES = {"auto", "system"}  # כיבוי הלילה נרשם כ-system
OFF_ACTIONS = {"off", "relay_off"}
ON_ACTIONS = {"on", "relay_on"}


# ---------- הספק ----------

def ac_powers(conn):
    """{ac_id: (הספק, משוער?)}. מזגן בלי הספק מקבל את ההספק המשוער מההגדרות."""
    default = read_setting(conn, "default_power_kw")
    return {
        r["id"]: (r["power_kw"], False) if r["power_kw"] is not None else (default, True)
        for r in conn.execute("SELECT id, power_kw FROM acs")
    }


# ---------- הזמן שנחסך ----------

def _at(day, hhmm):
    return datetime.combine(day, time.fromisoformat(hhmm))


def _cap(conn, decision_time, rule_code):
    """עד מתי לכל היותר נספר כיבוי שקרה ב-decision_time.

    כיבוי לילה: עד הבוקר (06:00). כל השאר, וגם מזגן שנדלק מעצמו בבוקר ונכבה: עד שעת הסגירה.
    """
    closing = _at(decision_time.date(), closing_time_for(conn, decision_time.date()))
    if rule_code == NIGHT_RULE:
        morning = _at(decision_time.date(), read_setting(conn, "night_reconnect_time"))
        if decision_time < morning:
            return morning
        if decision_time >= closing:
            return morning + timedelta(days=1)
    return closing


def saved_hours_today(conn, now=None):
    """{ac_id: שעות שנחסכו היום}. מזגן בלי חיסכון לא מופיע."""
    now = now or current_time(conn)
    day_start = datetime.combine(now.date(), time.min)
    monitoring = read_setting(conn, "monitoring_only")
    rows = conn.execute(
        "SELECT ac_id, timestamp, action, source, rule_code, would_do FROM decisions "
        "WHERE timestamp >= ? AND timestamp <= ? AND action IN ('on', 'off', 'relay_on', 'relay_off') "
        "ORDER BY ac_id, timestamp, id",
        ((day_start - timedelta(days=1)).isoformat(timespec="seconds"), now.isoformat(timespec="seconds")),
    ).fetchall()

    hours = defaultdict(float)
    open_since = {}  # ac_id -> (מתי נכבה, עד מתי לכל היותר)

    def close(ac_id, end):
        start, cap = open_since.pop(ac_id)
        start, end = max(start, day_start), min(end, cap, now)
        if end > start:
            hours[ac_id] += (end - start).total_seconds() / 3600

    for r in rows:
        moment = datetime.fromisoformat(r["timestamp"]).replace(tzinfo=None)
        counted = not r["would_do"] or monitoring  # "הייתי עושה..." נספר רק במצב "מעקב בלבד"
        if r["action"] in ON_ACTIONS and counted:
            if r["ac_id"] in open_since:
                close(r["ac_id"], moment)
        elif (r["action"] in OFF_ACTIONS and counted and r["source"] in SYSTEM_SOURCES
              and r["rule_code"] in SAVING_RULES and r["ac_id"] not in open_since):
            open_since[r["ac_id"]] = (moment, _cap(conn, moment, r["rule_code"]))
    for ac_id in list(open_since):
        close(ac_id, now)
    return dict(hours)


def saved_value(hours_by_ac, powers, kwh_price):
    """{"hours", "kwh", "ils", "acs_estimated"} עבור המזגנים ב-hours_by_ac."""
    kwh = sum(h * powers[ac_id][0] for ac_id, h in hours_by_ac.items())
    return {
        "hours": round(sum(hours_by_ac.values()), 2),
        "kwh": round(kwh, 2),
        "ils": round(kwh * kwh_price, 2),
        "acs_estimated": sum(1 for ac_id in hours_by_ac if powers[ac_id][1]),
    }
