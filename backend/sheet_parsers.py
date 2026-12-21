"""קריאת הגיליונות האמיתיים של הסמינר -> שיעורים במבנה של timetable.py.

כל פונקציה כאן מקבלת את התאים של לשונית (רשימת שורות של טקסט, כמו ש-fetch_values מחזירה)
ומחזירה רשימת שיעורים: {"room", "start", "end", "subject"}. בלי רשת ובלי מסד, כדי שיהיה קל לבדוק.

ארבעה מבנים:
- קודש (יב, יג, יד): שורת כותרת "יב 1 | יב 2 ...", ובכל שורה מספר שיעור ושם מורה לכל כיתה.
  אין בגיליון חדר, אז החדר נלקח מהשיוך כיתה -> חדר שבגיליון התפוסה. השעות לפי מערכת הצלצולים.
  שכבות: יב = ד, יג = ה, יד = ו (כך הכיתות כתובות בגיליון התפוסה).
- שופרא ("מערכת תשפ"ז"): בלוק של 3 עמודות לכל יום בשבוע: קורס, שעה ("16:30-22:30"), חדר.
- תפוסה כללית ("חדרים - טבלה דו שבועית"): לשונית לכל יום ("ראשון י טבת"). בכל קומה:
  שורת מספרי חדרים, שורת הכיתה הקבועה של כל חדר, שיעורים 1-8 ואז שעות עגולות (15:00 ... 22:00).
"""

import re
from datetime import datetime, timedelta

from bells import period_times

GRADE_LETTER = {"יב": "ד", "יג": "ה", "יד": "ו"}
WEEKDAYS = {6: "ראשון", 0: "שני", 1: "שלישי", 2: "רביעי", 3: "חמישי", 4: "שישי", 5: "שבת"}

ROOM_TOKEN = re.compile(r"\b(\d[Cc]\d{2}|\d{3})")
CLASS_CELL = re.compile(r"^([דהו])\s*[/'׳]?\s*(\d{1,2})$")
KODESH_HEADER = re.compile(r"^(יב|יג|יד)\s*(\d{1,2})$")
TIME_RANGE = re.compile(r"(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})")
HOUR_CELL = re.compile(r"^(\d{1,2}):(\d{2})$")
# תא בגיליון התפוסה שאומר שהחדר לא בשימוש – לא מקררים
# וגם הערות שכתובות בתוך הטבלה ("חדרי סימולציות - בתאום עם ...") – הן לא שיעור
NOT_IN_USE = ("שיפוצים", "מעבר", "סגור", "לא בשימוש", "בתאום")


def _text(cell):
    return str(cell if cell is not None else "").strip()


def _cell(row, j):
    return _text(row[j]) if j < len(row) else ""


def _hhmm(text):
    h, m = text.split(":")
    return f"{int(h):02d}:{int(m):02d}"


def _period(text):
    """"3" -> 3. אחרת None."""
    text = _text(text)
    return int(text) if text.isdigit() and 1 <= int(text) <= 8 else None


def room_id(text):
    """"108", "302ד", "קראוון 150", "אננס 412" -> מספר החדר. אחרת None."""
    match = ROOM_TOKEN.search(_text(text))
    return match.group(1).upper() if match else None


def class_key(text):
    """"ד/12", "ד12", "ו'3" -> "ד12". אחרת None."""
    match = CLASS_CELL.match(_text(text).replace('"', "").replace("׳", "'"))
    return f"{match.group(1)}{int(match.group(2))}" if match else None


# ---------- תפוסה כללית ----------

def _is_room_row(row):
    return not _text(row[0] if row else "") and sum(1 for c in row[1:] if room_id(c)) >= 2


def parse_rooms_grid(values, winter=False):
    """לשונית של יום אחד בגיליון התפוסה -> (שיעורים, {כיתה: חדר}).

    תא מלא = החדר תפוס. תאים רצופים עם אותו טקסט מתאחדים לשיעור אחד.
    """
    lessons, classes = [], {}
    rooms = {}  # עמודה -> חדר, של הקומה הנוכחית
    i = 0
    while i < len(values):
        row = values[i]
        if row and _is_room_row(row):
            rooms = {j: room_id(c) for j, c in enumerate(row) if j > 0 and room_id(c)}
            if i + 1 < len(values):  # השורה שאחרי: הכיתה הקבועה של כל חדר
                for j, room in rooms.items():
                    key = class_key(_cell(values[i + 1], j))
                    if key:
                        classes[key] = room
            i += 2
            continue
        first = _text(row[0]) if row else ""
        if not first and any(_text(c) for c in row[1:]):
            rooms = {}  # בלוק בלי מספרי חדרים ("אולם חצר", "ספריה"...) – לא משייכים אותו לקומה שלמעלה
            i += 1
            continue
        slot = None
        if _period(first):
            slot = period_times(_period(first), winter)
        elif HOUR_CELL.match(first):
            start = _hhmm(first)
            slot = (start, (datetime.strptime(start, "%H:%M") + timedelta(hours=1)).strftime("%H:%M"))
        if slot and rooms:
            for j, room in rooms.items():
                text = _cell(row, j)
                if text and not any(w in text for w in NOT_IN_USE):
                    lessons.append({"room": room, "start": slot[0], "end": slot[1], "subject": text, "_col": j})
        i += 1
    return _merge(lessons), classes


def _merge(lessons):
    """שיעור שממשיך מיד באותו חדר ועם אותו טקסט (או שהפער ביניהם קטן מ-20 דקות) – שיעור אחד."""
    out = []
    for lesson in sorted(lessons, key=lambda x: (x["room"], x["start"])):
        last = out[-1] if out else None
        if (last and last["room"] == lesson["room"] and last["subject"] == lesson["subject"]
                and _minutes(lesson["start"]) - _minutes(last["end"]) < 20
                and lesson["start"] >= last["start"]):
            last["end"] = max(last["end"], lesson["end"])
            continue
        out.append({k: v for k, v in lesson.items() if not k.startswith("_")})
    return out


def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


# ---------- קודש ----------

def parse_kodesh(values, classes, winter=False):
    """מערכת קודש של שכבה -> שיעורים. classes: {"ד12": "108", ...} מגיליון התפוסה.
    כיתה שאין לה חדר בשיוך מוחזרת עם room ריק, וכך היא נרשמת ב-skipped ולא נבלעת."""
    header = cols = None
    for i, row in enumerate(values[:10]):
        found = {}
        for j, cell in enumerate(row):
            match = KODESH_HEADER.match(_text(cell).replace('"', ""))
            if match:
                found[j] = (match.group(1), int(match.group(2)))
        if len(found) >= 2:
            header, cols = i, found
            break
    if header is None:
        raise ValueError("לא מצאתי שורת כותרת עם הכיתות (למשל \"יב 1\")")

    lessons = []
    for row in values[header + 1:]:
        period = _period(row[0] if row else "")
        if not period:
            continue
        slot = period_times(period, winter)
        for j, (grade, number) in cols.items():
            if not _cell(row, j):
                continue  # שעה חלונית
            name = f"{grade} {number}"
            room = classes.get(f"{GRADE_LETTER[grade]}{number}", "")
            lessons.append({"room": room or f"כיתה {name} – אין לה חדר בגיליון התפוסה",
                            "start": slot[0], "end": slot[1], "subject": f"קודש {name}"})
    return lessons


# ---------- שופרא ----------

def parse_shufra(values, day, room_names):
    """מערכת שופרא -> השיעורים של היום בשבוע של day.
    room_names: {"אגוז": "4C02", ...} – חדרים שכתובים בגיליון בשם ולא במספר."""
    weekday = WEEKDAYS[day.weekday()]
    start_col = None
    header = None
    for i, row in enumerate(values[:10]):
        for j, cell in enumerate(row):
            if _text(cell) == weekday:
                start_col, header = j, i
                break
        if start_col is not None:
            break
    if start_col is None:
        return []  # אין קורסים ביום הזה

    lessons = []
    for row in values[header + 1:]:
        course, hours, rooms = _cell(row, start_col), _cell(row, start_col + 1), _cell(row, start_col + 2)
        if not course or course in ("קורס",):
            continue
        match = TIME_RANGE.search(hours)
        if not match:
            continue  # קורס בלי שעה (למשל "שימור מקצועי") – אין מה להפעיל
        start, end = _hhmm(match.group(1)), _hhmm(match.group(2))
        for room in _split_rooms(rooms, room_names) or [""]:
            lessons.append({"room": room or f"{course} – אין חדר בגיליון",
                            "start": start, "end": end, "subject": f"שופרא: {course}"})
    return lessons


def _split_rooms(text, room_names):
    """"401,414", "מחשבים אגוז+ 303", "415+304" -> רשימת חדרים. חדר לא מוכר נשאר כמו שהוא."""
    out = []
    for part in re.split(r"[,+]", text):
        part = part.strip()
        if not part:
            continue
        number = room_id(part)
        if number:
            out.append(number)
            continue
        name = part.replace("מחשבים", "").replace("-", " ").strip()
        out.append(room_names.get(name, name or part))
    return out


# ---------- הלשונית של היום בגיליון התפוסה ----------

HEB_LETTERS = {"א": 1, "ב": 2, "ג": 3, "ד": 4, "ה": 5, "ו": 6, "ז": 7, "ח": 8, "ט": 9,
               "י": 10, "כ": 20, "ל": 30}


def _gematria(text):
    total = 0
    for ch in text:
        if ch in HEB_LETTERS:
            total += HEB_LETTERS[ch]
        elif ch not in "'\"׳״":
            return None
    return total or None


def _month_key(name):
    return re.sub(r"[\s'\"׳״]", "", name)


def hebrew_date(day):
    """(יום בחודש, שם החודש) בעברית. צריך את pyluach."""
    from pyluach import dates
    hd = dates.HebrewDate.from_pydate(day)
    return hd.day, hd.month_name(hebrew=True)


def tab_for_day(tabs, day, fallback=False):
    """הלשונית של day מתוך [(gid, "ראשון י טבת"), ...], או None.
    מתאימים לפי היום בשבוע + התאריך העברי, כדי לא להתבלבל בין שני השבועות בגיליון.
    fallback: כשאין לשונית לתאריך (הטבלה הדו-שבועית לא עודכנה) – הלשונית האחרונה של אותו יום בשבוע."""
    weekday = WEEKDAYS[day.weekday()]
    hday, hmonth = hebrew_date(day)
    same_weekday = []
    for gid, title in tabs:
        parts = title.split()
        if not parts or parts[0] != weekday:
            continue
        same_weekday.append(gid)
        if len(parts) >= 3 and _gematria(parts[1]) == hday and _month_key(" ".join(parts[2:])) == _month_key(hmonth):
            return gid
    return same_weekday[-1] if fallback and same_weekday else None


# ---------- חדרי מחשבים ----------
# לשונית לכל יום ("יום ראשון"). בראש: שורת חדרים ("מנגו 224", "אפרסק 419"...),
# בעמודה הראשונה שעות עגולות, ו-4 שורות לכל שעה (רבע שעה לשורה).
# שיעור = תא בעמודה של חדר. המשך שלו = גובה התא הממוזג. תא שממוזג על כמה חדרים הוא הערה (למשל "עשרה בטבת").
# בלשונית יש לפעמים כמה טבלאות (השבוע, ומתחת תבנית קבועה) – קוראים רק את הראשונה.

COMPUTER_HEADER = re.compile(r"^\S+\s+\d{3}$")
UNMERGED_MINUTES = 45  # תא שלא מוזג: שיעור אחד


def _time_of(cell):
    """"09:00" / "9:00" / 0.375 (שבר של יום, כמו ב-Excel) -> "09:00". אחרת None."""
    text = _text(cell)
    if HOUR_CELL.match(text):
        return _hhmm(text)
    try:
        value = float(text)
    except ValueError:
        return None
    if 0 < value < 1:
        minutes = round(value * 24 * 60)
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    return None


def _plus(hhmm, minutes):
    return (datetime.strptime(hhmm, "%H:%M") + timedelta(minutes=minutes)).strftime("%H:%M")


def computer_tab_title(tabs, day):
    """השם של הלשונית של day: "יום ראשון" (בלי "עותק של..."). None כשאין."""
    wanted = f"יום {WEEKDAYS[day.weekday()]}"
    for _, title in tabs:
        if " ".join(title.split()) == wanted:
            return title
    return None


def parse_computer_grid(values, merges):
    """לשונית של יום בגיליון חדרי המחשבים -> שיעורים. room = הטקסט מהכותרת ("אפרסק 419"); מוצאים אותו במסד אחר כך."""
    header = None
    for i, row in enumerate(values):
        if sum(1 for c in row if COMPUTER_HEADER.match(_text(c))) >= 5:
            header = i
            break
    if header is None:
        raise ValueError("לא מצאתי שורת חדרים (למשל \"מנגו 224\")")
    rooms = {j: " ".join(_text(c).split()) for j, c in enumerate(values[header]) if COMPUTER_HEADER.match(_text(c))}
    end = len(values)
    for i in range(header + 1, len(values)):
        if sum(1 for c in values[i] if COMPUTER_HEADER.match(_text(c))) >= 5:
            end = i  # הטבלה הבאה
            break

    # עמודת השעות: משמאל לחדרים (בחלק מהלשוניות A, בחלק B)
    first_room = min(rooms)
    time_col = next((j for j in range(first_room)
                     if any(_time_of(_cell(values[i], j)) for i in range(header + 1, end))), 0)

    times, current, step = {}, None, 0
    for i in range(header + 1, end):
        t = _time_of(_cell(values[i], time_col))
        if t:
            current, step = t, 0
        elif current:
            step += 1
        if current:
            times[i] = _plus(current, 15 * step)

    spans = {(r1, c1): (r2, c2) for r1, c1, r2, c2 in merges}
    lessons = []
    for i in range(header + 1, end):
        if i not in times:
            continue
        for j, room in rooms.items():
            text = " ".join(_cell(values[i], j).split())
            if not text:
                continue
            r2, c2 = spans.get((i, j), (i, j))
            if c2 > j and any(k in rooms for k in range(j + 1, c2 + 1)):
                continue  # ממוזג על כמה חדרים: הערה, לא שיעור
            last = min(r2, end - 1)
            finish = _plus(times.get(last, times[i]), 15) if r2 > i else _plus(times[i], UNMERGED_MINUTES)
            lessons.append({"room": room, "start": times[i], "end": finish, "subject": text})
    return lessons
