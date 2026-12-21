"""מפתח לכל מכשיר חדר (#114).

המפתח של חדר נגזר מהסוד AKLIMA_DEVICE_SECRET ומספר החדר, ולכן אין צורך לשמור אותו במסד.
המכשיר שולח אותו בכותרת X-Aklima-Key בכל קריאה, והשרת בודק שהוא שייך לחדר שכתוב בהודעה.

להדפסת המפתחות של כל החדרים (בתיקייה backend):  python -m device_keys
"""

import hashlib
import hmac
import os

# החבילות של השרת נטענות רק היכן שצריך, כדי שהסימולטור יוכל להשתמש ב-device_key בלי להתקין אותן

SECRET_ENV = "AKLIMA_DEVICE_SECRET"
KEY_HEADER = "X-Aklima-Key"


class MissingSecret(Exception):
    pass


def _secret(secret=None):
    secret = secret or os.environ.get(SECRET_ENV)
    if not secret:
        raise MissingSecret(f"{SECRET_ENV} is not set")
    return secret.encode("utf-8")


def device_key(room_id, secret=None):
    """המפתח של חדר: HMAC-SHA256 של מספר החדר, בהקסה."""
    return hmac.new(_secret(secret), str(room_id).encode("utf-8"), hashlib.sha256).hexdigest()


def command_key(room_id, secret=None):
    """מפתח הפקודות של חדר (#115): השרת חותם איתו על פקודות, ו-COMMAND_KEY ב-config.h של הלוח.

    נפרד מ-device_key, כי אותו הלוח שולח בכל קריאה ב-http לא מוצפן, ומי שמאזין ל-WiFi יכול להעתיק
    אותו. מפתח הפקודות אף פעם לא נשלח ברשת.
    """
    return device_key(f"command:{room_id}", secret)


def key_matches(room_id, key):
    try:
        # בבייטים: compare_digest על מחרוזת עם תווים שאינם ASCII זורק TypeError (500 במקום 401)
        return hmac.compare_digest(device_key(room_id).encode("utf-8"), (key or "").encode("utf-8"))
    except MissingSecret:
        return False  # בלי סוד אי אפשר לאמת אף מכשיר


def require_device_key(room_id, key):
    """בדיקה לפני כל עיבוד: מפתח חסר, שגוי או של חדר אחר נדחים ב-401."""
    from fastapi import HTTPException

    if not key_matches(room_id, key):
        raise HTTPException(status_code=401, detail="missing or wrong device key")


def main():
    from db.database import connect

    try:
        with connect() as conn:
            rooms = [r["id"] for r in conn.execute("SELECT id FROM rooms ORDER BY id")]
        for room_id in rooms:
            print(f"{room_id}  DEVICE_KEY={device_key(room_id)}  COMMAND_KEY={command_key(room_id)}")
    except MissingSecret as e:
        raise SystemExit(f"{e}. Set it first, e.g.  set {SECRET_ENV}=...") from None


if __name__ == "__main__":
    main()
