"""כללים והגדרות (אישיו #14, FR-14).

כל משתמשת מחוברת יכולה לקרוא. רק אב הבית משנה: ערכי כלל, הפעלה וכיבוי של כלל,
הגדרות (שעת הסגירה, מחיר קוט"ש, מצב "מעקב בלבד") ושעת סיום של שנתון.
השינוי נשמר במסד ונכנס לתוקף בלי לשנות קוד.
"""

import json
import re

from fastapi import APIRouter, Body, Depends, HTTPException

from auth.current_user import get_current_user
from auth.permissions import CARETAKER
from db.database import connect

router = APIRouter(prefix="/api", tags=["settings"])

TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# BR-04 (חימום מראש) בוטל בחלק א' (החלטה 4): אין חימום אוטומטי, ולכן אי אפשר להפעיל אותו.
CANCELLED_RULES = {"BR-04"}
# ערכים שמפנים למקום אחר (להגדרה, לטבלת השנתונים, לסוף השיעור) ולא משתנים במסך הכללים.
READ_ONLY_PARAMS = {"setting", "from", "valid_until"}
# מחיר מזגן חדש: שאלה פתוחה באפיון, לכן מותר להשאיר ריק.
NULLABLE_PARAMS = {"new_ac_price"}

# לכל הגדרה: איזה סוג ערך היא מקבלת.
SETTING_KINDS = {
    "closing_time": "time",
    "night_reconnect_time": "time",
    "kwh_price": "price",
    "monitoring_only": "flag",
}


class SettingsError(ValueError):
    """קלט לא תקין. ההודעה בעברית, ומוצגת למשתמשת כמו שהיא."""


# ---------- בדיקת ערכים ----------

def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_time(value, label):
    if not isinstance(value, str) or not TIME_PATTERN.match(value):
        raise SettingsError(f"{label}: צריך שעה בפורמט HH:MM, למשל 22:00")


def _check_number(value, label, positive=False):
    if not _is_number(value):
        raise SettingsError(f"{label}: צריך מספר")
    if positive and value <= 0:
        raise SettingsError(f"{label}: צריך מספר גדול מאפס")
    if value < 0:
        raise SettingsError(f"{label}: המספר לא יכול להיות שלילי")


def _check_flag(value, label):
    if not isinstance(value, bool):
        raise SettingsError(f"{label}: צריך true או false")


def _check_object(data):
    if not isinstance(data, dict):
        raise SettingsError("הבקשה צריכה להיות אובייקט JSON")
    return data


def _find(conn, table, column, value):
    """שורה אחת לפי המפתח שלה, או None. table ו-column הם תמיד קבועים מהקוד הזה."""
    return conn.execute(f"SELECT * FROM {table} WHERE {column} = ?", (value,)).fetchone()


# ---------- כללים ----------

def rule_out(row):
    return {
        "code": row["code"],
        "name": row["name"],
        "part": row["part"],
        "params": json.loads(row["params"]),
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


def _updated_params(rule, new_params):
    """הפרמטרים של הכלל אחרי השינוי. מותר לשנות רק פרמטרים שכבר קיימים בכלל."""
    params = json.loads(rule["params"])
    for key, value in _check_object(new_params).items():
        if key not in params:
            raise SettingsError(f"לכלל {rule['code']} אין ערך בשם {key}")
        _check_param(rule["code"], key, params[key], value)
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
    rule = _find(conn, "rules", "code", code)
    if rule is None:
        return None
    if not changes:
        raise SettingsError("לא נשלח שום שינוי")
    if set(changes) - {"params", "is_active"}:
        raise SettingsError("אפשר לשנות רק params ו-is_active")
    params = _updated_params(rule, changes["params"]) if "params" in changes else json.loads(rule["params"])
    is_active = _updated_active(rule, changes["is_active"]) if "is_active" in changes else bool(rule["is_active"])
    conn.execute("UPDATE rules SET params = ?, is_active = ? WHERE code = ?",
                 (json.dumps(params, ensure_ascii=False), int(is_active), code))
    return _find(conn, "rules", "code", code)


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


def update_setting(conn, key, data):
    row = _find(conn, "settings", "key", key)
    if row is None or key not in SETTING_KINDS:
        return None
    value = _check_object(data).get("value")
    text = _setting_to_db(SETTING_KINDS[key], value, row["description"])
    conn.execute("UPDATE settings SET value = ? WHERE key = ?", (text, key))
    return _find(conn, "settings", "key", key)


def update_grade_end_time(conn, grade_id, data):
    if _find(conn, "grades", "id", grade_id) is None:
        return None
    day_end_time = _check_object(data).get("day_end_time")
    _check_time(day_end_time, "שעת סיום הלימודים")
    conn.execute("UPDATE grades SET day_end_time = ? WHERE id = ?", (day_end_time, grade_id))
    return _find(conn, "grades", "id", grade_id)


# ---------- כתובות ----------

def require_caretaker(user=Depends(get_current_user)):
    if user["role"] != CARETAKER:
        raise HTTPException(status_code=403, detail="רק אב הבית יכול לשנות כללים והגדרות")
    return user


def _save(update, key, data, missing):
    """מריצה שינוי במסד ומתרגמת את התוצאה לתשובה: 404 כשלא נמצא, 400 על קלט לא תקין."""
    try:
        with connect() as conn:
            row = update(conn, key, data)
    except SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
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
