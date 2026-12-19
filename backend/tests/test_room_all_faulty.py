"""Tests for "both ACs in the room are faulty" (issue #46, FR-32). From the backend folder:
    python -m unittest tests.test_room_all_faulty -v

When the last working AC in a room becomes "faulty", the caretaker and the grade secretary
get one urgent alert, so the class can move to another room. The red room on the floor map is #18.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from alerts import create_alert
from db.database import connect
from db.seed import seed
from faults import ROOM_ALL_FAULTY_ALERT, apply_action, create_fault, room_all_faulty

DAYTIME = "2026-12-17T10:00:00"   # not evening, so the alert is sent right away
EVENING = "2026-12-17T20:00:00"


class RoomAllFaultyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.conn_cm = connect(self.path)
        self.conn = self.conn_cm.__enter__()
        self.caretaker = dict(self.conn.execute("SELECT * FROM users WHERE role = 'caretaker'").fetchone())

    def tearDown(self):
        self.conn_cm.__exit__(None, None, None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- helpers ----------

    def suspect(self, ac_id, timestamp=DAYTIME, notify=True):
        return create_fault(self.conn, kind="ac", source="auto", ac_id=ac_id,
                            description="פועל 20 דקות בלי ירידה בטמפרטורה",
                            timestamp=timestamp, notify=notify)["id"]

    def confirm(self, fault_id, timestamp=DAYTIME, notify=True):
        return apply_action(self.conn, fault_id, "confirm", user=self.caretaker,
                            timestamp=timestamp, notify=notify)

    def caretaker_open(self, ac_id, timestamp=DAYTIME):
        return create_fault(self.conn, kind="ac", source="caretaker", ac_id=ac_id, user=self.caretaker,
                            description="מטפטף מים", timestamp=timestamp)["id"]

    def urgent_alerts(self, room_id=None):
        sql = "SELECT * FROM alerts WHERE type = ?"
        params = [ROOM_ALL_FAULTY_ALERT]
        if room_id is not None:
            sql += " AND room_id = ?"
            params.append(room_id)
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY id", params)]

    def room_grade(self, room_id):
        return self.conn.execute("SELECT grade_id FROM rooms WHERE id = ?", (room_id,)).fetchone()["grade_id"]

    def both_faulty(self, room_id="205", timestamp=DAYTIME):
        a = self.confirm(self.suspect(f"{room_id}-A", timestamp), timestamp)
        b = self.confirm(self.suspect(f"{room_id}-B", timestamp), timestamp)
        return a["id"], b["id"]

    # ---------- the main case ----------

    def test_second_confirmed_fault_sends_urgent_alert_to_caretaker_and_grade_secretary(self):
        self.both_faulty("205")
        alerts = self.urgent_alerts("205")
        roles = sorted(a["recipient_role"] for a in alerts)
        self.assertEqual(roles, ["caretaker", "secretary"])
        secretary = self.conn.execute("SELECT grade_id FROM users WHERE id = ?",
                                      (next(a["recipient_user_id"] for a in alerts
                                            if a["recipient_role"] == "secretary"),)).fetchone()
        self.assertEqual(secretary["grade_id"], self.room_grade("205"))
        for a in alerts:
            self.assertEqual(a["is_urgent"], 1)
            self.assertEqual(a["is_evening"], 0)
            self.assertIn("AC-205-1", a["message"])   # התגים שעל המדבקות
            self.assertIn("AC-205-2", a["message"])
            self.assertIn("להעביר את הכיתה", a["message"])
        self.assertTrue(room_all_faulty(self.conn, "205"))

    def test_other_grade_secretaries_do_not_get_it(self):
        self.both_faulty("205")
        grade = self.room_grade("205")
        others = self.conn.execute(
            "SELECT COUNT(*) n FROM alerts a JOIN users u ON u.id = a.recipient_user_id "
            "WHERE a.type = ? AND u.role = 'secretary' AND u.grade_id != ?",
            (ROOM_ALL_FAULTY_ALERT, grade)).fetchone()["n"]
        self.assertEqual(others, 0)
        management = self.conn.execute(
            "SELECT COUNT(*) n FROM alerts WHERE type = ? AND recipient_role = 'management'",
            (ROOM_ALL_FAULTY_ALERT,)).fetchone()["n"]
        self.assertEqual(management, 0)

    def test_one_faulty_ac_is_not_enough(self):
        self.confirm(self.suspect("205-A"))
        self.assertFalse(room_all_faulty(self.conn, "205"))
        self.assertEqual(self.urgent_alerts(), [])

    def test_suspect_does_not_count_as_faulty(self):
        # בחשד המזגן השני פועל, ולכן אין סיבה להעביר כיתה
        self.confirm(self.suspect("205-A"))
        self.suspect("205-B")
        self.assertFalse(room_all_faulty(self.conn, "205"))
        self.assertEqual(self.urgent_alerts(), [])

    def test_both_suspect_is_not_enough(self):
        self.suspect("205-A")
        self.suspect("205-B")
        self.assertEqual(self.urgent_alerts(), [])

    def test_caretaker_added_faults_also_count(self):
        # תקלה שאב הבית הוסיף נפתחת ישר כ"פתוחה" = המזגן תקול
        self.caretaker_open("205-A")
        self.caretaker_open("205-B")
        self.assertEqual(len(self.urgent_alerts("205")), 2)

    def test_mixed_caretaker_and_auto(self):
        self.caretaker_open("205-A")
        self.confirm(self.suspect("205-B"))
        self.assertEqual(len(self.urgent_alerts("205")), 2)

    def test_in_progress_still_counts_as_faulty(self):
        a, _ = self.both_faulty("205")
        apply_action(self.conn, a, "start_work", user=self.caretaker, timestamp=DAYTIME)
        self.assertTrue(room_all_faulty(self.conn, "205"))
        self.assertEqual(len(self.urgent_alerts("205")), 2)   # לא נשלחה שוב

    # ---------- only once per event ----------

    def test_sent_once_not_on_every_update(self):
        a, b = self.both_faulty("205")
        apply_action(self.conn, a, "start_work", user=self.caretaker, timestamp=DAYTIME)
        apply_action(self.conn, b, "start_work", user=self.caretaker, timestamp=DAYTIME)
        # תקלה נוספת על מזגן שכבר תקול
        self.caretaker_open("205-A")
        self.assertEqual(len(self.urgent_alerts("205")), 2)

    def test_after_one_fixed_and_broken_again_a_new_alert_is_sent(self):
        a, _ = self.both_faulty("205")
        apply_action(self.conn, a, "mark_fixed", user=self.caretaker, timestamp=DAYTIME)
        self.assertFalse(room_all_faulty(self.conn, "205"))   # "תוקן ובבדיקה" = לא חסום
        apply_action(self.conn, a, "fix_failed", timestamp="2026-12-17T11:00:00")
        self.assertTrue(room_all_faulty(self.conn, "205"))
        self.assertEqual(len(self.urgent_alerts("205")), 4)

    def test_false_alarm_on_second_means_no_alert(self):
        self.confirm(self.suspect("205-A"))
        second = self.suspect("205-B")
        apply_action(self.conn, second, "false_alarm", user=self.caretaker, timestamp=DAYTIME)
        self.assertEqual(self.urgent_alerts(), [])

    def test_each_room_on_its_own(self):
        self.both_faulty("205")
        self.confirm(self.suspect("301-A"))
        self.assertEqual(self.urgent_alerts("301"), [])
        self.confirm(self.suspect("301-B"))
        self.assertEqual(len(self.urgent_alerts("301")), 2)
        self.assertEqual(len(self.urgent_alerts("205")), 2)

    def test_notify_false_sends_nothing(self):
        a = self.suspect("205-A", notify=False)
        b = self.suspect("205-B", notify=False)
        self.confirm(a, notify=False)
        self.confirm(b, notify=False)
        self.assertTrue(room_all_faulty(self.conn, "205"))
        self.assertEqual(self.urgent_alerts(), [])

    # ---------- evening, computer rooms, other rooms ----------

    def test_in_the_evening_it_goes_to_the_evening_list(self):
        self.both_faulty("205", timestamp=EVENING)
        alerts = self.urgent_alerts("205")
        self.assertEqual(len(alerts), 2)
        self.assertTrue(all(a["is_evening"] == 1 and a["is_urgent"] == 1 for a in alerts))

    def test_computer_room_goes_to_caretaker(self):
        room = self.conn.execute("SELECT id FROM rooms WHERE is_computer_room = 1 ORDER BY id").fetchone()["id"]
        acs = [r["id"] for r in self.conn.execute("SELECT id FROM acs WHERE room_id = ?", (room,))]
        for ac_id in acs:
            self.confirm(self.suspect(ac_id))
        alerts = self.urgent_alerts(room)
        self.assertEqual([a["recipient_role"] for a in alerts], ["caretaker"])
        self.assertEqual(alerts[0]["is_urgent"], 1)

    def test_room_with_one_ac(self):
        self.conn.execute("DELETE FROM acs WHERE id = '205-B'")
        self.confirm(self.suspect("205-A"))
        alerts = self.urgent_alerts("205")
        self.assertEqual(len(alerts), 2)
        self.assertIn("המזגן היחיד", alerts[0]["message"])

    def test_room_with_three_acs_needs_all_three(self):
        self.conn.execute(
            "INSERT INTO acs (id, room_id, tag, is_main, added_at) "
            "SELECT '205-C', room_id, 'AC-205-9', 0, added_at FROM acs WHERE id = '205-B'")
        self.both_faulty("205")
        self.assertEqual(self.urgent_alerts(), [])
        self.confirm(self.suspect("205-C"))
        alerts = self.urgent_alerts("205")
        self.assertEqual(len(alerts), 2)
        self.assertIn("כל המזגנים", alerts[0]["message"])

    def test_sensor_fault_does_not_count(self):
        self.confirm(self.suspect("205-A"))
        create_fault(self.conn, kind="sensor", source="auto", room_id="205", sensor="presence",
                     description="אין נתון 15 דקות", timestamp=DAYTIME)
        self.assertEqual(self.urgent_alerts(), [])

    def test_regular_alerts_are_not_urgent(self):
        self.suspect("205-A")
        rows = self.conn.execute("SELECT is_urgent FROM alerts WHERE type = 'fault_suspect'").fetchall()
        self.assertTrue(rows)
        self.assertTrue(all(r["is_urgent"] == 0 for r in rows))

    def test_create_alert_urgent_flag(self):
        ids = create_alert(self.conn, "test", "בדיקה", {"caretaker"}, timestamp=DAYTIME, urgent=True)
        self.assertEqual(self.conn.execute("SELECT is_urgent FROM alerts WHERE id = ?", (ids[0],)).fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
