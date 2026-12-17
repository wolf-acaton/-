"""כללים והגדרות (אישיו #14, FR-14).

כל משתמשת מחוברת יכולה לקרוא. רק אב הבית משנה: ערכי כלל, הפעלה וכיבוי של כלל,
הגדרות (שעת הסגירה, מחיר קוט"ש, מצב "מעקב בלבד") ושעת סיום של שנתון.
השינוי נשמר במסד ונכנס לתוקף בלי לשנות קוד.

חריגים לשעת הסגירה (אישיו #22): ימים מיוחדים עם שעת סגירה אחרת.
כל הקוד קורא את שעת הסגירה רק דרך closing_time_for(conn, day).
"""

import json
import math
import re
from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException

from auth.current_user import get_current_user
from auth.permissions import CARETAKER
from db.database import connect
from sensor_readings import current_time

router = APIRouter(prefix="/api", tags=["settings"])

TIME_PATTERN = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NOTE_MAX_LENGTH = 100

# BR-04 (חימום מראש) בוטל בחלק א' (החלטה 4): אין חימום אוטומטי, ולכן אי אפשר להפעיל אותו.
CANCELLED_RULES = {"BR-04"}
# ערכים שמפנים למקום אחר (להגדרה, לטבלת השנתונים, לסוף השיעור) ולא משתנים במסך הכללים.
READ_ONLY_PARAMS = {"setting", "reconnect_at", "from", "valid_until"}
# מחיר מזגן חדש: שאלה פתוחה באפיון, לכן מותר להשאיר ריק.
NULLABLE_PARAMS = {"new_ac_price"}

# לכל הגדרה: איזה סוג ערך היא מקבלת.
SETTING_KINDS = {
    "closing_time": "time",
    "night_reconnect_time": "time",
    "evening_ends": "time",
    "kwh_price": "price",
    "monitoring_only": "flag",
    "holiday_closed_from": "time",
    "holiday_closed_until": "time",
}


class SettingsError(ValueError):
    """קלט לא תקין. ההודעה בעברית, ומוצגת למשתמשת כמו שהיא."""


class ExceptionExists(SettingsError):
    """כבר יש חריג לתאריך הזה (409)."""


# ---------- בדיקת ערכים ----------

def _is_number(value):
    """מספר רגיל: לא true/false, ולא NaN או אינסוף (שאי אפשר להחזיר ב-JSON)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # מספר שלם ענק
        return False


def _check_time(value, label):
    if not isinstance(value, str) or not TIME_PATTERN.fullmatch(value):
        raise SettingsError(f"{label}: צריך שעה בפורמט HH:MM, למשל 22:00")


def _check_date(value):
    """תאריך בפורמט YYYY-MM-DD שקיים בלוח (לא 2026-02-30)."""
    if isinstance(value, str) and DATE_PATTERN.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise SettingsError("תאריך: צריך תאריך קיים בפורמט YYYY-MM-DD, למשל 2026-12-18")


def _check_number(value, label, positive=False):
    if not _is_number(value):
        raise SettingsError(f"{label}: צריך מספר")
    if positive and value <= 0:
        raise SettingsError(f"{label}: צריך מספר גדול מאפס")
    elif value < 0:
        raise SettingsError(f"{label}: המספר לא יכול להיות שלילי")


def _check_flag(value, label):
    if not isinstance(value, bool):
        raise SettingsError(f"{label}: צריך true או false")


def _check_object(data):
    if not isinstance(data, dict):
        raise SettingsError("הבקשה צריכה להיות אובייקט JSON")
    return data


# ---------- כללים ----------

def rule_out(row):
    params = json.loads(row["params"])
    return {
        "code": row["code"],
        "name": row["name"],
        "part": row["part"],
        "params": params,
        "read_only": sorted(READ_ONLY_PARAMS & params.keys()),  # בשביל המסך: ערכים שלא עורכים
        "is_active": bool(row["is_active"]),
        "is_cancelled": row["code"] in CANCELLED_RULES,
        "note": row["note"],
    }


def _check_param(code, key, old, new):
    """ערך חדש לפרמטר קיים: מאותו סוג כמו הערך הנוכחי."""
    label = f"{key} בכלל {code}"
    if key in READ_ONLY_PARAMS:
        if new != old:
            raise SettingsError(f"{label}: הערך נקבע במקום אחר ולא משתנה במסך הכללים")
    elif key in NULLABLE_PARAMS:
        if new is not None:
            _check_number(new, label, positive=True)
    elif isinstance(old, bool):
        _check_flag(new, label)
    elif _is_number(old):
        _check_number(new, label)
    else:
        _check_time(new, label)


def _updated_params(code, params, new_params):
    """הפרמטרים של הכלל אחרי השינוי. מותר לשנות רק פרמטרים שכבר קיימים בכלל."""
    for key, value in _check_object(new_params).items():
        if key not in params:
            raise SettingsError(f"לכלל {code} אין ערך בשם {key}")
        _check_param(code, key, params[key], value)
        params[key] = value
    return params


def _updated_active(rule, is_active):
    _check_flag(is_active, "הפעלת הכלל")
    if is_active and rule["code"] in CANCELLED_RULES:
        raise SettingsError(f"הכלל {rule['code']} בוטל ואי אפשר להפעיל אותו")
    return is_active


def update_rule(conn, code, changes):
    """משנה ערכים ו/או הפעלה של כלל. אם משהו לא תקין, שום דבר לא נשמר."""
    changes = _check_object(changes)
    conn.execute("BEGIN IMMEDIATE")  # נועל לכתיבה לפני הקריאה, כדי ששני שינויים בו-זמנית לא ימחקו זה את זה
    rule = conn.execute("SELECT * FROM rules WHERE code = ?", (code,)).fetchone()
    if rule is None:
        return None
    if not changes:
        raise SettingsError("לא נשלח שום שינוי")
    if set(changes) - {"params", "is_active"}:
        raise SettingsError("אפשר לשנות רק params ו-is_active")
    params, is_active = json.loads(rule["params"]), bool(rule["is_active"])
    if "params" in changes:
        params = _updated_params(code, params, changes["params"])
        if "on_at" in params and "off_at" in params and params["off_at"] >= params["on_at"]:
            raise SettingsError(f"בכלל {code} טמפרטורת הכיבוי צריכה להיות נמוכה מטמפרטורת ההדלקה")
    if "is_active" in changes:
        is_active = _updated_active(rule, changes["is_active"])
    params_json = json.dumps(params, ensure_ascii=False)
    conn.execute("UPDATE rules SET params = ?, is_active = ? WHERE code = ?", (params_json, int(is_active), code))
    return {**dict(rule), "params": params_json, "is_active": is_active}


# ---------- הגדרות ושנתונים ----------

def _setting_to_db(kind, value, label):
    """הערך מהבקשה, כמו שהוא נשמר במסד (טקסט)."""
    if kind == "time":
        _check_time(value, label)
        return value
    if kind == "price":
        _check_number(value, label, positive=True)
        return str(value)
    _check_flag(value, label)
    return "1" if value else "0"


def _setting_from_db(kind, text):
    if kind == "price":
        return float(text)
    if kind == "flag":
        return text == "1"
    return text


def setting_out(row):
    return {
        "key": row["key"],
        "value": _setting_from_db(SETTING_KINDS.get(row["key"]), row["value"]),
        "description": row["description"],
    }


def grade_out(row):
    return {"id": row["id"], "name": row["name"], "floor": row["floor"],
            "day_end_time": row["day_end_time"]}


def _record_monitoring_period(conn, active):
    """שומרת מתי מצב "מעקב בלבד" התחיל ומתי נגמר, בשביל דוח החיסכון (אישיו #31)."""
    now = current_time(conn).isoformat(timespec="seconds")
    if not active:
        conn.execute("UPDATE monitoring_periods SET ended_at = ? WHERE ended_at IS NULL", (now,))
    elif conn.execute("SELECT 1 FROM monitoring_periods WHERE ended_at IS NULL").fetchone() is None:
        conn.execute("INSERT INTO monitoring_periods (started_at) VALUES (?)", (now,))


def update_setting(conn, key, data):
    row = conn.execute("SELECT * FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None or key not in SETTING_KINDS:
        return None
    value = _check_object(data).get("value")
    text = _setting_to_db(SETTING_KINDS[key], value, row["description"] or key)
    conn.execute("UPDATE settings SET value = ? WHERE key = ?", (text, key))
    if key == "monitoring_only":
        _record_monitoring_period(conn, value)
    return {**dict(row), "value": text}


def update_grade_end_time(conn, grade_id, data):
    grade = conn.execute("SELECT * FROM grades WHERE id = ?", (grade_id,)).fetchone()
    if grade is None:
        return None
    day_end_time = _check_object(data).get("day_end_time")
    _check_time(day_end_time, "שעת סיום הלימודים")
    conn.execute("UPDATE grades SET day_end_time = ? WHERE id = ?", (day_end_time, grade_id))
    return {**dict(grade), "day_end_time": day_end_time}


def read_setting(conn, key):
    """הערך של הגדרה, בסוג הנכון (שעה כטקסט, מחיר כמספר, מצב כ-true/false)."""
    row = conn.execute("SELECT * FROM settings WHERE key = ?", (key,)).fetchone()
    return setting_out(row)["value"]


def read_rule(conn, code):
    """כלל אחד, כמו שהוא מוחזר למסך: params, is_active וכו'."""
    return rule_out(conn.execute("SELECT * FROM rules WHERE code = ?", (code,)).fetchone())


# ---------- חריגים לשעת הסגירה ----------

def closing_time_for(conn, day):
    """שעת הסגירה בערב של התאריך day (date): החריג של אותו תאריך, ואם אין – closing_time מההגדרות."""
    row = _find_exception(conn, day)
    return row["closing_time"] if row else read_setting(conn, "closing_time")


def exception_out(row):
    return {"date": row["date"], "closing_time": row["closing_time"], "note": row["note"]}


def _check_note(note):
    """הערה לא חובה. ריקה נשמרת כ-NULL."""
    if note is None:
        return None
    if not isinstance(note, str):
        raise SettingsError("הערה: צריך טקסט")
    note = note.strip()
    if len(note) > NOTE_MAX_LENGTH:
        raise SettingsError(f"הערה: עד {NOTE_MAX_LENGTH} תווים")
    return note or None


def _check_not_past(conn, day):
    """אי אפשר להוסיף, לשנות או למחוק חריג של תאריך שעבר: הוא כבר חלק מההיסטוריה."""
    if day < current_time(conn).date():
        raise SettingsError("התאריך כבר עבר. אפשר לטפל רק בחריגים מהיום והלאה")


def _exception_values(data, allowed=("closing_time", "note")):
    """שעת הסגירה וההערה מגוף הבקשה, אחרי בדיקה."""
    if set(data) - set(allowed):
        raise SettingsError(f"אפשר לשלוח רק: {', '.join(allowed)}")
    _check_time(data.get("closing_time"), "שעת הסגירה")
    return data["closing_time"], _check_note(data.get("note"))


def _find_exception(conn, day):
    return conn.execute("SELECT * FROM closing_exceptions WHERE date = ?", (day.isoformat(),)).fetchone()


def upcoming_exceptions(conn):
    """החריגים מהיום והלאה, לפי התאריך. חריגים ישנים נשארים במסד אבל לא מוצגים."""
    today = current_time(conn).date().isoformat()
    return conn.execute("SELECT * FROM closing_exceptions WHERE date >= ? ORDER BY date", (today,)).fetchall()


def create_exception(conn, data):
    data = _check_object(data)
    day = _check_date(data.get("date"))
    closing_time, note = _exception_values(data, allowed=("date", "closing_time", "note"))
    _check_not_past(conn, day)
    if _find_exception(conn, day) is not None:
        raise ExceptionExists(f"כבר יש חריג לתאריך {day.isoformat()}. אפשר לערוך אותו")
    conn.execute("INSERT INTO closing_exceptions (date, closing_time, note) VALUES (?, ?, ?)",
                 (day.isoformat(), closing_time, note))
    return exception_out(_find_exception(conn, day))


def update_exception(conn, date_text, data):
    day = _check_date(date_text)
    if _find_exception(conn, day) is None:
        return None
    closing_time, note = _exception_values(_check_object(data))
    _check_not_past(conn, day)
    conn.execute("UPDATE closing_exceptions SET closing_time = ?, note = ? WHERE date = ?",
                 (closing_time, note, day.isoformat()))
    return exception_out(_find_exception(conn, day))


def delete_exception(conn, date_text, _data=None):
    day = _check_date(date_text)
    row = _find_exception(conn, day)
    if row is None:
        return None
    _check_not_past(conn, day)
    conn.execute("DELETE FROM closing_exceptions WHERE date = ?", (day.isoformat(),))
    return exception_out(row)


# ---------- כתובות ----------

def require_caretaker(user=Depends(get_current_user)):
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול לשנות כללים והגדרות")
    return user


def _run(action, *args):
    """מריצה שינוי במסד. קלט לא תקין: 400 (או 409 כשהחריג כבר קיים), עם ההודעה בעברית."""
    try:
        with connect() as conn:
            return action(conn, *args)
    except ExceptionExists as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def _save(update, key, data, missing):
    """כמו _run, ו-404 כשמה שמשנים לא נמצא."""
    row = _run(update, key, data)
    if row is None:
        raise HTTPException(status_code=404, detail=missing)
    return row


@router.get("/rules")
def list_rules(user=Depends(get_current_user)):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM rules ORDER BY part, code").fetchall()
    return [rule_out(r) for r in rows]


@router.patch("/rules/{code}")
def patch_rule(code: str, data=Body(None), user=Depends(require_caretaker)):
    """גוף הבקשה: {"params": {...}} ו/או {"is_active": true/false}. אפשר לשלוח רק חלק מהערכים."""
    return rule_out(_save(update_rule, code, data, "הכלל לא נמצא"))


@router.get("/settings")
def list_settings(user=Depends(get_current_user)):
    with connect() as conn:
        settings = conn.execute("SELECT * FROM settings ORDER BY key").fetchall()
        grades = conn.execute("SELECT * FROM grades ORDER BY floor").fetchall()
    return {"settings": [setting_out(s) for s in settings], "grades": [grade_out(g) for g in grades]}


@router.put("/settings/{key}")
def put_setting(key: str, data=Body(None), user=Depends(require_caretaker)):
    """גוף הבקשה: {"value": ...}. שעה כ-"22:00", מחיר כמספר, מצב מעקב כ-true/false."""
    return setting_out(_save(update_setting, key, data, "ההגדרה לא נמצאה"))


@router.put("/grades/{grade_id}/day-end-time")
def put_grade_end_time(grade_id: int, data=Body(None), user=Depends(require_caretaker)):
    """גוף הבקשה: {"day_end_time": "13:30"}."""
    return grade_out(_save(update_grade_end_time, grade_id, data, "השנתון לא נמצא"))


@router.get("/closing-exceptions")
def list_closing_exceptions(user=Depends(get_current_user)):
    """החריגים לשעת הסגירה, מהיום והלאה."""
    with connect() as conn:
        return [exception_out(r) for r in upcoming_exceptions(conn)]


@router.post("/closing-exceptions")
def post_closing_exception(data=Body(None), user=Depends(require_caretaker)):
    """גוף הבקשה: {"date": "2026-12-18", "closing_time": "23:30", "note": "מסיבה"}. ההערה לא חובה."""
    return _run(create_exception, data)


@router.put("/closing-exceptions/{day}")
def put_closing_exception(day: str, data=Body(None), user=Depends(require_caretaker)):
    """גוף הבקשה: {"closing_time": "23:30", "note": "מסיבה"}."""
    return _save(update_exception, day, data, "אין חריג לתאריך הזה")


@router.delete("/closing-exceptions/{day}")
def delete_closing_exception(day: str, user=Depends(require_caretaker)):
    return _save(delete_exception, day, None, "אין חריג לתאריך הזה")
