"""שעון המערכת בבדיקות.

התאריכים בבדיקות קבועים (למשל 17.12.2026), אבל שני דברים במערכת הולכים לפי השעון האמיתי במחשב:
- מסך ההתראות מראה רק את 30 הימים האחרונים (alerts._since).
- התזכורות על תקלות (#42) ושעת פתיחת תקלה בלי זמן (faults._now). תזכורת שנוצרת "עכשיו"
  גם מוחקת התראות בנות יותר מ-30 יום, כולל ההתראות של הבדיקה.
בלי זה, מ-30 יום אחרי התאריך של הבדיקה היא נכשלת בלי שהקוד השתנה.

כאן שני אלה הולכים לפי שעון המערכת של הבדיקה: הקריאה האחרונה של החיישנים, כמו current_time
שהפקודות כבר משתמשות בו. כשעוד אין קריאות: default.

    self.addCleanup(use_system_clock(self.path, default="2026-12-17T23:59:00"))
"""

import alerts
import faults
from db.database import connect
from sensor_readings import latest_time


def use_system_clock(db_path, default):
    def now():
        with connect(db_path) as conn:
            latest = latest_time(conn)
        return latest.isoformat(timespec="seconds") if latest else default

    original_since, original_now = alerts._since, faults._now
    alerts._since = lambda now_=None, days=alerts.KEEP_DAYS: original_since(now_ or now(), days)
    faults._now = now

    def restore():
        alerts._since, faults._now = original_since, original_now

    return restore
