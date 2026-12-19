"""עריכת כרטיס מזגן והוספת מזגן חדש (אישיו #35, FR-22). רק אב הבית.

אותם כללים כמו בייבוא מ-Excel (#34, ac_import.py): תג במבנה AC-101-1, שנה והספק הגיוניים,
ושיטת שליטה "שלט" או "שלט וממסר".

    with connect() as conn:
        update_ac(conn, "AC-101-1", {"model": "Platinum 24", "is_main": True})
        tag = create_ac(conn, {"room_id": "101", "manufacturer": "Tadiran"})   # התג נבחר לבד: AC-101-3

ההיסטוריה, שעות העבודה והמצב (תקין / חשד / תקול) לא משתנים מכאן: הם מגיעים מהמערכת עצמה.
"""

import math
from datetime import date, datetime

from ac_import import MAX_ACS_IN_ROOM, MAX_POWER_KW, MIN_YEAR, _waits_for_reconnect, ac_id_from_tag

# השדות שאפשר לשנות בכרטיס
TEXT_FIELDS = {"position_in_room": 100, "manufacturer": 100, "model": 100}
FIELDS = (*TEXT_FIELDS, "year", "power_kw", "is_new", "control_method", "is_main")
CONTROL_METHODS = ("ir", "ir_relay")


class CardError(ValueError):
    """נתון לא תקין בכרטיס. ההודעה בעברית, להצגה למשתמשת."""


def _clean(data):
    """בודקת את השדות שנשלחו ומחזירה אותם מוכנים לשמירה. שדה שלא נשלח לא משתנה."""
    unknown = set(data) - set(FIELDS) - {"room_id", "tag"}
    if unknown:
        raise CardError(f"שדות לא מוכרים: {', '.join(sorted(unknown))}")
    out = {}
    for field, max_len in TEXT_FIELDS.items():
        if field in data:
            value = data[field]
            if value is not None and not isinstance(value, str):
                raise CardError("צריך טקסט")
            value = (value or "").strip()
            if len(value) > max_len:
                raise CardError(f"טקסט ארוך מדי (עד {max_len} תווים)")
            out[field] = value or None
    if "year" in data and data["year"] not in (None, ""):
        year, newest = data["year"], date.today().year + 1
        if isinstance(year, bool) or not isinstance(year, (int, float)) or not math.isfinite(year) \
                or year != int(year) \
                or not MIN_YEAR <= year <= newest:
            raise CardError(f"השנה צריכה להיות מספר בין {MIN_YEAR} ל-{newest}")
        out["year"] = int(year)
    elif "year" in data:
        out["year"] = None
    if "power_kw" in data and data["power_kw"] not in (None, ""):
        power = data["power_kw"]
        if isinstance(power, bool) or not isinstance(power, (int, float)) or not math.isfinite(power) \
                or not 0 < power <= MAX_POWER_KW:
            raise CardError(f"ההספק צריך להיות מספר בקילוואט, גדול מ-0 ועד {MAX_POWER_KW}")
        out["power_kw"] = float(power)
    elif "power_kw" in data:
        out["power_kw"] = None
    for field in ("is_new", "is_main"):
        if field in data:
            if not isinstance(data[field], bool):
                raise CardError("צריך כן או לא")
            out[field] = int(data[field])
    if "control_method" in data:
        if data["control_method"] not in CONTROL_METHODS:
            raise CardError('שיטת השליטה צריכה להיות "שלט" או "שלט וממסר"')
        out["control_method"] = data["control_method"]
        # מי שמחובר לממסר אפשר לנתק מרחוק, והממסר גם מודד את הזרם (כמו בייבוא)
        out["can_remote_power"] = out["has_current_sensor"] = int(data["control_method"] == "ir_relay")
    return out


def _make_main(conn, ac_id, room_id):
    """בכל חדר יש מזגן ראשי אחד: מי שנבחר הופך לראשי, והאחרים למשניים."""
    conn.execute("UPDATE acs SET is_main = CASE WHEN id = ? THEN 1 ELSE 0 END WHERE room_id = ?",
                  (ac_id, room_id))


def update_ac(conn, tag, data):
    """עורכת את הכרטיס של המזגן עם התג הזה. זורקת CardError כשמשהו לא תקין."""
    tag = str(tag).strip().upper()
    ac = conn.execute("SELECT id, room_id, is_main, control_method FROM acs WHERE tag = ?", (tag,)).fetchone()
    if ac is None:
        raise CardError("המזגן לא נמצא")
    if "room_id" in data and str(data["room_id"]) != ac["room_id"] or "tag" in data and str(data["tag"]).strip().upper() != tag:
        raise CardError("אי אפשר לשנות חדר או תג. התג מודבק על המזגן")
    data = {k: v for k, v in data.items() if k not in ("room_id", "tag")}
    values = _clean(data)

    if values.get("control_method") == "ir" and ac["control_method"] == "ir_relay" \
            and _waits_for_reconnect(conn, ac["id"]):
        raise CardError('החשמל של המזגן מנותק עכשיו דרך הממסר. קודם מחברים אותו, ורק אז משנים ל"שלט"')

    main = values.pop("is_main", None)
    if main == 0 and ac["is_main"]:
        raise CardError("בכל חדר צריך מזגן ראשי. כדי לשנות, בוחרים מזגן אחר בחדר כראשי")
    if values:
        sets = ", ".join(f"{field} = :{field}" for field in values)
        conn.execute(f"UPDATE acs SET {sets} WHERE id = :id", {**values, "id": ac["id"]})
    if main == 1 and not ac["is_main"]:
        _make_main(conn, ac["id"], ac["room_id"])
    return tag


def _next_tag(conn, room_id):
    used = {row["tag"] for row in conn.execute("SELECT tag FROM acs WHERE room_id = ?", (room_id,))}
    for number in range(1, MAX_ACS_IN_ROOM + 1):
        tag = f"AC-{room_id}-{number}"
        if tag not in used:
            return tag
    raise CardError(f"בחדר {room_id} כבר יש {MAX_ACS_IN_ROOM} מזגנים")


def create_ac(conn, data):
    """מוסיפה מזגן חדש. room_id חובה. בלי tag, נבחר התג הפנוי הבא בחדר. מחזירה את התג."""
    room_id = str(data.get("room_id") or "").strip()
    if not room_id:
        raise CardError("צריך לבחור חדר")
    if conn.execute("SELECT 1 FROM rooms WHERE id = ?", (room_id,)).fetchone() is None:
        raise CardError(f"החדר {room_id} לא קיים")

    tag = str(data.get("tag") or "").strip().upper() or _next_tag(conn, room_id)
    parsed = ac_id_from_tag(tag)
    if parsed is None:
        raise CardError(f'התג "{tag}" לא תקין. צריך להיות כמו AC-{room_id}-1')
    ac_id, tag_room = parsed
    if tag_room != room_id:
        raise CardError(f"התג {tag} לא מתאים לחדר {room_id}")
    taken = conn.execute("SELECT tag FROM acs WHERE tag = ? OR id = ?", (tag, ac_id)).fetchone()
    if taken:
        raise CardError(f"כבר יש מזגן עם התג {taken['tag']}")

    values = _clean({k: v for k, v in data.items() if k not in ("room_id", "tag")})
    values.setdefault("control_method", "ir")
    values.setdefault("can_remote_power", 0)
    values.setdefault("has_current_sensor", 0)
    values.setdefault("is_new", 0)
    first_in_room = conn.execute("SELECT 1 FROM acs WHERE room_id = ?", (room_id,)).fetchone() is None
    make_main = values.pop("is_main", 0) == 1 or first_in_room  # מזגן ראשון בחדר הוא תמיד הראשי

    row = {key: values.get(key) for key in (*TEXT_FIELDS, "year", "power_kw", "is_new", "control_method",
                                              "can_remote_power", "has_current_sensor")}
    conn.execute(
        """INSERT INTO acs (id, tag, room_id, position_in_room, manufacturer, model, year, power_kw,
               is_new, control_method, can_remote_power, has_current_sensor, is_main, added_at)
           VALUES (:id, :tag, :room_id, :position_in_room, :manufacturer, :model, :year, :power_kw,
               :is_new, :control_method, :can_remote_power, :has_current_sensor, 0, :added_at)""",
        {**row, "id": ac_id, "tag": tag, "room_id": room_id,
         "added_at": datetime.now().isoformat(timespec="seconds")},
    )
    if make_main:
        _make_main(conn, ac_id, room_id)
    return tag
