"""מייל על התראה דחופה (אישיו #121).

התראה דחופה נשלחת גם במייל לנמענות שלה, כדי שתגיע גם כשהמסך סגור או שהמחשב כבוי.
המייל נשלח מהשרת, ברקע, כדי שהשרת לא יחכה לשרת המייל.

הפרטים באים ממשתני סביבה או מ-backend/.env (כמו המפתח של OpenAI), אף פעם לא מהקוד:
    AKLIMA_SMTP_HOST      שרת המייל, למשל smtp.gmail.com. בלי זה לא נשלח מייל
    AKLIMA_SMTP_PORT      ברירת מחדל 587 (STARTTLS). 465 = חיבור מוצפן מההתחלה
    AKLIMA_SMTP_USER      שם המשתמש בשרת המייל
    AKLIMA_SMTP_PASSWORD  הסיסמה (ב-Gmail: סיסמת אפליקציה)
    AKLIMA_MAIL_FROM      הכתובת שממנה נשלח. ברירת מחדל: AKLIMA_SMTP_USER
    AKLIMA_MAIL=off       לא שולחים בכלל (הבדיקות משתמשות בזה)

בלי הגדרה, או כששליחה נכשלת, השרת לא נופל: רק נכתבת שורה ללוג שהמייל לא נשלח.
"""

import logging
import smtplib
import ssl
import threading
from email.message import EmailMessage

from assistant import setting

log = logging.getLogger("uvicorn.error")

DEFAULT_PORT = 587
SSL_PORT = 465
TIMEOUT_SECONDS = 20


def mail_config():
    """ההגדרות לשליחה, או None כשאין שרת מייל מוגדר."""
    host = setting("AKLIMA_SMTP_HOST")
    if not host:
        return None
    user = setting("AKLIMA_SMTP_USER")
    port = setting("AKLIMA_SMTP_PORT", str(DEFAULT_PORT))
    try:
        port = int(port)
    except ValueError:
        log.warning("mail: AKLIMA_SMTP_PORT=%r is not a number, using %d", port, DEFAULT_PORT)
        port = DEFAULT_PORT
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": setting("AKLIMA_SMTP_PASSWORD"),
        "sender": setting("AKLIMA_MAIL_FROM") or user,
    }


def build_message(sender, address, text, room_id, timestamp):
    msg = EmailMessage()
    where = f" בחדר {room_id}" if room_id else ""
    msg["Subject"] = f"קונטרול אייר: התראה דחופה{where}"
    msg["From"] = sender
    msg["To"] = address
    lines = [text, "", f"זמן: {timestamp.replace('T', ' ')}"]
    if room_id:
        lines.append(f"חדר: {room_id}")
    lines.append("הפרטים במסך ההתראות במערכת.")
    msg.set_content("\n".join(lines) + "\n")
    return msg


def _deliver(config, messages):
    """שולחת את כל ההודעות בחיבור אחד. כל תקלה נכתבת ללוג ולא נזרקת הלאה."""
    try:
        context = ssl.create_default_context()
        if config["port"] == SSL_PORT:
            server = smtplib.SMTP_SSL(config["host"], config["port"], timeout=TIMEOUT_SECONDS, context=context)
        else:
            server = smtplib.SMTP(config["host"], config["port"], timeout=TIMEOUT_SECONDS)
        with server:
            if config["port"] != SSL_PORT:
                server.starttls(context=context)
            if config["user"]:
                server.login(config["user"], config["password"] or "")
            for msg in messages:
                # כתובת אחת שנדחית לא עוצרת את המייל לשאר הנמענות
                try:
                    server.send_message(msg)
                except smtplib.SMTPRecipientsRefused as error:
                    log.warning("mail: urgent alert was not sent to %s: %s", msg["To"], error)
    except (OSError, smtplib.SMTPException) as error:
        log.warning("mail: urgent alert was not sent to %s: %s",
                    ", ".join(m["To"] for m in messages), error)


def _in_background(job):
    threading.Thread(target=job, daemon=True).start()


def send_urgent_alert_mail(addresses, text, room_id, timestamp):
    """מייל על התראה דחופה לכל כתובת ברשימה. חוזרת מיד, השליחה עצמה ברקע."""
    if not addresses or setting("AKLIMA_MAIL", "on").lower() == "off":
        return
    config = mail_config()
    if config is None:
        log.warning("mail: AKLIMA_SMTP_HOST is not set, urgent alert was not sent to %s", ", ".join(addresses))
        return
    if not config["sender"]:
        log.warning("mail: no sender (AKLIMA_MAIL_FROM or AKLIMA_SMTP_USER), urgent alert was not sent")
        return
    messages = [build_message(config["sender"], a, text, room_id, timestamp) for a in addresses]
    _in_background(lambda: _deliver(config, messages))
