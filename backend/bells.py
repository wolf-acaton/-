"""מערכת הצלצולים: מספר שיעור -> שעת התחלה ושעת סיום.

הגיליונות של לימודי הקודש (יב, יג, יד) ושל התפוסה הכללית כתובים לפי מספר שיעור (1-8) ולא לפי שעה.
המקור: "מערכת צלצולים" ו"מערכת צלצולים - שעון חורף" (PDF מהמזכירות).
ההבדל ביניהן רק אחרי שיעור חמישי: בשעון חורף תפילת מנחה לפני שיעור שישי, והוא ארוך יותר.

איזו מערכת פעילה: ההגדרה winter_bells במסך ההגדרות (1 = שעון חורף). אב הבית מעביר אותה.
"""

REGULAR = {
    1: ("08:30", "09:10"),
    2: ("09:25", "10:10"),
    3: ("10:10", "10:55"),
    4: ("11:05", "11:50"),
    5: ("11:50", "12:35"),
    6: ("12:45", "13:25"),
    7: ("13:40", "14:20"),
    8: ("14:20", "15:00"),
}

WINTER = {**REGULAR, 6: ("12:50", "13:35")}

SETTING_KEY = "winter_bells"


def is_winter(conn):
    """שעון חורף פעיל? בלי ההגדרה (מסד ישן) – המערכת הרגילה."""
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING_KEY,)).fetchone()
    except Exception:
        return False
    return bool(row) and str(row["value"]).strip() in ("1", "true", "True")


def bells(winter=False):
    return WINTER if winter else REGULAR


def period_times(period, winter=False):
    """(התחלה, סיום) של שיעור, או None כשאין שיעור כזה."""
    return bells(winter).get(period)
