"""דוח החיסכון (אישיו #31, FR-16, סעיף 6.8 באפיון): כמה כסף המערכת חסכה.

1. שעות: כמה שעות מזגנים פעלו בחדרים ריקים ביום ממוצע בזמן "מעקב בלבד", פחות אותו ממוצע אחרי המעקב.
2. שקלים: כל שעה כפול ההספק של אותו מזגן וכפול מחיר קוט"ש מההגדרות.
   מזגן שלא הוזן לו הספק מחושב לפי ההספק המשוער מההגדרות (default_power_kw, #116).
3. "מזגן אחד מספיק" (BR-09) בשורה נפרדת: זמן שבו המערכת כיבתה מזגן, והשני המשיך לבד עם בנות בחדר.

הכול נמדד מקריאות החיישנים, ולכן נספר גם מזגן שהודלק בשלט. כדי שלא ייראה חיסכון שלא היה:
- משווים רק ימים מלאים. היום הנוכחי, ויום שהמעקב התחיל או נגמר באמצעו, לא נספרים.
- כל מזגן מושווה לעצמו, ורק בימים שהחיישנים שלו שלחו נתונים כמעט כל היום.
"""

from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from api.settings import read_setting
from decision_log import TURNS_OFF
from room_state import running_by_sensors
from saved_today import ac_powers
from sensor_readings import STALE_MINUTES, current_time

ONE_AC_RULE = "BR-09"
MAX_DAYS = 7             # שבוע מול שבוע, כדי שבשני הצדדים יהיו אותם ימים (גם שישי ושבת)
MIN_COVERAGE = 0.9       # איזה חלק מהיממה חייב להיות ידוע כדי שהיום ייספר
DAY_HOURS = 24


def _parse(timestamp):
    return datetime.fromisoformat(timestamp).replace(tzinfo=None)


def _full_days(start, end):
    """התאריכים שכולם, מחצות עד חצות, בין start ל-end."""
    day = start.date() if start.time() == time.min else start.date() + timedelta(days=1)
    days = []
    while day < end.date():
        days.append(day)
        day += timedelta(days=1)
    return days


def _overlaps(day, start, end):
    midnight = datetime.combine(day, time.min)
    return start < midnight + timedelta(days=1) and end > midnight


def _choose_days(conn, now):
    """(ימי המעקב, הימים שאחריו, האם המעקב עדיין פעיל).

    לוקחים את תקופת המעקב האחרונה שיש בה יום מלא, כך שהפעלה קצרה בטעות לא מוחקת את שבוע המעקב.
    """
    periods = [(_parse(r["started_at"]), _parse(r["ended_at"]) if r["ended_at"] else None)
               for r in conn.execute("SELECT started_at, ended_at FROM monitoring_periods ORDER BY id")]
    active = any(end is None for _, end in periods)
    for start, end in reversed(periods):
        baseline = _full_days(start, end or now)
        if baseline:
            break
    else:
        return [], [], active
    if end is None:
        return baseline[-MAX_DAYS:], [], active
    after = [d for d in _full_days(end, now) if not any(_overlaps(d, s, e or now) for s, e in periods)]
    return baseline[-MAX_DAYS:], after[-MAX_DAYS:], active


def _one_ac_decisions(conn, since, until):
    """למזגנים שהכלל "מזגן אחד מספיק" כיבה: {מזגן: (זמנים, האם הכלל כיבה אותו)}, לפי סדר הזמן."""
    log = defaultdict(lambda: ([], []))
    for d in conn.execute(
        "SELECT ac_id, timestamp, action, rule_code FROM decisions "
        "WHERE would_do = 0 AND action != 'set' AND timestamp >= ? AND timestamp < ? "
        "AND ac_id IN (SELECT ac_id FROM decisions WHERE rule_code = ?) ORDER BY timestamp, id",
        (since, until, ONE_AC_RULE),
    ):
        times, by_rule = log[d["ac_id"]]
        times.append(_parse(d["timestamp"]))
        by_rule.append(d["rule_code"] == ONE_AC_RULE and d["action"] in TURNS_OFF)
    return log


def _off_by_one_ac_rule(log, ac_id, moment):
    """האם הפעולה האחרונה על המזגן באותו יום הייתה כיבוי לפי "מזגן אחד מספיק"."""
    if ac_id not in log:
        return False
    times, by_rule = log[ac_id]
    i = bisect_right(times, moment) - 1
    return i >= 0 and by_rule[i] and times[i].date() == moment.date()


def _measure(conn, days):
    """לכל מזגן: {תאריך: שעות בחדר ריק} בימים שנמדדו כמעט במלואם, וסך שעות "מזגן אחד מספיק"."""
    idle_by_ac, one_ac_hours = defaultdict(dict), defaultdict(float)
    if not days:
        return idle_by_ac, one_ac_hours
    wanted = set(days)
    since, until = days[0].isoformat(), (days[-1] + timedelta(days=1)).isoformat()
    log = _one_ac_decisions(conn, since, until)
    known, idle = defaultdict(float), defaultdict(float)

    for room in conn.execute("SELECT id FROM rooms ORDER BY id").fetchall():
        # כל הקריאות של החדר בשאילתה אחת, לפי הזמן: {זמן: (נוכחות, טמפרטורה)} ו-{זמן: קריאות המזגנים}
        readings, ac_readings = {}, defaultdict(list)
        for timestamp, ac_id, presence, temperature, amps in conn.execute(
            "SELECT timestamp, ac_id, presence, temperature, current_amps FROM sensor_readings "
            "WHERE room_id = ? AND timestamp >= ? AND timestamp < ? ORDER BY timestamp, id",
            (room["id"], since, until),
        ):
            if ac_id is None:
                readings[timestamp] = (presence, temperature)
            else:
                ac_readings[timestamp].append((ac_id, temperature, amps))

        moments = [_parse(t) for t in readings]
        for i, (timestamp, (presence, room_temp)) in enumerate(readings.items()):
            start, day = moments[i], moments[i].date()
            if presence is None or day not in wanted:
                continue
            # קריאה תקפה עד הקריאה הבאה, אבל לא יותר מ-15 דקות ולא אחרי חצות
            end = min(start + timedelta(minutes=STALE_MINUTES), datetime.combine(day + timedelta(days=1), time.min))
            if i + 1 < len(moments):
                end = min(end, moments[i + 1])
            hours = (end - start).total_seconds() / 3600
            states = {ac_id: running_by_sensors(amps, temperature, room_temp)
                      for ac_id, temperature, amps in ac_readings[timestamp]}
            for ac_id, running in states.items():
                if running is None:
                    continue
                known[ac_id, day] += hours
                if running and not presence:
                    idle[ac_id, day] += hours
                elif (not running and presence and _off_by_one_ac_rule(log, ac_id, start)
                      and any(other for other_id, other in states.items() if other_id != ac_id)):
                    one_ac_hours[ac_id] += hours

    for (ac_id, day), hours in known.items():
        if hours >= MIN_COVERAGE * DAY_HOURS:
            idle_by_ac[ac_id][day] = idle[ac_id, day]
    return idle_by_ac, one_ac_hours


def _average(by_day):
    return sum(by_day.values()) / len(by_day)


def _side(measured, ac_ids):
    """צד אחד בהשוואה: אילו ימים נמדדו, וכמה שעות ביום ממוצע פעלו המזגנים האלה בחדרים ריקים."""
    days = sorted({day for ac_id in ac_ids for day in measured[ac_id]})
    if not days:
        return None
    return {
        "from": days[0].isoformat(),
        "to": days[-1].isoformat(),
        "days": len(days),
        "hours_per_day": round(sum(_average(measured[ac_id]) for ac_id in ac_ids), 2),
    }


def _value(hours_by_ac, power, kwh_price):
    kwh = sum(hours * power[ac_id] for ac_id, hours in hours_by_ac.items())
    return {"hours": round(sum(hours_by_ac.values()), 2), "kwh": round(kwh, 2), "ils": round(kwh * kwh_price, 2)}


def savings_report(conn):
    """הדוח. status:

    no_baseline – עוד לא היה יום מלא של מעקב | monitoring – המעקב פעיל עכשיו
    waiting – המעקב נגמר, ועוד אין יום מלא להשוואה | ready – יש תוצאה
    """
    baseline_days, current_days, monitoring = _choose_days(conn, current_time(conn))
    before, _ = _measure(conn, baseline_days)
    after, one_ac_hours = _measure(conn, current_days)
    powers = ac_powers(conn)  # מזגן בלי הספק: ההספק המשוער מההגדרות (#116)
    power = {ac_id: kw for ac_id, (kw, _) in powers.items()}
    kwh_price = read_setting(conn, "kwh_price")
    compared = sorted(before.keys() & after.keys())

    report = {
        "status": "ready",
        "kwh_price": kwh_price,
        "baseline": _side(before, compared or sorted(before)),
        "current": None,
        "saved": None,
        "one_ac": None,
        "acs_total": len(power),
        "acs_compared": len(compared),
        "acs_estimated_power": sum(1 for ac_id in compared if powers[ac_id][1]),
        "default_power_kw": read_setting(conn, "default_power_kw"),
    }
    if not compared:
        report["status"] = "monitoring" if monitoring else "waiting" if before else "no_baseline"
        return report

    saved = {ac_id: _average(before[ac_id]) * len(after[ac_id]) - sum(after[ac_id].values()) for ac_id in compared}
    report["current"] = _side(after, compared)
    was, now_hours = report["baseline"]["hours_per_day"], report["current"]["hours_per_day"]
    report["saved"] = {
        **_value(saved, power, kwh_price),
        "hours_per_day": round(was - now_hours, 2),
        "percent": round((was - now_hours) / was * 100) if was else None,
    }
    report["one_ac"] = _value(one_ac_hours, power, kwh_price)
    return report
