"""כל הגיליונות של מערכת השעות יחד, לפי סדר עדיפות.

עדיפות ראשונה (הכי מעודכנים, הם קובעים):
    AKLIMA_SHEET_KODESH_YB   מערכת קודש י"ב (כיתות ד)
    AKLIMA_SHEET_KODESH_YG   מערכת קודש י"ג (כיתות ה)
    AKLIMA_SHEET_KODESH_YD   מערכת קודש י"ד (כיתות ו). עד שיהיה גיליון: samples/kodesh_yd_demo.json
    AKLIMA_SHEET_SHUFRA      מערכת שופרא ("מערכת תשפ"ז מעודכנת")
    AKLIMA_TIMETABLE_SHEET   חדרי מחשבים (google_timetable.py, כמו קודם)
עדיפות אחרונה:
    AKLIMA_SHEET_ROOMS       תפוסה כללית ("חדרים - טבלה דו שבועית"), כולל ההשתלמויות.
                             משלים רק חדר ושעה שאף גיליון אחר לא כתב עליהם.
                             ממנו גם השיוך כיתה -> חדר שהקודש צריך.

כל ערך הוא קישור לגיליון (או רק המזהה שלו), או נתיב לקובץ JSON עם התאים (לנתוני דמו).
כל המשתנים לא חובה: גיליון שלא הוגדר פשוט לא נקרא.

BR-19a: אם גיליון אחד לא זמין, לא מעדכנים כלום וממשיכים לפי הגרסה האחרונה (וההתראה אומרת איזה גיליון).
כך גיליון שנפל לא "מבטל" את כל השיעורים שלו.
"""

import json
from pathlib import Path

from assistant import setting
from bells import is_winter
from sheet_parsers import (computer_tab_title, parse_computer_grid, parse_kodesh, parse_rooms_grid, parse_shufra,
                           room_id, tab_for_day)
from sheet_parsers import WEEKDAYS
from timetable import TimetableUnavailable

BACKEND_DIR = Path(__file__).resolve().parent

KODESH = [("AKLIMA_SHEET_KODESH_YB", "קודש י\"ב"),
          ("AKLIMA_SHEET_KODESH_YG", "קודש י\"ג"),
          ("AKLIMA_SHEET_KODESH_YD", "קודש י\"ד")]
SHUFRA = ("AKLIMA_SHEET_SHUFRA", "שופרא")
ROOMS = ("AKLIMA_SHEET_ROOMS", "תפוסה כללית")
KODESH_DAYS = {6, 0, 1, 2, 3}  # ראשון עד חמישי (date.weekday)


# ---------- הגדרות ----------

def _value(env):
    return (setting(env) or "").strip()


def configured():
    """יש לפחות גיליון אחד מהחדשים?"""
    return any(_value(env) for env, _ in KODESH + [SHUFRA, ROOMS])


def _is_file(value):
    return value.lower().endswith(".json")


def _sheet_id(value):
    from google_timetable import SHEET_URL
    match = SHEET_URL.search(value)
    if match:
        return match.group(1), (int(match.group(2)) if match.group(2) else None)
    return value, None


# ---------- קריאה ----------

def _read_file(value):
    path = Path(value)
    if not path.is_absolute():
        path = BACKEND_DIR / path
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise TimetableUnavailable(f"אי אפשר לקרוא את {path.name}: {e}") from None
    return data


class Reader:
    """קורא לשונית מגיליון או מקובץ. fetch / list_tabs ניתנים להחלפה בבדיקות."""

    def __init__(self, fetch=None, list_tabs=None, fetch_grid=None):
        if fetch is None or list_tabs is None or fetch_grid is None:
            from google_timetable import fetch_grid as google_grid, fetch_values, list_tabs as google_tabs
            fetch, list_tabs, fetch_grid = fetch or fetch_values, list_tabs or google_tabs, fetch_grid or google_grid
        self.fetch, self.list_tabs, self.fetch_grid = fetch, list_tabs, fetch_grid

    def values(self, value):
        """התאים של הלשונית שבקישור (או הראשונה)."""
        if _is_file(value):
            data = _read_file(value)
            return data if isinstance(data, list) and (not data or isinstance(data[0], list)) else []
        return self.fetch(*_sheet_id(value))

    def day_values(self, value, day):
        """התאים של הלשונית של day (גיליון התפוסה: לשונית לכל יום). None = אין לשונית ליום הזה.
        כשהטבלה הדו-שבועית לא עודכנה, לוקחים את אותו יום בשבוע מהטבלה הקיימת: עדיף על יום בלי שיעורים בכלל."""
        if _is_file(value):  # קובץ דמו: {"ראשון י טבת": [[...]], ...}
            data = _read_file(value)
            tabs = list(enumerate(data)) if isinstance(data, dict) else []
            gid = tab_for_day([(i, name) for i, name in tabs], day, fallback=True)
            return data[tabs[gid][1]] if gid is not None else None
        spreadsheet_id, _ = _sheet_id(value)
        gid = tab_for_day(self.list_tabs(spreadsheet_id), day, fallback=True)
        return None if gid is None else self.fetch(spreadsheet_id, gid)


def computer_sheet_source(value, reader=None):
    """גיליון חדרי המחשבים (AKLIMA_TIMETABLE_SHEET): הלשונית "יום ראשון" / "יום שני"... של היום.
    משך שיעור לפי גובה התא הממוזג, ולכן קוראים את הגיליון עם המיזוגים."""

    def source(day):
        r = reader or Reader()
        spreadsheet_id, _ = _sheet_id(value)
        tabs = r.list_tabs(spreadsheet_id)
        title = computer_tab_title(tabs, day)
        if title is None:
            if day.weekday() == 5:
                return []
            raise TimetableUnavailable(f"אין לשונית \"יום {WEEKDAYS[day.weekday()]}\"")
        gid = next(g for g, t in tabs if t == title)
        values, merges = r.fetch_grid(spreadsheet_id, gid)
        return parse_computer_grid(values, merges)

    return source


def room_names():
    """איך חדר עשוי להיכתב בגיליונות -> הקוד שלו במסד.
    חדרי מחשבים לפי השם ולפי המספר הישן ("אפרסק", "415" -> "4C06", כמו ב-google_timetable),
    וכל חדר אחר שיש לו שם."""
    from db.database import connect
    from google_timetable import computer_rooms
    with connect() as conn:
        names = {r["name"].strip(): r["id"] for r in conn.execute("SELECT id, name FROM rooms WHERE name IS NOT NULL")}
    names.update(computer_rooms())
    return names


def room_ids():
    """(כל החדרים, חדרי המחשבים) – בשביל לצמצם את הסנכרון כשגיליון חדרי המחשבים לא נקרא."""
    from db.database import connect
    with connect() as conn:
        rows = conn.execute("SELECT id, is_computer_room FROM rooms").fetchall()
    return {r["id"] for r in rows}, {r["id"] for r in rows if r["is_computer_room"]}


def winter_now():
    from db.database import connect
    with connect() as conn:
        return is_winter(conn)


# ---------- המקור המאוחד ----------

def _overlaps(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


def combine(first, last):
    """first: שיעורים מהגיליונות שקובעים. last: מהתפוסה הכללית – רק מה שלא מתנגש."""
    out, seen = [], set()
    for lesson in first:
        key = (lesson["room"], lesson["start"])
        if key not in seen:
            seen.add(key)
            out.append(lesson)
    by_room = {}
    for lesson in out:
        by_room.setdefault(lesson["room"], []).append(lesson)
    for lesson in last:
        if any(_overlaps(lesson, other) for other in by_room.get(lesson["room"], [])):
            continue  # הגיליון הספציפי כבר קובע לחדר הזה בשעה הזאת
        out.append(lesson)
        by_room.setdefault(lesson["room"], []).append(lesson)
    return out


def all_sheets_source(reader=None, names=room_names, winter=winter_now, computer=None, rooms=room_ids):
    """מקור לסנכרון (timetable.sync_timetable): מחזיר את השיעורים של היום מכל הגיליונות.
    computer: המקור של חדרי המחשבים (google_timetable), אם הוגדר.

    גיליון חדרי המחשבים לא עוצר את השאר: כשהוא לא נקרא, הסנכרון לא נוגע בחדרי המחשבים
    (נשארים לפי הגרסה האחרונה), השאר מתעדכנים, והתקלה מופיעה ברשימת השורות שלא נקלטו."""

    def read(label, func):
        try:
            return func()
        except TimetableUnavailable as e:
            raise TimetableUnavailable(f"{label}: {e}") from None
        except ValueError as e:  # מבנה הגיליון השתנה
            raise TimetableUnavailable(f"{label}: {e}") from None

    def source(day):
        r = reader or Reader()
        is_winter_now = winter()
        first, last, classes = [], [], {}

        rooms_value = _value(ROOMS[0])
        if rooms_value:
            grid = read(ROOMS[1], lambda: r.day_values(rooms_value, day))
            if grid is None and day.weekday() != 5:
                raise TimetableUnavailable(f"{ROOMS[1]}: אין לשונית ליום הזה (אולי צריך לעדכן את הטבלה הדו-שבועית)")
            if grid:
                last, classes = parse_rooms_grid(grid, is_winter_now)

        if day.weekday() in KODESH_DAYS:
            for env, label in KODESH:
                value = _value(env)
                if not value:
                    continue
                if not classes:
                    raise TimetableUnavailable(f"{label}: אין שיוך של כיתות לחדרים (צריך את גיליון התפוסה, {ROOMS[0]})")
                first += read(label, lambda v=value: parse_kodesh(r.values(v), classes, is_winter_now))

        shufra_value = _value(SHUFRA[0])
        if shufra_value:
            first += read(SHUFRA[1], lambda: parse_shufra(r.values(shufra_value), day, {}))

        source.rooms = None
        problem = None
        if computer is not None:
            try:
                first += computer(day)
            except Exception as e:  # כל תקלה בגיליון הזה – רק חדרי המחשבים נשארים כמו שהם
                everything, computers = rooms()
                source.rooms = everything - computers
                problem = {"room": f"חדרי מחשבים – הגיליון לא נקרא: {e}", "start": "00:00", "end": "00:01"}

        aliases = names()

        def find(text):
            """"אפרסק 419" -> לפי הטקסט, לפי השם ("אפרסק") או לפי המספר ("419")."""
            text = str(text)
            if text in aliases:
                return aliases[text]
            first = text.split()[0] if text.split() else text
            number = room_id(text)
            return aliases.get(first) or aliases.get(number) or number or text

        resolve = lambda rows: [{**x, "room": find(x["room"])} for x in rows]  # noqa: E731
        return combine(resolve(first), resolve(last)) + ([problem] if problem else [])

    source.rooms = None  # המקור אחראי על כל החדרים
    return source


# ---------- בדיקה משורת הפקודה ----------

def _preview(day_text=None):
    """python -m timetable_sheets preview [YYYY-MM-DD] – מה ייקלט ביום הזה מכל הגיליונות (בלי לשמור)."""
    import sys
    from datetime import date

    from db.database import connect
    from google_timetable import sheet_config

    day = date.fromisoformat(day_text) if day_text else date.today()
    if not configured():
        sys.exit("לא הוגדר אף גיליון. ההסבר ב-README: \"כל הגיליונות של מערכת השעות\".")
    try:
        lessons = all_sheets_source(computer=computer_sheet_source(setting("AKLIMA_TIMETABLE_SHEET")) if sheet_config() else None)(day)
    except TimetableUnavailable as e:
        sys.exit(f"שגיאה: {e}")
    with connect() as conn:
        known = {r["id"] for r in conn.execute("SELECT id FROM rooms")}
    ok = [x for x in lessons if x["room"] in known]
    bad = [x for x in lessons if x["room"] not in known]
    for x in sorted(ok, key=lambda x: (x["room"], x["start"])):
        print(f'{x["room"]:>6}  {x["start"]}-{x["end"]}  {x["subject"]}')
    print(f"\n{len(ok)} שיעורים ייקלטו ל-{day}.")
    if bad:
        print(f"{len(bad)} לא ייקלטו (חדר שלא במערכת):")
        for room in sorted({x["room"] for x in bad}):
            print("   ", room)


if __name__ == "__main__":
    import sys
    args = sys.argv[1:]
    if args[:1] == ["preview"]:
        _preview(args[1] if len(args) > 1 else None)
    else:
        print("python -m timetable_sheets preview [YYYY-MM-DD]")
