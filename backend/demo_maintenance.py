"""הדגמה של דוח התחזוקה (אישיו #48): שלושה חודשים של תקלות, תיקונים וניקויים.

מהתיקייה backend:
    python -m db.seed
    python demo_maintenance.py

הנתונים מומצאים, ונבנו כך שרואים מגמה: הזמן עד תיקון יורד מחודש לחודש,
והתיקונים שהצליחו בפעם הראשונה עולים. כדי לחזור למסד נקי מריצים שוב python -m db.seed.
"""

import random
from datetime import datetime, timedelta

from db.database import connect
from faults import apply_action, create_fault
from maintenance_report import maintenance_report

SEED = 48
FAULTS_PER_MONTH = 8
# שלושת החודשים הקודמים. לכל חודש (מהישן לחדש): כמה ימים בערך עד תיקון, והסיכוי שהתיקון הראשון לא יצליח
MONTHS = [(6, 0.45), (4, 0.25), (2, 0.08)]

AUTO_PROBLEMS = [
    "פועל 20 דקות בלי ירידה בטמפרטורה",
    "לא מגיב לפקודות: 2 פקודות הדלקה בלי תגובה",
    "צריכת חשמל חריגה: 17 אמפר במשך 15 דקות",
]
CARETAKER_PROBLEMS = ["מטפטף מים", "רעש חזק מהיחידה החיצונית", "ריח לא נעים כשהמזגן עובד"]
REPAIRS = [("הוחלף קבל", 450), ("מילוי גז", 380), ("ניקוי צנרת ניקוז", 150), ("הוחלף מאוורר", 620)]
TECHNICIANS = ["יוסי", "משה", "אברהם"]


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _add_repair(conn, fault_id, ac_id, moment, rnd):
    work, cost = rnd.choice(REPAIRS)
    apply_action(conn, fault_id, "mark_fixed", note=work, notify=False, timestamp=_iso(moment))
    conn.execute(
        "INSERT INTO repairs (fault_id, ac_id, work_done, cost, technician, date, check_from) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (fault_id, ac_id, work, cost, rnd.choice(TECHNICIANS), moment.date().isoformat(), _iso(moment)),
    )


def _month_start(today, months_back):
    year, month = divmod(today.year * 12 + today.month - 1 - months_back, 12)
    return today.replace(year=year, month=month + 1, day=1)


def _active(conn, ac_id):
    return conn.execute("SELECT 1 FROM faults WHERE ac_id = ? AND status != 'closed'", (ac_id,)).fetchone()


def _one_fault(conn, caretaker, ac_id, opened, days, fail_chance, rnd, finish=True):
    if _active(conn, ac_id):
        return  # למזגן כבר יש תקלה פתוחה מהחודש הקודם
    auto = rnd.random() < 0.75
    if auto:
        result = create_fault(conn, "ac", "auto", rnd.choice(AUTO_PROBLEMS), ac_id=ac_id, notify=False,
                              timestamp=_iso(opened))
        apply_action(conn, result["id"], "confirm", user=caretaker, notify=False,
                     timestamp=_iso(opened + timedelta(hours=2)))
    else:  # תקלה שאב הבית רשם (טפטוף, רעש): נפתחת ישר כ"פתוחה"
        result = create_fault(conn, "ac", "caretaker", rnd.choice(CARETAKER_PROBLEMS), ac_id=ac_id,
                              user=caretaker, notify=False, timestamp=_iso(opened))
    fault_id = result["id"]
    if not finish:
        return
    repaired = opened + timedelta(days=days * rnd.uniform(0.6, 1.4))
    _add_repair(conn, fault_id, ac_id, repaired, rnd)
    if rnd.random() < fail_chance:
        failed = repaired + timedelta(days=1)
        apply_action(conn, fault_id, "fix_failed", note="התיקון לא הצליח: הטמפרטורה לא ירדה",
                     notify=False, timestamp=_iso(failed))
        repaired = failed + timedelta(days=rnd.uniform(1, 3))
        _add_repair(conn, fault_id, ac_id, repaired, rnd)
    apply_action(conn, fault_id, "fix_verified", note="הבדיקה אחרי התיקון עברה", notify=False,
                 timestamp=_iso(repaired + timedelta(hours=3)))


def _false_alarm(conn, caretaker, ac_id, opened):
    if _active(conn, ac_id):
        return
    result = create_fault(conn, "ac", "auto", AUTO_PROBLEMS[0], ac_id=ac_id, notify=False, timestamp=_iso(opened))
    apply_action(conn, result["id"], "false_alarm", user=caretaker, notify=False,
                 timestamp=_iso(opened + timedelta(hours=1)))


def _cleanings(conn, ac_ids, today, rnd):
    for ac_id in ac_ids:
        hours = 0
        day = today - timedelta(days=90)
        while True:
            day += timedelta(days=rnd.randint(25, 40))
            if day >= today:
                break
            hours += rnd.choice([240, 270, 290, 295, 330])  # רוב הניקויים לפני 300 שעות
            conn.execute("INSERT INTO cleanings (ac_id, date, work_hours_at_cleaning) VALUES (?, ?, ?)",
                         (ac_id, day.date().isoformat(), hours))


def main():
    rnd = random.Random(SEED)
    today = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    with connect() as conn:
        if conn.execute("SELECT 1 FROM faults LIMIT 1").fetchone():
            raise SystemExit("כבר יש תקלות במסד. מריצים קודם python -m db.seed (מוחק את הנתונים המקומיים)")
        ac_ids = [r["id"] for r in conn.execute("SELECT id FROM acs ORDER BY id")]
        caretaker = dict(conn.execute("SELECT * FROM users WHERE role = 'caretaker' ORDER BY id LIMIT 1").fetchone())
        for index, (days, fail_chance) in enumerate(MONTHS):
            month_start = _month_start(today, len(MONTHS) - index)
            used = rnd.sample(ac_ids, FAULTS_PER_MONTH)
            for ac_id in used:
                opened = month_start + timedelta(days=rnd.uniform(0, 12), hours=rnd.randint(0, 6))
                _one_fault(conn, caretaker, ac_id, opened, days, fail_chance, rnd)
            _false_alarm(conn, caretaker, rnd.choice(ac_ids), month_start + timedelta(days=14))
        # תקלות שעדיין פתוחות היום
        for ac_id in rnd.sample(ac_ids, 2):
            _one_fault(conn, caretaker, ac_id, today - timedelta(days=1), 0, 0, rnd, finish=False)
        _cleanings(conn, rnd.sample(ac_ids, 12), today, rnd)
        report = maintenance_report(conn)

    f, r = report["faults"], report["repairs"]
    print(f"נוצרו {f['total']} תקלות ({f['auto']} התגלו לבד), {r['fixed']} תוקנו, "
          f"{report['cleanings']['total']} ניקויים.")
    for month in report["by_month"]:
        print(f"  {month['month']}: זמן ממוצע עד תיקון {month['avg_hours'] / 24:.1f} ימים, "
              f"הצליחו בפעם הראשונה {month['first_time_percent']}%")
    print("הדוח במסך: דוח תחזוקה.")


if __name__ == "__main__":
    main()
