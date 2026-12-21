import os

# סוד קבוע לבדיקות (#130), כמו AKLIMA_DEVICE_SECRET ב-tests/device_auth.py. בלעדיו השרת לא עולה בכלל.
os.environ.setdefault("AKLIMA_SECRET", "test-secret")

# הבדיקות לא פונות לאינטרנט בשביל תחזית מזג אוויר (אישיו #20). בדיקות התחזית מחליפות את המשיכה בדמה.
os.environ.setdefault("AKLIMA_WEATHER_FETCH", "off")

# הבדיקות לא שולחות מייל אמיתי, גם אם ב-backend/.env מוגדר שרת מייל (#121). בדיקות המייל מחליפות את השליחה בדמה.
os.environ.setdefault("AKLIMA_MAIL", "off")
