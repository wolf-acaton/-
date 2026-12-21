"""מערכת השעות האמיתית מ-Google Sheets (אישיו #9) – בינתיים רק לחדרי המחשבים.

השרת קורא את הגיליון בעצמו, דרך החשבון energy@wolf.org.il (OAuth, הרשאת קריאה בלבד).
בגיליון לא משנים כלום: לחשבון יש כבר הרשאת צפייה, והשרת נכנס בשמו.

הפעלה (פעם אחת, מתיקיית backend – ההסבר המלא ב-README, "מערכת השעות מ-Google"):
    1. שמים את קובץ ה-OAuth client שהורדנו מ-Google Cloud ב-backend/google_client.json
    2. python -m google_timetable login   -> נפתח דפדפן, מתחברים עם energy@wolf.org.il ומאשרים
       נוצר backend/google_token.json (לא עולה ל-Git!)
    3. python -m google_timetable dump    -> מדפיס את הגיליון, לבדוק שהחיבור עובד
    4. python -m google_timetable preview -> מה המערכת תקלוט היום לחדרי המחשבים
    5. מגדירים AKLIMA_TIMETABLE_SHEET (הקישור לגיליון) ומריצים את השרת כרגיל

משתני סביבה:
(אפשר גם כשורות KEY=value ב-backend/.env, כמו המפתח של Gemini)
    AKLIMA_TIMETABLE_SHEET   הקישור לגיליון (או רק המזהה שלו). בלי זה המקור הזה כבוי.
    AKLIMA_GOOGLE_CLIENT     קובץ ה-OAuth client (ברירת מחדל: google_client.json)
    AKLIMA_GOOGLE_TOKEN      קובץ הטוקן (ברירת מחדל: google_token.json)

רק חדרי מחשבים: המקור מחזיר רק שיעורים של חדרים שמסומנים במסד is_computer_room,
ומודיע לסנכרון (source.rooms) שהוא אחראי רק עליהם – השיעורים של שאר החדרים לא נגעים.
"""

import json
import re
import sys
from datetime import date
from pathlib import Path

from assistant import setting
from timetable import TimetableUnavailable

BACKEND_DIR = Path(__file__).resolve().parent
SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
SHEET_URL = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]+)(?:.*[#&?]gid=(\d+))?")


# ---------- הגדרות ----------

def sheet_config():
    """(spreadsheet_id, gid או None), או None כשלא הוגדר גיליון."""
    value = (setting("AKLIMA_TIMETABLE_SHEET") or "").strip()  # משתנה סביבה או backend/.env
    if not value:
        return None
    match = SHEET_URL.search(value)
    if match:
        return match.group(1), (int(match.group(2)) if match.group(2) else None)
    return value, None  # רק המזהה


def _path(env, default):
    path = Path(setting(env) or default)
    return path if path.is_absolute() else BACKEND_DIR / path


def client_path():
    return _path("AKLIMA_GOOGLE_CLIENT", "google_client.json")


def token_path():
    return _path("AKLIMA_GOOGLE_TOKEN", "google_token.json")


# ---------- התחברות ----------

def login():
    """פעם אחת: חלון התחברות של Google, ושמירת הטוקן."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not client_path().exists():
        sys.exit(f"לא מצאתי את {client_path().name}. מורידים אותו מ-Google Cloud (ראו README) ושמים ב-backend.")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_path()), SCOPES)
    creds = flow.run_local_server(port=0, login_hint="energy@wolf.org.il",
                                  authorization_prompt_message="נפתח דפדפן. אם לא, פתחי את הקישור: {url}",
                                  success_message="אקלימה מחוברת לגיליון. אפשר לסגור את החלון.")
    token_path().write_text(creds.to_json(), encoding="utf-8")
    print(f"מחוברת. הטוקן נשמר ב-{token_path().name} (לא להעלות ל-Git).")


def _credentials():
    from google.auth.exceptions import RefreshError
    from google.auth.transport.urllib3 import Request
    from google.oauth2.credentials import Credentials

    if not token_path().exists():
        raise TimetableUnavailable("אין חיבור ל-Google (חסר google_token.json – להריץ python -m google_timetable login)")
    try:
        creds = Credentials.from_authorized_user_file(str(token_path()), SCOPES)
    except ValueError as e:
        raise TimetableUnavailable(f"קובץ הטוקן לא תקין: {e}") from None
    if not creds.valid:
        try:
            creds.refresh(Request(_http()))
        except RefreshError:
            raise TimetableUnavailable("החיבור ל-Google בוטל או פג – להריץ שוב python -m google_timetable login") from None
        token_path().write_text(creds.to_json(), encoding="utf-8")
    return creds


# ---------- קריאת הגיליון ----------

def _http():
    """חיבור עם התעודות של Windows ובלי הבדיקה המחמירה של Python 3.13 – כמו במזג האוויר (#20).
    בלי זה, סינון כמו נטפרי גורם ל-"CA cert does not include key usage extension"."""
    import urllib3
    from weather import _ssl_context
    return urllib3.PoolManager(ssl_context=_ssl_context(), timeout=urllib3.Timeout(total=20))


def _get_json(http, url, params):
    from urllib.parse import urlencode
    resp = http.request("GET", f"{url}?{urlencode(params)}")
    if resp.status in (403, 404):
        raise TimetableUnavailable("אין לחשבון גישה לגיליון, או שהקישור שגוי")
    if resp.status >= 400:
        raise TimetableUnavailable(f"Google החזירה שגיאה {resp.status}{_google_message(resp)}")
    return json.loads(resp.data.decode("utf-8"))


def _google_message(resp):
    """ההסבר ש-Google מצרפת לשגיאה (למשל "Unable to parse range"), כדי שיהיה אפשר להבין מה קרה."""
    try:
        return ": " + json.loads(resp.data.decode("utf-8"))["error"]["message"][:200]
    except Exception:
        return ""


def list_tabs(spreadsheet_id):
    """[(gid, שם הלשונית)] לפי הסדר בגיליון."""
    from google.auth.transport.urllib3 import AuthorizedHttp

    http = AuthorizedHttp(_credentials(), http=_http())
    try:
        meta = _get_json(http, f"{SHEETS_API}/{spreadsheet_id}", {"fields": "sheets.properties(sheetId,title)"})
    except TimetableUnavailable:
        raise
    except Exception as e:
        raise TimetableUnavailable(f"לא הצלחתי לקרוא מ-Google: {e}") from None
    return [(s["properties"]["sheetId"], s["properties"]["title"]) for s in meta.get("sheets", [])]


def fetch_values(spreadsheet_id, gid=None):
    """כל התאים של הלשונית (לפי gid, או הראשונה) כרשימת שורות של טקסט."""
    from urllib.parse import quote
    from google.auth.transport.urllib3 import AuthorizedHttp

    http = AuthorizedHttp(_credentials(), http=_http())
    try:
        meta = _get_json(http, f"{SHEETS_API}/{spreadsheet_id}", {"fields": "sheets.properties(sheetId,title)"})
        sheets = [s["properties"] for s in meta.get("sheets", [])]
        tab = next((s for s in sheets if gid is None or s["sheetId"] == gid), None)
        if tab is None:
            raise TimetableUnavailable(f"אין בגיליון לשונית עם gid={gid}")
        title = quote("'" + tab["title"].replace("'", "''") + "'", safe="")
        data = _get_json(http, f"{SHEETS_API}/{spreadsheet_id}/values/{title}", {"valueRenderOption": "FORMATTED_VALUE"})
    except TimetableUnavailable:
        raise
    except Exception as e:  # אין אינטרנט, Google לא עונה...
        raise TimetableUnavailable(f"לא הצלחתי לקרוא מ-Google: {e}") from None
    return data.get("values", [])


def fetch_grid(spreadsheet_id, gid):
    """(תאים, תאים ממוזגים) של לשונית לפי ה-gid שלה. בגיליון חדרי המחשבים משך השיעור הוא גובה התא הממוזג.
    תאים ממוזגים: [(שורה ראשונה, עמודה ראשונה, שורה אחרונה, עמודה אחרונה)], מאפס וכולל.
    לפי gid ולא לפי שם: שמות כמו "יום שני " (עם רווחים) לא תמיד עוברים כטווח."""
    from google.auth.transport.urllib3 import AuthorizedHttp

    http = AuthorizedHttp(_credentials(), http=_http())
    body = {"dataFilters": [{"gridRange": {"sheetId": gid}}], "includeGridData": True}
    fields = "sheets(properties.sheetId,merges,data.rowData.values.formattedValue)"
    try:
        resp = http.request("POST", f"{SHEETS_API}/{spreadsheet_id}:getByDataFilter?fields={fields}",
                            body=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
        if resp.status in (403, 404):
            raise TimetableUnavailable("אין לחשבון גישה לגיליון, או שהקישור שגוי")
        if resp.status >= 400:
            raise TimetableUnavailable(f"Google החזירה שגיאה {resp.status}{_google_message(resp)}")
        data = json.loads(resp.data.decode("utf-8"))
    except TimetableUnavailable:
        raise
    except Exception as e:
        raise TimetableUnavailable(f"לא הצלחתי לקרוא מ-Google: {e}") from None
    sheet = next((x for x in data.get("sheets", []) if x.get("properties", {}).get("sheetId") == gid),
                 (data.get("sheets") or [{}])[0])
    rows = (sheet.get("data") or [{}])[0].get("rowData", [])
    values = [[c.get("formattedValue", "") for c in r.get("values", [])] for r in rows]
    merges = [(m.get("startRowIndex", 0), m.get("startColumnIndex", 0), m["endRowIndex"] - 1, m["endColumnIndex"] - 1)
              for m in sheet.get("merges", [])]
    return values, merges


# ---------- מהגיליון לשיעורים ----------
# TODO: להתאים למבנה האמיתי של הגיליון אחרי ש"dump" יראה אותו.
# כרגע: טבלה עם שורת כותרות שיש בה לפחות חדר, שעת התחלה ושעת סיום.

HEADERS = {
    "room": ("חדר", "כיתה", "מיקום"),
    "start": ("התחלה", "משעה", "שעת התחלה", "מ-"),
    "end": ("סיום", "עד שעה", "שעת סיום", "עד"),
    "date": ("תאריך",),
    "subject": ("מקצוע", "שיעור", "נושא"),
    "cancelled": ("בוטל", "ביטול", "סטטוס"),
}
CANCEL_WORDS = ("בוטל", "ביטול", "כן", "v", "✓", "true")
DATE_PATTERN = re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})")


def _find_headers(values):
    """(מספר שורת הכותרות, {שדה: עמודה})."""
    for i, row in enumerate(values[:15]):
        cells = [str(c).strip() for c in row]
        cols = {}
        for field, names in HEADERS.items():
            for j, cell in enumerate(cells):
                if j not in cols.values() and any(cell == n or cell.startswith(n) for n in names):
                    cols[field] = j
                    break
        if {"room", "start", "end"} <= cols.keys():
            return i, cols
    raise TimetableUnavailable("לא מצאתי בגיליון שורת כותרות עם חדר, שעת התחלה ושעת סיום")


def _parse_date(text):
    text = str(text).strip()
    if not text:
        return None
    match = DATE_PATTERN.search(text)
    if not match:
        return text  # כבר YYYY-MM-DD, או משהו שהסנכרון ידלג עליו
    d, m, y = (int(g) for g in match.groups())
    y += 2000 if y < 100 else 0
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return text


def parse_values(values):
    """שורות הגיליון -> שיעורים במבנה של timetable.py ({"room", "start", "end", ...})."""
    header, cols = _find_headers(values)

    def cell(row, field):
        j = cols.get(field)
        return str(row[j]).strip() if j is not None and j < len(row) else ""

    lessons = []
    for row in values[header + 1:]:
        if not any(str(c).strip() for c in row):
            continue
        lesson = {"room": cell(row, "room"), "start": cell(row, "start"), "end": cell(row, "end"),
                  "subject": cell(row, "subject") or None,
                  "cancelled": cell(row, "cancelled").lower() in CANCEL_WORDS}
        day = _parse_date(cell(row, "date"))
        if day:
            lesson["date"] = day
        lessons.append(lesson)
    return lessons


# ---------- המקור ----------

def computer_rooms():
    """חדרי המחשבים, כמילון: איך שהחדר עשוי להיכתב בגיליון -> הקוד שלו במסד.

    חדר נמצא לפי הקוד שלו ("4C05"), לפי השם שלו ("אננס" או "חדר אננס"),
    ולפי המספר הישן שנשמר בהערות של המזגנים ("חדר מחשבים (מספר 412)").
    """
    from db.database import connect
    with connect() as conn:
        rooms = conn.execute("SELECT id, name FROM rooms WHERE is_computer_room = 1").fetchall()
        notes = conn.execute("SELECT room_id, notes FROM acs WHERE notes IS NOT NULL").fetchall()
    ids = {r["id"] for r in rooms}
    aliases = {}
    for r in notes:
        if r["room_id"] in ids:
            for number in OLD_NUMBER.findall(r["notes"]):
                aliases.setdefault(number, r["room_id"])
    for r in rooms:
        if r["name"]:
            aliases[r["name"].strip()] = r["id"]
            aliases[f"חדר {r['name'].strip()}"] = r["id"]
        aliases[r["id"]] = r["id"]
    return aliases


OLD_NUMBER = re.compile(r"מספר (\d+)")


def _room_of(text, scope):
    """הקוד של החדר בשביל הטקסט מהגיליון, או None אם זה לא חדר מחשבים."""
    text = " ".join(str(text).split())
    return scope.get(text) if isinstance(scope, dict) else (text if text in scope else None)


def sheet_source(spreadsheet_id, gid=None, fetch=fetch_values, rooms=computer_rooms):
    """מקור לסנכרון: מחזיר רק את השיעורים של חדרי המחשבים."""

    def source(day):
        scope = rooms()
        lessons = parse_values(fetch(spreadsheet_id, gid))
        source.rooms = set(scope.values()) if isinstance(scope, dict) else set(scope)  # הסנכרון לא נוגע בחדרים אחרים
        found = []
        for lesson in lessons:
            room = _room_of(lesson["room"], scope)
            if room:
                found.append({**lesson, "room": room})
        return found

    source.rooms = None
    return source


def default_sheet_source():
    config = sheet_config()
    return sheet_source(*config) if config else None


# ---------- כלים לשורת הפקודה ----------

def _dump(rows=30):
    spreadsheet_id, gid = _require_config()
    values = fetch_values(spreadsheet_id, gid)
    print(f"{len(values)} שורות. {min(rows, len(values))} הראשונות:")
    for i, row in enumerate(values[:rows], 1):
        print(i, " | ".join(str(c) for c in row))


def _save(path="sheet_raw.json"):
    """כל הגיליון לקובץ JSON (לא עולה ל-Git), כדי לבדוק את המבנה בלי עברית הפוכה בטרמינל."""
    spreadsheet_id, gid = _require_config()
    values = fetch_values(spreadsheet_id, gid)
    (BACKEND_DIR / path).write_text(json.dumps(values, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"נשמרו {len(values)} שורות ב-{path}")


def _preview():
    spreadsheet_id, gid = _require_config()
    today = date.today().isoformat()
    lessons = sheet_source(spreadsheet_id, gid)(today)
    lessons = [lesson for lesson in lessons if lesson.get("date") in (None, today)]
    print(json.dumps(lessons, ensure_ascii=False, indent=1))
    print(f"{len(lessons)} שיעורים בחדרי המחשבים להיום ({today}).")


def _require_config():
    config = sheet_config()
    if not config:
        sys.exit("קודם מגדירים AKLIMA_TIMETABLE_SHEET עם הקישור לגיליון.")
    return config


def main(argv=None):
    command = (argv or sys.argv[1:] or ["help"])[0]
    try:
        if command == "login":
            login()
        elif command == "dump":
            _dump()
        elif command == "save":
            _save()
        elif command == "preview":
            _preview()
        else:
            print("python -m google_timetable login | dump | save | preview")
    except TimetableUnavailable as e:
        sys.exit(f"שגיאה: {e}")


if __name__ == "__main__":
    main()
