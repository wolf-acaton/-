"""תחזית מזג אוויר לבני ברק (אישיו #20, FR-04).

- מושכים תחזית לפי שעות מ-Open-Meteo (חינם, בלי מפתח) פעם בשעה, לפי השעון האמיתי של המחשב.
  המשיכה קורית מתוך הקירור מראש (precooling.py), אחרי קריאת חיישנים, כמו שאר הכללים.
- כשהמשיכה נכשלת (אין אינטרנט, האתר לא עונה) נשארת התחזית הקודמת, וננסה שוב בעוד שעה.
- AKLIMA_WEATHER_URL יכול להפנות לשרת אחר (למשל שרת דמה בלי אינטרנט).
- AKLIMA_WEATHER_FETCH=off: לא מושכים בכלל (הבדיקות מגדירות את זה, כדי לא לפנות לאינטרנט).
- להדגמה אפשר להכניס תחזית ידנית ליום שלם. המשיכה לא דורסת ערך ידני:
      python weather.py --set 31 --date 2026-12-18
      python weather.py --clear --date 2026-12-18      (מחזיר לתחזית האמיתית)
      python weather.py --fetch                        (משיכה עכשיו)
"""

import argparse
import json
import os
import ssl
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

LOCATION_NAME = "בני ברק"
LATITUDE = 32.0807
LONGITUDE = 34.8338
DEFAULT_WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
FETCH_EVERY_MIN = 60
TIMEOUT_SECONDS = 5
KEEP_DAYS = 7


class WeatherError(Exception):
    pass


def _ssl_context():
    """בדיקת תעודה רגילה, בלי הבדיקה המחמירה של Python 3.13 (VERIFY_X509_STRICT).

    סינון כמו נטפרי מחליף את התעודה של האתר בתעודה שלו, שמותקנת ב-Windows אבל חסרה בה
    הרחבת key usage. הבדיקה המחמירה דוחה אותה ("CA cert does not include key usage extension"),
    ואז המשיכה נכשלת תמיד. התעודה עדיין נבדקת מול התעודות המותקנות במחשב.
    """
    ctx = ssl.create_default_context()
    if hasattr(ssl, "VERIFY_X509_STRICT"):
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx


def weather_url():
    return os.environ.get("AKLIMA_WEATHER_URL", DEFAULT_WEATHER_URL)


def fetching_enabled():
    return os.environ.get("AKLIMA_WEATHER_FETCH", "on").lower() != "off"


def wall_clock():
    """השעה האמיתית. המשיכה היא מהעולם האמיתי, ולכן לא לפי השעון של הסימולטור."""
    return datetime.now()


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def hour_key(moment):
    """"2026-12-18T08:00": השעה העגולה ש-moment בתוכה."""
    return moment.strftime("%Y-%m-%dT%H:00")


# ---------- משיכה ----------

def fetch_forecast():
    """מושכת מהאינטרנט. מחזירה {"2026-12-18T08:00": 21.4, ...}. בכישלון: WeatherError."""
    query = urlencode({
        "latitude": LATITUDE, "longitude": LONGITUDE, "hourly": "temperature_2m",
        "timezone": "Asia/Jerusalem", "forecast_days": 3,
    })
    try:
        with urllib.request.urlopen(f"{weather_url()}?{query}", timeout=TIMEOUT_SECONDS,
                                    context=_ssl_context()) as res:
            data = json.loads(res.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise WeatherError(f"לא הצלחנו למשוך תחזית: {e}") from None
    return parse_forecast(data)


def parse_forecast(data):
    try:
        hours, temps = data["hourly"]["time"], data["hourly"]["temperature_2m"]
    except (KeyError, TypeError):
        raise WeatherError("התשובה של שירות מזג האוויר לא במבנה הצפוי") from None
    forecast = {}
    for hour, temp in zip(hours, temps):
        if temp is None:
            continue
        forecast[hour_key(datetime.fromisoformat(hour))] = float(temp)
    if not forecast:
        raise WeatherError("התשובה של שירות מזג האוויר ריקה")
    return forecast


def _save(conn, forecast, now):
    for hour, temp in forecast.items():
        conn.execute(
            "INSERT INTO weather_forecast (hour, temperature, source, fetched_at) VALUES (?, ?, 'api', ?) "
            "ON CONFLICT(hour) DO UPDATE SET temperature = excluded.temperature, fetched_at = excluded.fetched_at "
            "WHERE weather_forecast.source = 'api'",
            (hour, temp, _iso(now)),
        )


def _log_attempt(conn, now, ok, message):
    conn.execute("INSERT INTO weather_fetches (attempted_at, ok, message) VALUES (?, ?, ?)",
                 (_iso(now), int(ok), message))
    cutoff = _iso(now - timedelta(days=KEEP_DAYS))
    conn.execute("DELETE FROM weather_fetches WHERE attempted_at < ?", (cutoff,))
    old_hour = hour_key(now - timedelta(days=KEEP_DAYS))
    conn.execute("DELETE FROM weather_forecast WHERE source = 'api' AND hour < ?", (old_hour,))


def last_attempt(conn):
    return conn.execute("SELECT * FROM weather_fetches ORDER BY id DESC LIMIT 1").fetchone()


def refresh_forecast(conn, force=False):
    """מושכת תחזית אם עברה שעה מהניסיון הקודם (או force). מחזירה True אם נמשכה עכשיו."""
    if not force and not fetching_enabled():
        return False
    now = wall_clock()
    last = last_attempt(conn)
    if not force and last is not None:
        if now - datetime.fromisoformat(last["attempted_at"]) < timedelta(minutes=FETCH_EVERY_MIN):
            return False
    try:
        forecast = fetch_forecast()
    except WeatherError as e:
        _log_attempt(conn, now, False, str(e))  # התחזית הקודמת נשארת
        return False
    _save(conn, forecast, now)
    _log_attempt(conn, now, True, f"{len(forecast)} שעות")
    return True


# ---------- קריאה ----------

def outside_temp_at(conn, moment):
    """הטמפרטורה בחוץ בשעה ש-moment בתוכה, לפי התחזית. None כשאין תחזית לשעה הזאת."""
    row = conn.execute("SELECT temperature FROM weather_forecast WHERE hour = ?", (hour_key(moment),)).fetchone()
    return row["temperature"] if row else None


def forecast_for(conn, day):
    """כל השעות של התאריך day (date) שיש להן תחזית."""
    return conn.execute(
        "SELECT hour, temperature, source FROM weather_forecast WHERE hour LIKE ? ORDER BY hour",
        (f"{day.isoformat()}T%",),
    ).fetchall()


# ---------- ערך ידני להדגמה ----------

def set_manual(conn, day, temperature):
    """טמפרטורה קבועה לכל השעות של day. המשיכה לא דורסת אותה עד clear_manual."""
    now = _iso(wall_clock())
    for h in range(24):
        conn.execute(
            "INSERT INTO weather_forecast (hour, temperature, source, fetched_at) VALUES (?, ?, 'manual', ?) "
            "ON CONFLICT(hour) DO UPDATE SET temperature = excluded.temperature, source = 'manual', "
            "fetched_at = excluded.fetched_at",
            (f"{day.isoformat()}T{h:02d}:00", float(temperature), now),
        )


def clear_manual(conn, day):
    conn.execute("DELETE FROM weather_forecast WHERE source = 'manual' AND hour LIKE ?", (f"{day.isoformat()}T%",))
    conn.execute("DELETE FROM weather_fetches")  # כדי שהמשיכה הבאה תביא את התחזית האמיתית מיד


def main():
    from db.database import connect

    p = argparse.ArgumentParser(description="תחזית מזג אוויר (אישיו #20)")
    p.add_argument("--set", type=float, help="טמפרטורה ידנית לכל היום, להדגמה")
    p.add_argument("--clear", action="store_true", help="מחיקת הערך הידני")
    p.add_argument("--fetch", action="store_true", help="משיכה מהאינטרנט עכשיו")
    p.add_argument("--date", help="YYYY-MM-DD, ברירת המחדל היום")
    args = p.parse_args()
    day = date.fromisoformat(args.date) if args.date else date.today()
    with connect() as conn:
        if args.set is not None:
            set_manual(conn, day, args.set)
        if args.clear:
            clear_manual(conn, day)
        if args.fetch:
            refresh_forecast(conn, force=True)
            print(dict(last_attempt(conn)))
        for row in forecast_for(conn, day):
            print(row["hour"], f"{row['temperature']:.1f}°", row["source"])


if __name__ == "__main__":
    main()
