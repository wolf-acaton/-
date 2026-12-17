# אקלימה ❄️

מערכת חכמה לניהול המזגנים בסמינר: חיסכון בחשמל (חלק א') וניהול תחזוקה (חלק ב').
האפיון המלא נמצא בתיקייה `docs`.

## מבנה הריפו

| תיקייה | מה יש בה |
|---|---|
| `backend` | השרת: Python + FastAPI, ובהמשך גם "המוח" (מנוע הכללים) |
| `frontend` | הממשק: React + Vite |
| `hardware` | הרכיבים בחדרים והסימולטור |
| `docs` | האפיון ויומן ההחלטות |

## מה צריך להתקין פעם אחת

- Python 3.11 ומעלה
- Node.js 20 ומעלה
- Git

## הרצת השרת

פותחים טרמינל בתיקייה `backend`:

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload
```

בודקים שהשרת עובד: נכנסים ל-http://localhost:8000/api/health
וצריך לראות `{"status":"ok","system":"aklima"}`.

## מסד הנתונים

SQLite, בלי התקנות. כדי ליצור אותו עם נתוני הדמה, מריצים בתיקייה `backend`:

```
python -m db.seed
```

נוצר הקובץ `backend/aklima.db` (הוא לא עולה ל-Git, לכל אחת יש עותק משלה).
כל הרצה מוחקת את הקובץ ובונה אותו מחדש, אז אפשר להריץ שוב בכל פעם שרוצים להתחיל נקי.

מה יש בנתוני הדמה:
- 38 חדרים: 3 קומות של 10 כיתות (101–310) ו-8 חדרי מחשבים (401–408).
- שני מזגנים בכל חדר: `101-A` (ראשי, החדש) ו-`101-B` (משני). אותם שמות כמו בסימולטור.
- 3 שנתונים עם שעת סיום ומזכירה, ומשתמשת לכל תפקיד: `caretaker`, `secretary_d`, `secretary_h`, `secretary_v`, `management`. הסיסמה של כולן: `1234`.
- ערכי ההתחלה של כל הכללים (סעיף 6.2 באפיון), ההגדרות, ושיעורים ליום אחד.

הטבלאות מוגדרות ב-`backend/db/schema.sql`. כך משתמשים במסד מהקוד של השרת:

```python
from db.database import connect

with connect() as conn:
    rooms = conn.execute("SELECT * FROM rooms WHERE floor = ?", (1,)).fetchall()
```

בדיקות: בתיקייה `backend` מריצים `python -m unittest discover -v`.

> אם הטבלאות השתנו (למשל אחרי משיכה מ-main), מריצים שוב `python -m db.seed` כדי לבנות את המסד מחדש.

## יומן החלטות ושעות עבודה

כל פעולה על מזגן נרשמת ביומן עם סיבה כתובה ומקור (החלטה אוטומטית, שינוי בשלט, פקודה מהלוח או מערכת).
היומן גם סופר את שעות העבודה של כל מזגן, כולל זמן שהודלק בשלט. הקוד נמצא ב-`backend/decision_log.py`.

כך רושמים פעולה מהקוד של השרת (למשל מ"המוח"):

```python
from db.database import connect
from decision_log import record_decision

with connect() as conn:
    record_decision(conn, "101-A", "off", "החדר ריק 15 דקות", source="auto", rule_code="BR-06")
```

בלי סיבה כתובה אי אפשר לרשום פעולה.

לקריאה מהממשק (צריך להיות מחוברת; מזכירה רואה רק את החדרים של השנתון שלה). הקוד ב-`backend/api/decisions.py`:
- `GET /api/decisions` – היומן, מהחדש לישן. אפשר לסנן: `?ac_id=101-A`, `?room_id=101`, `?source=remote`, `?since=2026-12-17`.
- `GET /api/work-hours` – שעות העבודה של כל המזגנים.
- `GET /api/acs/101-A/work-hours` – שעות העבודה של מזגן אחד.

כדי לראות דוגמה, בתיקייה `backend`: `python -m db.seed` ואז `python demo_decisions.py`.

## הרצת הממשק

פותחים טרמינל נוסף בתיקייה `frontend`:

```
npm install
npm run dev
```

נכנסים ל-http://localhost:5173
וצריך לראות "השרת מחובר ✅" (כשהשרת רץ במקביל).

## איך עובדים בצוות

1. לוקחים את האישיו הפתוחה עם המספר הנמוך ביותר שכל התלויות שלה סגורות, ומשייכים אותה לעצמכן.
2. פותחים ברנץ' מתוך האישיו (Development → Create a branch).
3. עובדים, עושים commits, ופותחים Pull Request ל-`main` עם `Closes #מספר`.
4. לא דוחפים ישירות ל-`main`.

## חדרים ועדכון חי

השרת מחזיר את המצב העדכני של כל חדר: נוכחות וטמפרטורה מהקריאה האחרונה של החיישנים, ולכל מזגן אם הוא דולק, ראשי או משני, ומצב תקינות.
צריך להיות מחוברת. מזכירה רואה רק את החדרים של השנתון שלה. הקוד ב-`backend/room_state.py`, `backend/api/rooms.py` ו-`backend/api/live.py`.

- `GET /api/rooms` – כל החדרים. `?floor=1` לקומה אחת.
- `GET /api/rooms/101` – חדר אחד.
- `GET /api/floors` – הקומות, עם סיכום: כמה חדרים תפוסים וכמה מזגנים דולקים (גם בחדרים ריקים).
- `ws://localhost:8000/api/live?token=...` – WebSocket. מיד אחרי החיבור מגיע `snapshot` עם כל החדרים, ואחר כך `room_update` בכל פעם שמשהו בחדר משתנה (תוך שנייה–שתיים).

לכל מזגן יש `running`: לפי החיישנים (זרם, או טמפרטורה ליד המזגן) כשיש להם תשובה, ואחרת לפי היומן. כך רואים גם מזגן שהודלק או כובה בשלט.

בממשק, `frontend/src/live.js` נותן `useLiveRooms(token)` שמחזיר את כל החדרים ומתעדכן לבד (בשביל מפת הקומות, אישיו #18).

### לראות את זה עובד

1. מסד נקי: בתיקייה `backend` מריצים `python -m db.seed`.
2. השרת: `uvicorn main:app --reload` (בתיקייה `backend`).
3. בטרמינל נוסף, מתיקיית הריפו: `python hardware/simulator/simulator.py --speed 30`.
4. בדפדפן: http://localhost:8000/api/live/viewer, מתחברים עם `caretaker` / `1234`.

רואים את החדרים מתעדכנים לבד. שורה שהשתנתה מהבהבת בצהוב. בסימולטור אפשר לכתוב `pause`, `cmd 101-A off`, `resume`, ותוך כמה שניות המזגן מופיע כבוי.
