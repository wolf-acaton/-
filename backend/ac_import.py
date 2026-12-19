"""ייבוא מזגנים מקובץ Excel (אישיו #34, FR-22).

מהטרמינל, בתיקייה backend:
    python -m ac_import samples/acs_sample.xlsx

מקוד אחר:
    with connect() as conn:
        summary = import_acs(conn, path_or_file)   # זורקת ImportFailed עם רשימת השגיאות

קודם בודקים את כל השורות. אם יש אפילו שגיאה אחת, לא מייבאים כלום.
"""

import argparse
import math
import re
import sys
import zipfile
from datetime import date, datetime
from itertools import islice

from openpyxl import load_workbook
from openpyxl.cell.cell import ERROR_CODES

from db.database import connect, db_path

TAG, ROOM, POSITION, MANUFACTURER, MODEL, YEAR, POWER, AGE, CONTROL = COLUMNS = (
    "תג", "חדר", "מיקום בחדר", "יצרן", "דגם", "שנה", "הספק", "חדש או ישן", "שיטת שליטה",
)
AGE_VALUES = {"חדש": 1, "ישן": 0}
CONTROL_VALUES = {"שלט": "ir", "שלט וממסר": "ir_relay"}

TAG_PATTERN = re.compile(r"AC-([0-9]+)-([1-9][0-9]?)")
MAX_ACS_IN_ROOM = 26  # אות אחת לכל מזגן: A עד Z
MIN_YEAR = 1980
MAX_POWER_KW = 50
MAX_ROWS = 5000
MAX_UNZIPPED_BYTES = 50 * 1024 * 1024  # קובץ xlsx הוא zip: קובץ קטן יכול להיפתח לענק
DIRECTION_MARKS = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e"))


class ImportFailed(ValueError):
    """הקובץ לא יובא. errors: רשימה של {"row": מספר השורה או None, "message": הבעיה}."""

    def __init__(self, errors):
        super().__init__(f"הקובץ לא יובא. מספר הבעיות: {len(errors)}")
        self.errors = errors


def _file_error(message):
    return ImportFailed([{"row": None, "message": message}])


def ac_id_from_tag(tag):
    """"AC-101-1" -> ("101-A", "101"). None כשהתג לא במבנה הנכון."""
    match = TAG_PATTERN.fullmatch(tag)
    if match is None or int(match[2]) > MAX_ACS_IN_ROOM:
        return None
    room_id, number = match[1], int(match[2])
    return f"{room_id}-{chr(ord('A') + number - 1)}", room_id


def _text(value):
    """תוכן התא כטקסט נקי. ב-Excel חדר 101 יכול להגיע כמספר, גם כ-101.0."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).translate(DIRECTION_MARKS).strip()


def _read_rows(file):
    """[(מספר השורה ב-Excel, {עמודה: טקסט})], בלי שורות ריקות."""
    try:
        with zipfile.ZipFile(file) as archive:
            too_big = sum(part.file_size for part in archive.infolist()) > MAX_UNZIPPED_BYTES
        if too_big:
            raise _file_error("הקובץ גדול מדי")
        workbook = load_workbook(file, read_only=True, data_only=True)
        try:
            lines = ([_text(v) for v in row] for row in workbook.worksheets[0].iter_rows(values_only=True))
            header = next(lines, [])
            filled = ((number, row) for number, row in enumerate(lines, start=2) if any(row))
            table = list(islice(filled, MAX_ROWS + 1))  # שורה אחת יותר, כדי לדעת שעברנו את הגבול
        finally:
            workbook.close()
    except ImportFailed:
        raise
    except FileNotFoundError:
        raise _file_error("הקובץ לא נמצא") from None
    except Exception:  # openpyxl זורק סוגים רבים של שגיאות על קובץ פגום
        raise _file_error("אי אפשר לקרוא את הקובץ. צריך קובץ Excel מסוג xlsx") from None

    missing = [c for c in COLUMNS if c not in header]
    if missing:
        raise _file_error(f"בשורה הראשונה חסרות העמודות: {', '.join(missing)}")
    doubled = [c for c in COLUMNS if header.count(c) > 1]
    if doubled:
        raise _file_error(f"יש עמודות שמופיעות פעמיים: {', '.join(doubled)}")
    if len(table) > MAX_ROWS:
        raise _file_error(f"יותר מדי שורות בקובץ. אפשר עד {MAX_ROWS}")

    places = {c: header.index(c) for c in COLUMNS}
    if not table:
        raise _file_error("אין מזגנים בקובץ")
    return [(number, {c: row[i] if i < len(row) else "" for c, i in places.items()}) for number, row in table]


def _number(text):
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _waits_for_reconnect(conn, ac_id):
    """True כשהממסר מנותק עכשיו. בלי ממסר בכרטיס, כיבוי הלילה לא היה מחבר אותו בבוקר."""
    last = conn.execute("SELECT action FROM decisions WHERE ac_id = ? AND would_do = 0 "
                        "AND action IN ('relay_on', 'relay_off') ORDER BY id DESC LIMIT 1", (ac_id,)).fetchone()
    return last is not None and last["action"] == "relay_off"


def _check_row(conn, cells, seen_tags):
    """בודקת שורה אחת. מחזירה (המזגן, רשימת הבעיות)."""
    problems = [f'בעמודה "{c}" יש שגיאת Excel: {text}' for c, text in cells.items() if text in ERROR_CODES]
    if problems:
        return {"tag": cells[TAG].upper()}, problems
    ac = {
        "position_in_room": cells[POSITION] or None,
        "manufacturer": cells[MANUFACTURER] or None,
        "model": cells[MODEL] or None,
        "year": None,
        "power_kw": None,
    }

    tag = ac["tag"] = cells[TAG].upper()
    parsed = ac_id_from_tag(tag)
    if not tag:
        problems.append("חסר תג")
    elif parsed is None:
        problems.append(f'התג "{tag}" לא תקין. צריך להיות כמו AC-101-1')
    elif tag in seen_tags:
        problems.append(f"התג {tag} כבר מופיע בשורה {seen_tags[tag]}")

    room_id = ac["room_id"] = cells[ROOM]
    if not room_id:
        problems.append("חסר חדר")
    elif conn.execute("SELECT 1 FROM rooms WHERE id = ?", (room_id,)).fetchone() is None:
        problems.append(f"החדר {room_id} לא קיים")
    elif parsed and parsed[1] != room_id:
        problems.append(f"התג {tag} לא מתאים לחדר {room_id}")
    elif parsed:
        ac["id"] = parsed[0]
        other = conn.execute("SELECT tag, room_id FROM acs WHERE (id = ? AND tag != ?) OR "
                             "(tag = ? AND room_id != ?)", (ac["id"], tag, tag, room_id)).fetchone()
        if other:
            problems.append(f"התג {tag} מתנגש עם המזגן {other['tag']} שרשום בחדר {other['room_id']}")

    if cells[YEAR]:
        year, newest = _number(cells[YEAR]), date.today().year + 1
        if year is None or not year.is_integer() or not MIN_YEAR <= year <= newest:
            problems.append(f'השנה "{cells[YEAR]}" לא תקינה. צריך מספר בין {MIN_YEAR} ל-{newest}')
        else:
            ac["year"] = int(year)
    if cells[POWER]:
        power = _number(cells[POWER])
        if power is None or not 0 < power <= MAX_POWER_KW:
            problems.append(f'ההספק "{cells[POWER]}" לא תקין. צריך מספר בקילוואט, עד {MAX_POWER_KW}')
        else:
            ac["power_kw"] = power

    for column, values, field in ((AGE, AGE_VALUES, "is_new"), (CONTROL, CONTROL_VALUES, "control_method")):
        if cells[column] in values:
            ac[field] = values[cells[column]]
        else:
            allowed = " או ".join(f'"{v}"' for v in values)
            problems.append(f'בעמודה "{column}" צריך לכתוב {allowed}')
    # מי שמחובר לממסר אפשר לנתק מרחוק, והממסר גם מודד את הזרם
    ac["has_relay"] = int(ac.get("control_method") == "ir_relay")
    if ac.get("control_method") == "ir" and "id" in ac and _waits_for_reconnect(conn, ac["id"]):
        problems.append("החשמל של המזגן מנותק עכשיו דרך הממסר. קודם מחברים אותו, ורק אז משנים ל\"שלט\"")
    return ac, problems


def _save(conn, ac, now):
    """מוסיפה או מעדכנת מזגן אחד. מחזירה True אם נוצר חדש."""
    # מזגן קיים: רק הפרטים שבקובץ. ההיסטוריה, השעות, המצב והראשי לא משתנים, ותא ריק לא מוחק ערך שמור
    updated = conn.execute(
        """UPDATE acs SET position_in_room = COALESCE(:position_in_room, position_in_room),
               manufacturer = COALESCE(:manufacturer, manufacturer), model = COALESCE(:model, model),
               year = COALESCE(:year, year), power_kw = COALESCE(:power_kw, power_kw),
               is_new = :is_new, control_method = :control_method,
               can_remote_power = :has_relay, has_current_sensor = :has_relay
           WHERE tag = :tag""", ac).rowcount
    if updated:
        return False
    conn.execute(
        """INSERT INTO acs (id, tag, room_id, position_in_room, manufacturer, model, year, power_kw,
               is_new, control_method, can_remote_power, has_current_sensor, is_main, added_at)
           VALUES (:id, :tag, :room_id, :position_in_room, :manufacturer, :model, :year, :power_kw,
               :is_new, :control_method, :has_relay, :has_relay, 0, :added_at)""", {**ac, "added_at": now})
    return True


def _choose_main(conn, room_id):
    """בחדר בלי מזגן ראשי: החדש הוא הראשי. אם צריך להכריע: לפי השנה, ואז לפי המספר בתג."""
    if conn.execute("SELECT 1 FROM acs WHERE room_id = ? AND is_main = 1", (room_id,)).fetchone():
        return
    conn.execute(
        "UPDATE acs SET is_main = 1 WHERE id = "
        "(SELECT id FROM acs WHERE room_id = ? ORDER BY is_new DESC, year DESC, id LIMIT 1)", (room_id,))


def import_acs(conn, file):
    """מייבאת את הקובץ (נתיב או קובץ פתוח). מחזירה סיכום:

    created / updated: כמה נוצרו וכמה עודכנו. missing: תגים שקיימים במסד ולא בקובץ (לא נמחקים).
    """
    acs, errors, seen_tags = [], [], {}
    for row_number, cells in _read_rows(file):
        ac, problems = _check_row(conn, cells, seen_tags)
        errors += [{"row": row_number, "message": p} for p in problems]
        seen_tags.setdefault(ac["tag"], row_number)
        acs.append(ac)
    if errors:
        raise ImportFailed(errors)

    now = datetime.now().isoformat(timespec="seconds")
    created = sum(_save(conn, ac, now) for ac in acs)
    for room_id in {ac["room_id"] for ac in acs}:
        _choose_main(conn, room_id)
    missing = [r["tag"] for r in conn.execute("SELECT tag FROM acs ORDER BY id") if r["tag"] not in seen_tags]
    return {"created": created, "updated": len(acs) - created, "missing": missing}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import ACs from an Excel file")
    parser.add_argument("file", help="path to the .xlsx file")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if not db_path().exists():
        print("אין עדיין מסד נתונים. קודם מריצים: python -m db.seed")
        return 1
    try:
        with connect() as conn:
            summary = import_acs(conn, args.file)
    except ImportFailed as e:
        print(e)
        for error in e.errors:
            print(f"  שורה {error['row']}: {error['message']}" if error["row"] else f"  {error['message']}")
        return 1
    print(f"הייבוא הסתיים. נוצרו: {summary['created']}, עודכנו: {summary['updated']}")
    if summary["missing"]:
        print(f"קיימים במסד ולא מופיעים בקובץ (לא נמחקו): {', '.join(summary['missing'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
