"""הדגמה של יומן ההחלטות (אישיו #7): רושמת כמה פעולות ומדפיסה את היומן ואת שעות העבודה.

מהתיקייה backend (עם נתוני הדמה: בבניין האמיתי אין 101-B ו-203-B, ועוד אין קונטקטורים):
    python -m db.seed --demo
    python demo_decisions.py

הפעולות נכתבות למסד הנתונים. כדי להתחיל נקי מריצים שוב python -m db.seed --demo.
"""

from db.database import connect
from decision_log import get_decisions, get_work_hours, record_decision

DAY = "2026-12-17"

EXAMPLE = [
    ("07:45", "101-A", "on", "קירור מראש: בחוץ 31°, שיעור ב-08:00", "auto", "BR-01"),
    ("07:45", "101-B", "on", "קירור מראש ביום חם מאוד: שני מזגנים", "auto", "BR-01"),
    ("08:20", "101-B", "off", "החדר הגיע ל-24°, מספיק מזגן אחד", "auto", "BR-09"),
    ("10:05", "101-A", "off", "כובה בשלט בכיתה (קר)", "remote", None),
    ("13:45", "102-A", "off", "החדר ריק 15 דקות", "auto", "BR-06"),
    ("16:10", "305-A", "on", "הודלק בשלט, בנות לומדות אחר הצהריים", "remote", None),
    ("17:30", "305-A", "off", "החדר ריק 15 דקות אחרי הדלקה בשלט", "auto", "BR-17"),
    ("22:00", "203-B", "relay_off", "כיבוי לילה: שעת הסגירה", "system", "BR-12"),
]


def main():
    with connect() as conn:
        # so the example starts from a known state
        conn.execute("UPDATE acs SET is_on = 1, on_since = ? WHERE id IN ('102-A', '203-B')",
                     (f"{DAY}T08:00:00",))
        for time, ac_id, action, reason, source, rule in EXAMPLE:
            record_decision(conn, ac_id, action, reason, source, rule, timestamp=f"{DAY}T{time}:00")

        print("Decision log (newest first):")
        for d in get_decisions(conn, since=DAY):
            rule = f" [{d['rule_code']}]" if d["rule_code"] else ""
            print(f"  {d['timestamp'][11:16]}  {d['ac_id']:6} {d['action']:9} "
                  f"{d['source']:9}{rule}  {d['reason']}")

        print("\nWork hours of these ACs:")
        for ac_id in ("101-A", "101-B", "102-A", "203-B", "305-A"):
            h = get_work_hours(conn, ac_id=ac_id, now=f"{DAY}T23:00:00")[0]
            print(f"  {ac_id}: {h['work_hours']:.2f} hours in total, "
                  f"{h['hours_since_cleaning']:.2f} since the last cleaning")


if __name__ == "__main__":
    main()
