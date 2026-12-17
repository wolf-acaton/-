"""שבתות וחגים: מתי המערכת סגורה לגמרי (אישיו #39).

בשבת ובימים טובים המערכת לא שולחת אף פקודה אוטומטית להגנה על חדרי המחשבים.
החגים מחושבים לבד לפי הלוח העברי (בלי אינטרנט), לפי ארץ ישראל - יום טוב אחד:
ראש השנה (ב' ימים), יום כיפור, סוכות, שמיני עצרת, פסח (ראשון ושביעי), שבועות.
חול המועד הוא יום רגיל.

המערכת סגורה מערב שבת / ערב חג בשעה holiday_closed_from ועד מוצאי שבת / חג בשעה holiday_closed_until
(בהגדרות, אב הבית משנה במסך). ברירת המחדל 14:00 עד 21:00 מכסה גם את שעות הקיץ.

החישוב של הלוח העברי לפי Dershowitz & Reingold, Calendrical Calculations.
"""

from datetime import date, datetime, time, timedelta

# R.D. (כמו date.toordinal בפייתון) של א' תשרי שנה 1
HEBREW_EPOCH = -1373427

NISAN, IYAR, SIVAN, TAMMUZ, AV, ELUL, TISHREI, CHESHVAN, KISLEV, TEVET, SHEVAT, ADAR, ADAR_II = range(1, 14)

# ימים טובים בארץ ישראל: (חודש, יום, שם)
YOM_TOV = [
    (TISHREI, 1, "ראש השנה"),
    (TISHREI, 2, "ראש השנה"),
    (TISHREI, 10, "יום כיפור"),
    (TISHREI, 15, "סוכות"),
    (TISHREI, 22, "שמיני עצרת"),
    (NISAN, 15, "פסח"),
    (NISAN, 21, "שביעי של פסח"),
    (SIVAN, 6, "שבועות"),
]

DEFAULT_CLOSED_FROM = "14:00"
DEFAULT_CLOSED_UNTIL = "21:00"


def is_leap_year(year):
    return (7 * year + 1) % 19 < 7


def _last_month(year):
    return ADAR_II if is_leap_year(year) else ADAR


def _elapsed_days(year):
    months = (235 * year - 234) // 19
    parts = 12084 + 13753 * months
    day = 29 * months + parts // 25920
    if (3 * (day + 1)) % 7 < 3:
        day += 1
    return day


def _year_delay(year):
    ny0, ny1, ny2 = _elapsed_days(year - 1), _elapsed_days(year), _elapsed_days(year + 1)
    if ny2 - ny1 == 356:
        return 2
    if ny1 - ny0 == 382:
        return 1
    return 0


def _new_year(year):
    return HEBREW_EPOCH + _elapsed_days(year) + _year_delay(year)


def _days_in_year(year):
    return _new_year(year + 1) - _new_year(year)


def _days_in_month(year, month):
    if month in (IYAR, TAMMUZ, ELUL, TEVET, ADAR_II):
        return 29
    if month == ADAR:
        return 30 if is_leap_year(year) else 29
    if month == CHESHVAN:
        return 30 if _days_in_year(year) % 10 == 5 else 29
    if month == KISLEV:
        return 29 if _days_in_year(year) % 10 == 3 else 30
    return 30


def hebrew_to_date(year, month, day):
    """תאריך עברי -> date. השנה מתחלפת בתשרי (חודש 7)."""
    rd = _new_year(year) + day - 1
    if month < TISHREI:
        for m in range(TISHREI, _last_month(year) + 1):
            rd += _days_in_month(year, m)
        for m in range(NISAN, month):
            rd += _days_in_month(year, m)
    else:
        for m in range(TISHREI, month):
            rd += _days_in_month(year, m)
    return date.fromordinal(rd)


def holidays_in(gregorian_year):
    """{date: שם} לכל הימים הטובים בשנה האזרחית."""
    out = {}
    for hebrew_year in (gregorian_year + 3760, gregorian_year + 3761):
        for month, day, name in YOM_TOV:
            d = hebrew_to_date(hebrew_year, month, day)
            if d.year == gregorian_year:
                out[d] = name
    return out


def closed_day_name(day):
    """שם היום אם המערכת סגורה בו (שבת או יום טוב), אחרת None."""
    holiday = holidays_in(day.year).get(day)
    if holiday:
        return holiday
    if day.weekday() == 5:  # שבת
        return "שבת"
    return None


def closed_window(now, closed_from=DEFAULT_CLOSED_FROM, closed_until=DEFAULT_CLOSED_UNTIL):
    """אם now בתוך שבת או חג (מערב בשעה closed_from עד מוצאי בשעה closed_until): (התחלה, סוף, שם). אחרת None."""
    for day in (now.date(), now.date() + timedelta(days=1)):
        name = closed_day_name(day)
        if name is None:
            continue
        start = datetime.combine(day - timedelta(days=1), time.fromisoformat(closed_from))
        end = datetime.combine(day, time.fromisoformat(closed_until))
        if start <= now < end:
            return start, end, name
    return None


def system_closed(conn, now):
    """האם המערכת סגורה עכשיו (שבת או חג), לפי השעות שבהגדרות."""
    from api.settings import read_setting

    def setting(key, default):
        row = conn.execute("SELECT 1 FROM settings WHERE key = ?", (key,)).fetchone()
        return read_setting(conn, key) if row else default

    return closed_window(now, setting("holiday_closed_from", DEFAULT_CLOSED_FROM),
                         setting("holiday_closed_until", DEFAULT_CLOSED_UNTIL))
