"""המלצה לתקן או להחליף (אישיו #47, FR-25, BR-16).

ממליצים לשקול החלפה כשמתקיים אחד מאלה:
- התיקונים ב-24 החודשים האחרונים עלו יותר מ-50% ממחיר מזגן חדש.
- המזגן בן יותר מ-12 שנים.

המספרים ומחיר המזגן החדש נמצאים בכלל BR-16, ואב הבית משנה אותם במסך "כללים והגדרות".
כל עוד לא הוזן מחיר, תנאי העלות לא נבדק. שום דבר לא נשמר: ההמלצה מחושבת בכל בקשה.
"""

import calendar
import json
from datetime import date

RULE = "BR-16"
DEFAULTS = {"repairs_months": 24, "repairs_over_percent_of_new": 50, "age_over_years": 12, "new_ac_price": None}


def get_rule(conn):
    """המספרים של הכלל והאם הוא פעיל. ערך חסר או לא תקין מוחלף בברירת המחדל."""
    row = conn.execute("SELECT params, is_active FROM rules WHERE code = ?", (RULE,)).fetchone()
    rule = {**DEFAULTS, "is_active": True}
    if row is None:
        return rule
    rule["is_active"] = bool(row["is_active"])
    try:
        params = json.loads(row["params"] or "{}")
    except ValueError:
        return rule
    for key in DEFAULTS:
        value = params.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            rule[key] = value
    return rule


def _months_before(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _money(value):
    return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"


def reasons_for(conn, ac, rule=None, today=None):
    """הסיבות להמליץ להחליף את המזגן (שורה מטבלת acs). רשימה ריקה: אין המלצה."""
    rule = rule or get_rule(conn)
    if not rule["is_active"]:
        return []
    today = today or date.today()
    reasons = []

    price = rule["new_ac_price"]
    if price is not None:
        months = int(rule["repairs_months"])
        total = conn.execute(
            "SELECT COALESCE(SUM(cost), 0) FROM repairs WHERE ac_id = ? AND date >= ?",
            (ac["id"], _months_before(today, months).isoformat()),
        ).fetchone()[0]
        percent = rule["repairs_over_percent_of_new"]
        if total > price * percent / 100:
            reasons.append(f"התיקונים ב-{months} החודשים האחרונים עלו {_money(total)} ₪, "
                           f"יותר מ-{percent:g}% ממחיר מזגן חדש ({_money(price)} ₪)")

    if ac["year"] is not None and today.year - ac["year"] > rule["age_over_years"]:
        reasons.append(f"המזגן בן {today.year - ac['year']} שנים (משנת {ac['year']}), "
                       f"יותר מ-{rule['age_over_years']:g} שנים")
    return reasons


def replacement_report(conn, today=None):
    """כל המזגנים שמומלץ לשקול להחליף, עם הסיבות."""
    rule = get_rule(conn)
    items = []
    for ac in conn.execute(
        "SELECT a.id, a.tag, a.room_id, a.manufacturer, a.model, a.year, r.floor "
        "FROM acs a JOIN rooms r ON r.id = a.room_id ORDER BY a.room_id, a.tag"
    ).fetchall():
        reasons = reasons_for(conn, ac, rule, today)
        if reasons:
            items.append({**{k: ac[k] for k in ("tag", "room_id", "floor", "manufacturer", "model", "year")},
                          "reasons": reasons})
    return {"items": items, "is_active": rule["is_active"], "price_missing": rule["new_ac_price"] is None}
