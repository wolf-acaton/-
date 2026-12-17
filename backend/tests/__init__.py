import os

# הבדיקות לא פונות לאינטרנט בשביל תחזית מזג אוויר (אישיו #20). בדיקות התחזית מחליפות את המשיכה בדמה.
os.environ.setdefault("AKLIMA_WEATHER_FETCH", "off")
