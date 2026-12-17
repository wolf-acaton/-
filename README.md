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
