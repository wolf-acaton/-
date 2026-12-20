"""The real ACs of the seminary, from the survey file.

The source is the Excel file data/acs.xlsx (one row per AC, the tag on the sticker is the key).
The seed reads data/acs.csv, a copy of the same table, so no extra library is needed.

After changing the Excel, rebuild the CSV from the backend folder (needs openpyxl):
    python -m db.real_data

What is not in the file stays empty (NULL) - we don't invent values for the real ACs.
An AC whose row is missing details or has a "to check" note gets needs_check = 1.
"""

import csv
import re
import sys
from datetime import date, datetime
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
XLSX_PATH = DATA_DIR / "acs.xlsx"
CSV_PATH = DATA_DIR / "acs.csv"

# The columns, exactly as in the Excel
COLUMNS = ["תג", "חדר", "קומה", "מיקום בחדר", "יצרן", "דגם", "שנה", "הספק (kW)", "חדש או ישן",
           "ראשי או משני", "שיטת שליטה", "WiFi", "בדיקה אחרונה", "הערות"]

FLOORS = {"א": 1, "ב": 2, "ג": 3, "ד": 4, "ה": 5}

# A note that means someone still has to go and check
CHECK_WORDS = ("לבדוק", "לוודא", "לא ברור", "נעול", "לא נבדק")
# A room that is used by the computers or servers (and is protected from heat, BR-10)
COMPUTER_WORDS = ("מחשבים", "שרתים")
# A room that is not a classroom of a grade (no lessons, no secretary)
# (checked in the notes and in the room name)
NOT_CLASSROOM_WORDS = ("מנהל", "ציוד", "שרתים", "השתלמויות", "ספרייה", "עיון", "מורה", "מורות", "הרב",
                       "מזכיר", "ריכוז", "פעילות", "מרכזייה", "חינוך מיוחד", "בחצר")
# A note that the AC is not working right now
NOT_WORKING_WORDS = ("לא עובד",)

TAG_RE = re.compile(r"^AC-(?P<room>[0-9A-Z]+)-(?P<number>\d+)$")


class RealDataError(ValueError):
    pass


def ac_letter(number):
    """1 -> A, 2 -> B ... like the simulator and the sensor messages ("101-A")."""
    if not 1 <= number <= 26:
        raise RealDataError(f"מספר מזגן לא תקין: {number}")
    return chr(ord("A") + number - 1)


def parse_floor(text):
    letter = str(text).strip().rstrip("'׳").strip()
    if letter not in FLOORS:
        raise RealDataError(f"קומה לא מוכרת: {text}")
    return FLOORS[letter]


def _text(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _number(value, kind=float):
    value = _text(value)
    if value is None:
        return None
    try:
        return kind(float(value))
    except ValueError:
        raise RealDataError(f"ערך מספרי לא תקין: {value}") from None


def _yes_no(value, yes, no=()):
    value = _text(value)
    if value is None:
        return None
    if value in yes:
        return 1
    if value in no:
        return 0
    raise RealDataError(f"ערך לא מוכר: {value}")


def _date(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return date.fromisoformat(str(value).strip()[:10]).isoformat()


def _has(text, words):
    return text is not None and any(w in text for w in words)


def parse_row(row):
    """One row of the table (a dict by the Hebrew column names) -> one AC."""
    tag = _text(row.get("תג"))
    match = TAG_RE.match(tag or "")
    if not match:
        raise RealDataError(f"תג לא תקין: {tag}")
    # The room code comes from the tag: "101", or "2C03" for a room that has a name and no number.
    # Then the "חדר" column holds its name ("תפוח", "מזכירות ו'").
    room_id = match["room"]
    room_col = _text(row.get("חדר"))
    if room_col is None:
        raise RealDataError(f"חסר חדר בשורה של {tag}")
    if room_id.isdigit() and room_col != room_id:
        raise RealDataError(f"התג {tag} לא מתאים לחדר {room_col}")
    room_name = None if room_col == room_id else room_col

    notes = _text(row.get("הערות"))
    manufacturer = _text(row.get("יצרן"))
    age = _text(row.get("חדש או ישן"))
    main = _text(row.get("ראשי או משני"))
    control = _text(row.get("שיטת שליטה"))
    return {
        "id": f"{room_id}-{ac_letter(int(match['number']))}",
        "tag": tag,
        "room_id": room_id,
        "room_name": room_name,
        "floor": parse_floor(row.get("קומה")),
        "position_in_room": _text(row.get("מיקום בחדר")),
        "manufacturer": manufacturer,
        "model": _text(row.get("דגם")),
        "year": _number(row.get("שנה"), int),
        "power_kw": _number(row.get("הספק (kW)")),
        "is_new": _yes_no(age, yes=("חדש",), no=("ישן", "ישן מאוד")),
        "age_label": age,
        "is_main": _yes_no(main, yes=("ראשי",), no=("משני",)),
        "control_method": {"IR": "ir", "ir": "ir", "IR + ממסר": "ir_relay", "ir_relay": "ir_relay"}.get(control)
        if control else None,
        "has_wifi": _yes_no(row.get("WiFi"), yes=("כן",), no=("לא",)),
        "last_checked": _date(row.get("בדיקה אחרונה")),
        "notes": notes,
        "needs_check": 1 if manufacturer is None or _has(notes, CHECK_WORDS) else 0,
        "is_computer": _has(notes, COMPUTER_WORDS),
        "not_classroom": _has(notes, NOT_CLASSROOM_WORDS) or _has(room_name, NOT_CLASSROOM_WORDS),
        "not_working": _has(notes, NOT_WORKING_WORDS),
    }


def load_acs(path=CSV_PATH):
    """All the real ACs, in the order of the file."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    acs = [parse_row(r) for r in rows if any((v or "").strip() for v in r.values())]
    seen = set()
    for ac in acs:
        if ac["tag"] in seen:
            raise RealDataError(f"תג כפול: {ac['tag']}")
        seen.add(ac["tag"])
    return acs


def load_rooms(acs):
    """The rooms, built from the ACs: a room is a computer room / not a classroom
    if any of its ACs says so."""
    rooms = {}
    for ac in acs:
        room = rooms.setdefault(ac["room_id"], {
            "id": ac["room_id"], "name": ac["room_name"], "floor": ac["floor"],
            "is_computer": False, "not_classroom": False,
        })
        if room["floor"] != ac["floor"]:
            raise RealDataError(f"החדר {ac['room_id']} מופיע בשתי קומות")
        room["is_computer"] |= ac["is_computer"]
        room["not_classroom"] |= ac["not_classroom"]
    for room in rooms.values():
        if room["is_computer"]:
            room["not_classroom"] = False
    return list(rooms.values())


def planned_relays(acs, rooms):
    """המזגנים שיקבלו קונטקטור עם ממסר ומדידת זרם (אישיו #11), לסימולציה על החדרים האמיתיים (#49).

    בסקר עוד אין "שיטת שליטה", ולכן בבניין האמיתי כל מזגן הוא IR בלבד. כדי להראות בסימולטור את
    מה שהמערכת תעשה כשהרכיבים יותקנו, data="real_planned" מניח את ההתקנה המתוכננת, כמו בנתוני הדמה:
    - חדר מחשבים: כל המזגנים.
    - כל חדר אחר: המזגן הראשי, ואם בסקר אף מזגן בחדר לא מסומן כראשי – הראשון (A).
    מזגן שהסקר כבר אומר עליו "IR + ממסר" נשאר כזה. קובץ הסקר לא משתנה.
    """
    computer = {r["id"] for r in rooms if r["is_computer"]}
    by_room = {}
    for ac in acs:
        by_room.setdefault(ac["room_id"], []).append(ac)
    chosen = {ac["id"] for ac in acs if ac["control_method"] == "ir_relay"}
    for room_id, room_acs in by_room.items():
        if room_id in computer:
            chosen |= {ac["id"] for ac in room_acs}
            continue
        mains = [ac for ac in room_acs if ac["is_main"] == 1]
        chosen.add((mains or sorted(room_acs, key=lambda a: a["id"]))[0]["id"])
    return chosen


def xlsx_to_csv(xlsx_path=XLSX_PATH, csv_path=CSV_PATH):
    """Copy the Excel table to the CSV that the seed reads."""
    import openpyxl  # only needed here

    ws = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True).active
    rows = ws.iter_rows(values_only=True)
    header = [_text(h) for h in next(rows)]
    if header[:len(COLUMNS)] != COLUMNS:
        raise RealDataError(f"העמודות בקובץ לא כמו שצריך: {header}")
    count = 0
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        for row in rows:
            row = list(row[:len(COLUMNS)])
            if not any(v not in (None, "") for v in row):
                continue
            out = []
            for value in row:
                if isinstance(value, (datetime, date)):
                    value = _date(value)
                elif isinstance(value, float) and value.is_integer():
                    value = int(value)
                out.append("" if value is None else value)
            writer.writerow(out)
            count += 1
    load_acs(csv_path)  # check that every row can be read
    return count


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else XLSX_PATH
    n = xlsx_to_csv(src)
    print(f"{n} ACs copied from {src} to {CSV_PATH}")
