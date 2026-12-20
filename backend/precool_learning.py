"""קירור מראש שלומד לבד (אישיו #103).

במקום הזמן הקבוע של היום (BR-01: 15 דקות, BR-02: 10 דקות), לומדים לכל חדר כמה דקות לקח לו
להתקרר בפעמים הקודמות שהקירור מראש הדליק מזגן: מרגע ההדלקה עד שבחדר הגיעו לטמפרטורת היעד (BR-05).
הזמן הנלמד הוא החציון של הפעמים האחרונות, ותמיד בין MIN_MINUTES ל-MAX_MINUTES.

חדר בלי מספיק היסטוריה, או כשההגדרה precool_learning כבויה במסך הכללים: ממשיכים עם הזמן הקבוע, בדיוק כמו קודם.
precooling.py רק שואל את הקובץ הזה כמה דקות לפני השיעור להתחיל.
"""

from datetime import datetime
from statistics import median

from api.settings import read_rule, read_setting

LEARNING_SETTING = "precool_learning"
PRECOOL_RULES = ("BR-01", "BR-02")
MIN_MINUTES = 5
MAX_MINUTES = 40
MIN_SAMPLES = 3    # כמה פעמים צריך כדי להתחיל ללמוד
LAST_SAMPLES = 5   # כמה פעמים אחרונות נכנסות לחציון


def is_enabled(conn):
    return read_setting(conn, LEARNING_SETTING)


def _cooling_minutes(conn, room_id, turned_on, setpoint):
    """כמה דקות עברו מההדלקה עד הקריאה הראשונה בחדר בטמפרטורת היעד. None אם לא ידוע.

    לא סופרים הדלקה שבה החדר כבר היה ביעד (אין ממה ללמוד), או שהיעד לא הושג באותו יום.
    """
    day = turned_on[:10]
    before = conn.execute(
        "SELECT temperature FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND temperature IS NOT NULL "
        "AND timestamp <= ? AND timestamp >= ? ORDER BY timestamp DESC, id DESC LIMIT 1",
        (room_id, turned_on, day),
    ).fetchone()
    if before is None or before["temperature"] <= setpoint:
        return None
    reached = conn.execute(
        "SELECT timestamp FROM sensor_readings WHERE room_id = ? AND ac_id IS NULL AND temperature <= ? "
        "AND timestamp > ? AND timestamp LIKE ? ORDER BY timestamp LIMIT 1",
        (room_id, setpoint, turned_on, f"{day}%"),
    ).fetchone()
    if reached is None:
        return None
    seconds = (datetime.fromisoformat(reached["timestamp"]) - datetime.fromisoformat(turned_on)).total_seconds()
    return seconds / 60


def _samples(conn, room_id):
    """זמני הקירור של ההדלקות האחרונות של הקירור מראש בחדר (מהחדשה לישנה, עד LAST_SAMPLES)."""
    setpoint = read_rule(conn, "BR-05")["params"]["cool_setpoint"]
    marks = ",".join("?" * len(PRECOOL_RULES))
    starts = conn.execute(
        f"SELECT MIN(d.timestamp) AS timestamp FROM decisions d JOIN acs a ON a.id = d.ac_id "
        f"WHERE a.room_id = ? AND d.action = 'on' AND d.would_do = 0 AND d.rule_code IN ({marks}) "
        f"GROUP BY substr(d.timestamp, 1, 16) ORDER BY timestamp DESC",  # מזגנים שהודלקו יחד הם דגימה אחת
        (room_id, *PRECOOL_RULES),
    ).fetchall()
    samples = []
    for row in starts:
        minutes = _cooling_minutes(conn, room_id, row["timestamp"], setpoint)
        if minutes is not None:
            samples.append(minutes)
        if len(samples) == LAST_SAMPLES:
            break
    return samples


def _learned_from(samples):
    """הזמן שהחדר צריך, בדקות שלמות בין MIN_MINUTES ל-MAX_MINUTES. None כשאין מספיק היסטוריה."""
    if len(samples) < MIN_SAMPLES:
        return None
    return round(min(max(median(samples), MIN_MINUTES), MAX_MINUTES))


def learned_minutes(conn, room_id):
    return _learned_from(_samples(conn, room_id))


def minutes_before(conn, room_id, fixed):
    """כמה דקות לפני השיעור להתחיל לקרר בחדר: הנלמד, ואם אי אפשר - הזמן הקבוע fixed."""
    if not is_enabled(conn):
        return fixed
    learned = learned_minutes(conn, room_id)
    return fixed if learned is None else learned


def room_comparison(conn, fixed):
    """לכל חדר: כמה דקות הוא צריך (נלמד) מול הזמן הקבוע fixed. learned_min ריק כשאין מספיק היסטוריה."""
    rooms = conn.execute("SELECT id, name FROM rooms ORDER BY floor, id").fetchall()
    out = []
    for room in rooms:
        samples = _samples(conn, room["id"])
        learned = _learned_from(samples)
        out.append({
            "room_id": room["id"], "name": room["name"], "samples": len(samples),
            "learned_min": learned, "fixed_min": fixed,
            "diff_min": None if learned is None else learned - fixed,
        })
    return out
