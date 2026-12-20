"""חתימה על פקודות לרכיב החדר (אישיו #115).

השרת חותם על כל פקודה עם מפתח הפקודות של החדר (device_keys.command_key), והרכיב מבצע רק פקודה
עם חתימה נכונה וזמן עדכני.
החתימה: HMAC-SHA256 על הזמן (שניות מאז 1970), ירידת שורה, וגוף ההודעה בדיוק כמו שנשלח.
הסימולטור והכלים טוענים את הקובץ הזה. ברכיב אותו חישוב כתוב ב-hardware/room-node/src/command_auth.cpp:
משנים כאן? חייבים לשנות גם שם.
"""

import hashlib
import hmac
import time

TIME_HEADER = "X-Aklima-Time"
SIGNATURE_HEADER = "X-Aklima-Signature"


def signature(key, stamp, body):
    return hmac.new(key.encode("utf-8"), stamp.encode("ascii") + b"\n" + body, hashlib.sha256).hexdigest()


def signed_headers(key, body, now=None):
    """הכותרות שמצרפים לפקודה. body: הבייטים שנשלחים. חותמים ממש לפני השליחה, כי החתימה תקפה לדקה."""
    stamp = str(int(time.time() if now is None else now))
    return {TIME_HEADER: stamp, SIGNATURE_HEADER: signature(key, stamp, body)}
