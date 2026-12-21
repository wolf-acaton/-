import base64
import hashlib
import hmac
import json
import os
import time

TOKEN_HOURS = 12
SECRET_ENV = "AKLIMA_SECRET"


class MissingSecret(Exception):
    pass


def _secret():
    """הסוד שחותם על טוקני הכניסה (אישיו #130). בלי AKLIMA_SECRET בסביבה - אין כניסה בכלל.

    אין ערך ברירת מחדל בקוד: מי שרואה את הקוד ב-GitHub לא יכול לחשב טוקן תקין לאף משתמש.
    """
    secret = os.environ.get(SECRET_ENV)
    if not secret:
        raise MissingSecret(f"{SECRET_ENV} is not set")
    return secret.encode("utf-8")


def _b64(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def create_token(user_id):
    payload = {"uid": user_id, "exp": int(time.time()) + TOKEN_HOURS * 3600}
    body = _b64(json.dumps(payload).encode("utf-8"))
    signature = _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{signature}"


def read_token(token):
    try:
        body, signature = token.split(".")
    except ValueError:
        return None
    expected = _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_unb64(body))
    except ValueError:
        return None
    if payload.get("exp", 0) < time.time():
        return None
    return payload.get("uid")
