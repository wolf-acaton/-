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
