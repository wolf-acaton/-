"""חתימה על פקודות לרכיב החדר (אישיו #115).

השרת חותם על כל פקודה עם המפתח של החדר, והרכיב מבצע רק פקודה עם חתימה נכונה וזמן עדכני.
החתימה: HMAC-SHA256 על הזמן (שניות מאז 1970), ירידת שורה, וגוף ההודעה בדיוק כמו שנשלח.
אותו חישוב נמצא גם בסימולטור (hardware/simulator/command_auth.py) וברכיב
(hardware/room-node/src/command_auth.cpp). משנים? חייבים לשנות בשלושתם.
"""

import hashlib
import hmac
import time

TIME_HEADER = "X-Aklima-Time"
SIGNATURE_HEADER = "X-Aklima-Signature"


def signed_headers(key, body, now=None):
    """הכותרות שמצרפים לפקודה. body: הבייטים שנשלחים. חותמים ממש לפני השליחה, כי החתימה תקפה לדקה."""
    if not key:
        raise ValueError("אין מפתח לחדר, אי אפשר לחתום על הפקודה")
    stamp = str(int(time.time() if now is None else now))
    signature = hmac.new(key.encode("utf-8"), stamp.encode("ascii") + b"\n" + body, hashlib.sha256)
    return {TIME_HEADER: stamp, SIGNATURE_HEADER: signature.hexdigest()}
