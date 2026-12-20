"""הפסקות, סוף היום ונוכחות בלי שיעור (אישיו #43, FR-07, BR-08).

תנאי הסיום: הפסקה של 40 דקות בחדר ריק: המזגן נכבה. אותה הפסקה עם בנות בחדר: נשאר דולק.
קבוצת לימוד בלי שיעור: יוצאת התראה, והמזגן לא נדלק.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from db.database import connect
from db.seed import seed
from decision_log import record_decision

DAY = "2026-12-17"
ROOM = "201"
ON_AMPS = 9.5
OFF_AMPS = 0.05
# בחדר 201: שני שיעורים עם הפסקה קצרה (5 דקות), הפסקה ארוכה (40 דקות), ושיעור אחרון שנגמר ב-11:00.
LESSONS = [("08:00", "08:45"), ("08:50", "09:35"), ("10:15", "11:00")]


def at(hhmm):
    return f"{DAY}T{hhmm}:00"


def minutes(start, end, step=5):
    h, m = map(int, start.split(":"))
    eh, em = map(int, end.split(":"))
    while (h, m) <= (eh, em):
        yield f"{h:02d}:{m:02d}"
        m += step
        h, m = h + m // 60, m % 60


class BreaksTestBase(unittest.TestCase):
    lessons = LESSONS

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append((payload["ac_id"], payload["action"])) or True
        with connect(self.path) as conn:
            conn.execute("DELETE FROM lessons WHERE room_id = ?", (ROOM,))
            for start, end in self.lessons:
                conn.execute("INSERT INTO lessons (room_id, date, start_time, end_time, subject) "
                             "VALUES (?, ?, ?, ?, 'הלכה')", (ROOM, DAY, start, end))
        from main import app
        self.client = TestClient(app)
        self.a_on = False
        self.applied = 0

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- עזרים ----------

    def decide(self, hhmm, action, source="auto", rule_code=None, ac_id=f"{ROOM}-A"):
        """מה קרה למזגן לפני הבדיקה: הדלקה בשיעור, בשלט, מהלוח וכו'."""
        with connect(self.path) as conn:
            record_decision(conn, ac_id, action, "הכנה לבדיקה", source, rule_code=rule_code, timestamp=at(hhmm))
        self.a_on = action == "on"

    def reading(self, hhmm, presence):
        amps = ON_AMPS if self.a_on else OFF_AMPS
        res = self.client.post("/api/sensors/readings", json={
            "room_id": ROOM, "timestamp": at(hhmm), "presence": presence, "room_temp": 23.0,
            "acs": [
                {"ac_id": f"{ROOM}-A", "temp_near_ac": 16.0 if self.a_on else 23.0, "current_amps": amps},
                {"ac_id": f"{ROOM}-B", "temp_near_ac": 23.0, "current_amps": OFF_AMPS},
            ],
        })
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        # המזגן מגיב לפקודות חדשות כמו מזגן אמיתי: בקריאה הבאה הוא כבר כבוי / דולק
        for ac_id, action in self.sent[self.applied:]:
            if ac_id == f"{ROOM}-A":
                self.a_on = action == "on"
        self.applied = len(self.sent)
        return [tuple(x) for x in body["breaks"]]

    def offs_by_rule(self):
        """כל הכיבויים של המזגן A ביומן: [(שעה, כלל)]."""
        with connect(self.path) as conn:
            rows = conn.execute("SELECT timestamp, rule_code FROM decisions WHERE ac_id = ? AND action = 'off' "
                                "ORDER BY id", (f"{ROOM}-A",)).fetchall()
        return [(r["timestamp"][11:16], r["rule_code"]) for r in rows]

    def walk(self, start, end, presence):
        done = []
        for hhmm in minutes(start, end):
            done += [(hhmm, *x) for x in self.reading(hhmm, presence)]
        return done

    def offs(self):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT timestamp, ac_id, reason, would_do FROM decisions WHERE rule_code = 'BR-08' ORDER BY id")]

    def alerts(self, alert_type):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT timestamp, recipient_role, message, is_evening FROM alerts WHERE type = ? ORDER BY id",
                (alert_type,))]

    def sql(self, sql, *params):
        with connect(self.path) as conn:
            conn.execute(sql, params)


class TestBreaks(BreaksTestBase):
    def setUp(self):
        super().setUp()
        self.decide("08:00", "on", rule_code="BR-03")  # המזגן הודלק בשיעור הראשון

    def test_short_break_keeps_the_ac_on(self):
        self.walk("08:40", "08:45", True)
        self.assertEqual(self.walk("08:45", "08:50", False), [])
        self.assertTrue(self.a_on)
        self.assertEqual(self.offs(), [])

    def test_long_break_empty_room_turns_off(self):
        """תנאי הסיום: הפסקה של 40 דקות בחדר ריק: המזגן נכבה."""
        self.walk("09:30", "09:30", True)
        done = self.walk("09:35", "10:10", False)
        self.assertEqual(done, [("09:35", "off", f"{ROOM}-A")])
        self.assertFalse(self.a_on)
        off = self.offs()
        self.assertEqual(len(off), 1)
        self.assertEqual(off[0]["reason"], "הפסקה ארוכה (40 דקות) והחדר ריק")
        self.assertEqual(self.sent, [(f"{ROOM}-A", "off")])

    def test_long_break_with_girls_stays_on(self):
        """תנאי הסיום: אותה הפסקה עם בנות בחדר: נשאר דולק."""
        self.assertEqual(self.walk("09:35", "10:10", True), [])
        self.assertTrue(self.a_on)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.alerts("presence_no_lesson"), [])  # הפסקה, לא "בלי שיעור"

    def test_long_break_sensor_decides_when_they_leave(self):
        self.walk("09:35", "09:50", True)
        self.assertEqual(self.walk("09:55", "10:10", False), [("09:55", "off", f"{ROOM}-A")])

    def test_cancelled_lesson_makes_a_long_break(self):
        self.sql("UPDATE lessons SET is_cancelled = 1 WHERE room_id = ? AND start_time = '08:50'", ROOM)
        self.assertEqual(self.walk("08:45", "08:50", False), [("08:45", "off", f"{ROOM}-A")])
        self.assertIn("(90 דקות)", self.offs()[0]["reason"])

    def test_turned_off_once(self):
        self.walk("09:35", "10:10", False)
        self.assertEqual(len(self.sent), 1)

    def test_ac_turned_on_by_remote_is_left_alone(self):
        """BR-17: השלט בכיתה גובר. BR-08 לא נוגע בו, ואישיו #28 מכבה אותו 15 דקות אחרי שהחדר התרוקן."""
        self.decide("09:00", "on", source="remote")
        self.assertEqual(self.walk("09:35", "10:10", False), [])  # BR-08 לא כיבה
        self.assertEqual(self.offs_by_rule(), [("09:50", "BR-17")])

    def test_precooling_for_the_next_lesson_is_left_alone(self):
        """קירור מראש אמיתי (#20): 28° בחוץ, מזגן אחד 10 דקות לפני השיעור של 10:15. BR-08 לא מכבה אותו."""
        self.sql("INSERT INTO weather_forecast (hour, temperature, source, fetched_at) "
                 "VALUES (?, 28, 'manual', ?)", f"{DAY}T10:00", at("07:00"))
        self.assertEqual(self.walk("09:35", "10:10", False), [("09:35", "off", f"{ROOM}-A")])
        self.assertIn((f"{ROOM}-A", "on"), self.sent)  # הקירור מראש הדליק
        self.assertTrue(self.a_on)
        with connect(self.path) as conn:
            last = conn.execute("SELECT action, rule_code FROM decisions WHERE ac_id = ? ORDER BY id DESC LIMIT 1",
                                (f"{ROOM}-A",)).fetchone()
        self.assertEqual((last["action"], last["rule_code"]), ("on", "BR-02"))

    def test_panel_command_is_respected_while_valid(self):
        """BR-11: פקודה מהלוח בתוקף 60 דקות."""
        self.decide("09:00", "on", source="dashboard")
        self.assertEqual(self.walk("09:35", "09:55", False), [])
        self.assertEqual(self.walk("10:00", "10:00", False), [("10:00", "off", f"{ROOM}-A")])

    def test_panel_command_without_br11_does_not_protect(self):
        """BR-11 כבוי במסך הכללים: לפקודה מהלוח אין תוקף."""
        self.sql("UPDATE rules SET is_active = 0 WHERE code = 'BR-11'")
        self.decide("09:00", "on", source="dashboard")
        self.assertEqual(self.walk("09:35", "09:35", False), [("09:35", "off", f"{ROOM}-A")])

    def test_panel_validity_follows_the_rules_screen(self):
        self.sql("UPDATE rules SET params = '{\"valid_min\": 45}' WHERE code = 'BR-11'")
        self.decide("09:00", "on", source="dashboard")
        self.assertEqual(self.walk("09:35", "09:40", False), [])
        self.assertEqual(self.walk("09:45", "09:45", False), [("09:45", "off", f"{ROOM}-A")])

    def test_ac_already_off_gets_no_command(self):
        self.decide("09:00", "off", source="remote")
        self.assertEqual(self.walk("09:35", "10:10", False), [])
        self.assertEqual(self.sent, [])

    def test_monitoring_only_logs_once(self):
        self.sql("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.walk("09:35", "10:10", False)
        off = self.offs()
        self.assertEqual(len(off), 1)
        self.assertEqual(off[0]["would_do"], 1)
        self.assertEqual(self.sent, [])

    def test_presence_sensor_silent_does_nothing(self):
        self.assertEqual(self.walk("09:35", "10:10", None), [])
        self.assertTrue(self.a_on)

    def test_rule_turned_off(self):
        self.sql("UPDATE rules SET is_active = 0 WHERE code = 'BR-08'")
        self.assertEqual(self.walk("09:35", "10:10", False), [])
        self.assertTrue(self.a_on)

    def test_short_break_length_comes_from_the_rule(self):
        self.sql("UPDATE rules SET params = '{\"short_break_max_min\": 45, \"stayed_off_after_min\": 15}' "
                 "WHERE code = 'BR-08'")
        self.assertEqual(self.walk("09:35", "10:10", False), [])

    def test_nothing_during_a_lesson(self):
        """בזמן שיעור מטפל #21 (חדר ריק), לא הכלל הזה."""
        self.assertEqual(self.walk("08:00", "08:40", False), [])


class TestEndOfDay(BreaksTestBase):
    def setUp(self):
        super().setUp()
        self.decide("10:15", "on", rule_code="BR-03")
        self.walk("10:50", "10:55", True)

    def test_empty_after_last_lesson_turns_off(self):
        self.assertEqual(self.walk("11:00", "11:30", False), [("11:00", "off", f"{ROOM}-A")])
        self.assertEqual(self.offs()[0]["reason"], "השיעור האחרון נגמר והחדר ריק")
        self.assertEqual(self.alerts("stayed_after_lessons"), [])

    def test_leaving_slowly_is_not_staying(self):
        self.walk("11:00", "11:10", True)
        self.assertEqual(self.walk("11:15", "11:15", False), [("11:15", "off", f"{ROOM}-A")])
        self.assertEqual(self.alerts("stayed_after_lessons"), [])

    def test_girls_stay_ac_stays_on_and_alert(self):
        self.assertEqual(self.walk("11:00", "11:10", True), [])
        self.assertEqual(self.walk("11:15", "11:15", True), [("11:15", "stayed_after_lessons", ROOM)])
        self.assertEqual(self.walk("11:20", "12:00", True), [])  # התראה אחת
        self.assertTrue(self.a_on)
        alerts = self.alerts("stayed_after_lessons")
        self.assertEqual({a["recipient_role"] for a in alerts}, {"secretary", "caretaker"})
        self.assertEqual(len(alerts), 2)  # מזכירת השנתון + אב הבית
        self.assertEqual(alerts[0]["message"], f"בחדר {ROOM} יש בנות אחרי השיעור האחרון. "
                                               "המזגן נשאר דולק כל עוד יש נוכחות, ונכבה 15 דקות אחרי שהחדר מתרוקן.")

    def test_stayed_alert_when_no_ac_is_on(self):
        self.decide("10:50", "off", source="remote")
        self.walk("11:00", "11:15", True)
        self.assertEqual(self.alerts("stayed_after_lessons")[0]["message"],
                         f"בחדר {ROOM} יש בנות אחרי השיעור האחרון. אין מזגן דולק בחדר.")

    def test_girls_who_stayed_leave_off_after_15_minutes(self):
        self.walk("11:00", "11:40", True)
        self.assertEqual(self.walk("11:45", "11:55", False), [])
        done = self.walk("12:00", "12:10", False)
        self.assertEqual(done, [("12:00", "off", f"{ROOM}-A")])
        self.assertIn("ריק 15 דקות", self.offs()[0]["reason"])

    def test_stayed_off_after_comes_from_the_rule(self):
        self.sql("UPDATE rules SET params = '{\"short_break_max_min\": 15, \"stayed_off_after_min\": 5}' "
                 "WHERE code = 'BR-08'")
        self.walk("11:00", "11:40", True)
        self.assertEqual(self.walk("11:45", "11:50", False), [("11:50", "off", f"{ROOM}-A")])

    def test_coming_back_for_a_moment_is_not_a_study_group(self):
        self.walk("11:00", "11:05", False)
        self.walk("11:10", "11:10", True)
        self.assertEqual(self.alerts("presence_no_lesson"), [])

    def test_study_group_later_gets_a_no_lesson_alert(self):
        self.walk("11:00", "11:30", False)
        self.assertEqual(self.walk("15:00", "15:00", True), [("15:00", "presence_no_lesson", ROOM)])
        self.assertEqual(self.alerts("stayed_after_lessons"), [])


class TestNoLesson(BreaksTestBase):
    lessons = []  # אין שיעורים בחדר היום

    def test_study_group_alert_and_no_ac(self):
        """תנאי הסיום: קבוצת לימוד בלי שיעור: יוצאת התראה, והמזגן לא נדלק."""
        done = self.walk("14:00", "15:00", True)
        self.assertEqual(done, [("14:00", "presence_no_lesson", ROOM)])
        self.assertEqual(self.sent, [])  # אף פקודה, גם לא הדלקה
        with connect(self.path) as conn:
            on = conn.execute("SELECT COUNT(*) n FROM decisions WHERE ac_id LIKE ? AND action = 'on'",
                              (f"{ROOM}-%",)).fetchone()["n"]
        self.assertEqual(on, 0)
        alerts = self.alerts("presence_no_lesson")
        self.assertEqual({a["recipient_role"] for a in alerts}, {"secretary", "caretaker"})
        self.assertIn("אפשר לשלוח פקודה מהלוח", alerts[0]["message"])

    def test_one_alert_per_visit(self):
        self.walk("14:00", "14:30", True)
        self.walk("14:35", "15:00", False)
        self.walk("16:00", "16:10", True)
        self.assertEqual(len(self.alerts("presence_no_lesson")), 4)  # שני ביקורים × שתי נמענות

    def test_evening_alert_is_kept_for_the_evening_list(self):
        self.walk("20:00", "20:00", True)
        self.assertTrue(all(a["is_evening"] for a in self.alerts("presence_no_lesson")))

    def test_empty_room_without_lesson_does_nothing(self):
        self.assertEqual(self.walk("14:00", "15:00", False), [])

    def test_remote_on_without_lesson_is_not_turned_off(self):
        """הבנות הדליקו בשלט: BR-08 לא מכבה. כשהן יוצאות, BR-17 (אישיו #28) מכבה אחרי 15 דקות."""
        self.decide("14:00", "on", source="remote")
        self.walk("14:00", "15:00", True)
        self.assertEqual(self.sent, [])  # כל עוד הן בחדר: נשאר דולק
        self.walk("15:05", "16:00", False)
        self.assertEqual(self.offs_by_rule(), [("15:20", "BR-17")])


class TestBeforeFirstLesson(BreaksTestBase):
    lessons = [("08:00", "08:45")]

    def test_girls_arriving_are_not_an_alert(self):
        self.assertEqual(self.walk("07:45", "07:55", True), [])

    def test_early_study_group_is_an_alert(self):
        self.assertEqual(self.walk("07:00", "07:05", True), [("07:00", "presence_no_lesson", ROOM)])


class TestRuleScreen(BreaksTestBase):
    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def test_caretaker_can_change_the_new_value(self):
        res = self.client.patch("/api/rules/BR-08", json={"params": {"stayed_off_after_min": 20}},
                                headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["params"], {"short_break_max_min": 15, "stayed_off_after_min": 20})
        bad = self.client.patch("/api/rules/BR-08", json={"params": {"stayed_off_after_min": "רבע שעה"}},
                                headers=self.login("caretaker"))
        self.assertEqual(bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
