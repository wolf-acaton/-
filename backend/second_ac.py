"""המזגן השני ברגע החשד (אישיו #33, FR-20).

1. ברגע שנפתח חשד לתקלה במזגן (זיהוי אוטומטי, #32), המזגן השני בחדר מופעל מיד,
   ובהתראה לאב הבית כתוב שהוא הופעל. (create_fault ב-faults.py קוראת ל-on_suspect.)
   מפעילים רק כשהחדר צריך קירור: המזגן החשוד דולק, או שפקודת ההדלקה שלו לא בוצעה.
   מזגן שלא מגיב לפקודת כיבוי (למשל בלילה) לא גורם להדלקה של השני.
2. אחרי "מאשר תקלה" (המזגן "תקול"), "המוח" מפעיל רק את המזגן השני עד התיקון
   (apply_action ב-faults.py קוראת ל-on_confirmed):
   - המזגן התקול נכבה, אם המערכת היא שהדליקה אותו (מזגן שהודלק בשלט: השלט גובר, BR-17).
   - המזגן השני מופעל, אם החדר צריך קירור והוא עוד לא דולק.
   - אף כלל לא מדליק מזגן תקול: קירור מראש (#20), הגנה על חדר מחשבים (#39), מזגן אחד מספיק (#29)
     וחזרה לחדר (BR-07) מדלגים על status = faulty.
3. אחרי שאב הבית רושם תיקון (fixed_testing), אם המזגן השני הופעל בגלל התקלה (BR-14) והוא עדיין דולק,
   המזגן המתוקן מופעל שוב (on_fixed), כדי שהבדיקה אחרי התיקון (BR-19) תרוץ. כשהחדר יתקרר,
   "מזגן אחד מספיק" (BR-09) יכבה את המזגן השני ויישאר הראשי.
4. בזמן החשד, הכללים שבוחרים מזגן מעדיפים את המזגן שאינו בחשד (prefer_ac), כדי ש"מזגן אחד מספיק"
   לא יכבה את המזגן השני ויישאר רק החשוד. (תיקון שמחכה לבדיקה, fixed_testing, לא נחשב חשד כאן,
   כדי שהבדיקה אחרי התיקון, BR-19, תרוץ על המזגן המתוקן.)

הפקודות נרשמות ביומן עם מקור auto וכלל BR-14 (חשד לתקלה). במצב "מעקב בלבד" רק נרשם "הייתי עושה...".
"""

from api.settings import read_rule
from board_command import rules_may_act
from commands import send_command
from decision_log import last_on_off
from room_state import running_by_sensors

RULE = "BR-14"


def suspected_ac_ids(conn, room_id):
    """המזגנים בחדר שיש להם עכשיו חשד פעיל (status = suspect בטבלת התקלות)."""
    rows = conn.execute(
        "SELECT DISTINCT f.ac_id FROM faults f JOIN acs a ON a.id = f.ac_id "
        "WHERE a.room_id = ? AND f.kind = 'ac' AND f.status = 'suspect'",
        (room_id,),
    ).fetchall()
    return {r["ac_id"] for r in rows}


def prefer_ac(acs, avoid):
    """מסדרת מזגנים לבחירה: קודם שאינם בחשד, ובתוך זה קודם הראשי. מזגן תקול לא נבחר.

    acs: רשימה של dict / שורות עם id, is_main, status. avoid: קבוצת מזגנים בחשד.
    """
    working = [ac for ac in acs if ac["status"] != "faulty"]
    return sorted(working, key=lambda ac: (ac["id"] in avoid, not ac["is_main"]))


def _running_now(conn, ac_id):
    """האם המזגן דולק עכשיו: לפי החיישנים כשיש להם תשובה, אחרת לפי היומן."""
    row = conn.execute(
        "SELECT a.current_amps, a.temperature AS near, r.temperature AS room FROM sensor_readings a "
        "LEFT JOIN sensor_readings r ON r.room_id = a.room_id AND r.timestamp = a.timestamp AND r.ac_id IS NULL "
        "WHERE a.ac_id = ? ORDER BY a.timestamp DESC, a.id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()
    by_sensors = running_by_sensors(row["current_amps"], row["near"], row["room"]) if row else None
    if by_sensors is not None:
        return by_sensors
    ac = conn.execute("SELECT is_on FROM acs WHERE id = ?", (ac_id,)).fetchone()
    return bool(ac and ac["is_on"])


def room_needs_cooling(conn, ac_id):
    """האם החדר צריך את המזגן הזה: הוא דולק, או שפקודת ההדלקה האחרונה שלו לא בוצעה."""
    last = conn.execute(
        "SELECT action, status FROM commands WHERE ac_id = ? AND channel = 'ir' AND action IN ('on', 'off') "
        "ORDER BY id DESC LIMIT 1",
        (ac_id,),
    ).fetchone()
    if last is not None and last["status"] == "failed":
        return last["action"] == "on"  # לא הגיב להדלקה: צריך מזגן. לא הגיב לכיבוי: לא צריך
    return _running_now(conn, ac_id)


def _other_ac(conn, ac_id):
    """המזגן השני בחדר: לא תקול, קודם הראשי. None אם אין."""
    ac = conn.execute("SELECT room_id FROM acs WHERE id = ?", (ac_id,)).fetchone()
    others = conn.execute(
        "SELECT id, tag, is_main, status, is_on FROM acs WHERE room_id = ? AND id != ? ORDER BY id",
        (ac["room_id"], ac_id),
    ).fetchall()
    chosen = prefer_ac(others, suspected_ac_ids(conn, ac["room_id"]))
    return chosen[0] if chosen else None


def _setpoint(conn):
    rule = read_rule(conn, "BR-05")
    return rule["params"].get("cool_setpoint", 24) if rule else 24


def _turn_on_other(conn, ac_id, reason):
    """מפעילה את המזגן השני אם הוא לא דולק. מחזירה (id, tag, monitoring_only) או None."""
    other = _other_ac(conn, ac_id)
    if other is None or _running_now(conn, other["id"]) or not rules_may_act(conn, other["id"]):
        return None  # אין מזגן שני תקין, הוא כבר דולק, או שיש עליו פקודה מהלוח בתוקף (#40)
    last = last_on_off(conn, other["id"])
    if last is not None and last["action"] == "on" and last["source"] == "auto" and last["rule_code"] == RULE:
        return None  # כבר הפעלנו אותו (למשל ברגע החשד), והוא עוד לא הספיק להראות שהוא דולק
    result = send_command(conn, other["id"], "on", reason, "auto", rule_code=RULE,
                          setpoint=_setpoint(conn), mode="cool")
    return other["id"], other["tag"], bool(result.get("monitoring_only"))


def on_suspect(conn, ac_id):
    """נקראת מ-create_fault כשנפתח חשד אוטומטי. מחזירה טקסט להוסיף להתראה, או "" אם לא הופעל כלום."""
    if not room_needs_cooling(conn, ac_id):
        return ""
    tag = conn.execute("SELECT tag FROM acs WHERE id = ?", (ac_id,)).fetchone()["tag"]
    turned = _turn_on_other(conn, ac_id, f"חשד לתקלה במזגן {tag}: מפעילים מיד את המזגן השני בחדר")
    if turned is None:
        return ""
    _, other_tag, monitoring = turned
    if monitoring:
        return f' במצב "מעקב בלבד" המזגן השני ({other_tag}) לא הופעל.'
    return f" המזגן השני בחדר ({other_tag}) הופעל."


def on_confirmed(conn, ac_id):
    """נקראת מ-apply_action אחרי "מאשר תקלה". מחזירה רשימה של מה שנשלח: [(ac_id, action)]."""
    tag = conn.execute("SELECT tag FROM acs WHERE id = ?", (ac_id,)).fetchone()["tag"]
    needed = room_needs_cooling(conn, ac_id)
    done = []
    last = last_on_off(conn, ac_id)
    if rules_may_act(conn, ac_id) and _running_now(conn, ac_id) and last is not None and last["action"] == "on" and last["source"] == "auto":
        send_command(conn, ac_id, "off", f"התקלה ב-{tag} אושרה: המזגן התקול לא מופעל עד התיקון",
                     "auto", rule_code=RULE)
        done.append((ac_id, "off"))
    if needed:
        turned = _turn_on_other(conn, ac_id, f"התקלה ב-{tag} אושרה: עד התיקון פועל רק המזגן השני")
        if turned is not None:
            done.append((turned[0], "on"))
    return done


def on_fixed(conn, ac_id):
    """נקראת מ-apply_action כשהתקלה עוברת ל"תוקן – בבדיקה". מחזירה [(ac_id, "on")] או []."""
    ac = conn.execute("SELECT room_id, tag FROM acs WHERE id = ?", (ac_id,)).fetchone()
    mine = last_on_off(conn, ac_id)
    if mine is not None and mine["action"] == "on":
        return []  # כבר דולק (או שכבר ביקשו להדליק אותו)
    if not rules_may_act(conn, ac_id):
        return []  # פקודה מהלוח בתוקף (#40)
    others = conn.execute("SELECT id FROM acs WHERE room_id = ? AND id != ?", (ac["room_id"], ac_id)).fetchall()
    covering = False
    for other in others:
        last = last_on_off(conn, other["id"])
        if (last is not None and last["action"] == "on" and last["rule_code"] == RULE
                and _running_now(conn, other["id"])):
            covering = True
    if not covering:
        return []
    send_command(conn, ac_id, "on", f"נרשם תיקון ל-{ac['tag']}: מפעילים אותו שוב לבדיקה אחרי התיקון",
                 "auto", rule_code=RULE, setpoint=_setpoint(conn), mode="cool")
    return [(ac_id, "on")]
