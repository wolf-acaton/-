"""מזגן אחד מספיק (אישיו #29, FR-09, FR-32 א', BR-09).

רץ אחרי כל קריאת חיישנים מחדר, לפי הזמן שלה (כמו הגנה על חדרי מחשבים של #39), ורק בזמן שיעור.
כשבחדר יש יותר ממזגן אחד שדולק, והחדר התקרר מתחת לסף, נשאר דולק מזגן אחד:
- הסף: two_acs_from (27°), ובחדר מחשבים two_acs_from_computer_room (26°). מהסף ומעלה מותרים שני מזגנים.
- המזגן שנשאר: הראשי (acs.is_main, אב הבית משנה אותו בכרטיס המזגן). אם הוא תקול (status = faulty) – השני.
  אם המזגן שאמור להישאר לא דולק, לא מכבים כלום, כדי שהחדר לא יישאר בלי מזגן.
- לא שולחים פקודה למזגן תקול.
- מכבים רק מזגן שהמערכת הדליקה: הפעולה האחרונה עליו ביומן היא הדלקה אוטומטית.
  מזגן שהודלק בשלט או מהלוח לא נוגעים.
הכיבוי נרשם עם rule_code BR-09, ודוח החיסכון (savings.py) סופר אותו בשורה "מזגן אחד מספיק".
במצב "מעקב בלבד" הכלל רק רושם ביומן "הייתי עושה..." (send_command מטפלת בזה), פעם אחת לכל מזגן.
"""

from datetime import datetime

from api.settings import read_rule
from commands import send_command
from empty_room import current_lesson
from room_state import main_working_ac, room_state

RULE = "BR-09"


def two_acs_limit(params, room):
    """הטמפרטורה בחדר שממנה ומעלה מותרים שני מזגנים."""
    return params["two_acs_from_computer_room" if room["is_computer_room"] else "two_acs_from"]


def turned_on_by_system(conn, ac_id):
    """האם הפעולה האחרונה של הדלקה או כיבוי על המזגן היא הדלקה אוטומטית של המערכת.

    גם "הייתי עושה..." נספרת כפעולה, ולכן אחרי כיבוי של הכלל (אפילו רק ברישום) לא שולחים שוב.
    """
    last = conn.execute(
        "SELECT action, source FROM decisions WHERE ac_id = ? AND action IN ('on', 'off') "
        "ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()
    return last is not None and last["action"] == "on" and last["source"] == "auto"


def run_one_ac(conn, room_id, timestamp):
    """נקראת אחרי כל קריאת חיישנים. מחזירה את הפקודות שנשלחו: [(ac_id, "off"), ...]."""
    rule = read_rule(conn, RULE)
    room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if not rule["is_active"] or room is None:
        return []
    now = datetime.fromisoformat(str(timestamp)).replace(tzinfo=None)
    if current_lesson(conn, room_id, now) is None:
        return []

    state = room_state(conn, room, now)
    temp, limit = state["temperature"], two_acs_limit(rule["params"], room)
    if temp is None or temp >= limit:
        return []
    keep = main_working_ac(state["acs"])
    if keep is None or not keep["running"]:
        return []

    reason = f"החדר התקרר ל-{temp:g}° (מתחת ל-{limit:g}°): מספיק מזגן אחד, נשאר {keep['tag']}"
    off = [ac["id"] for ac in state["acs"]
           if ac["id"] != keep["id"] and ac["status"] != "faulty" and ac["running"]
           and turned_on_by_system(conn, ac["id"])]
    for ac_id in off:
        send_command(conn, ac_id, "off", reason, "auto", rule_code=RULE)
    return [(ac_id, "off") for ac_id in off]
