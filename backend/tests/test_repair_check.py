"""בדיקה אחרי תיקון (אישיו #45, FR-21, BR-19b). מתיקיית backend:
    python -m unittest tests.test_repair_check -v

כמו בטסטים של #32: הקריאות עוברות בכתובת האמיתית /api/sensors/readings,
ואב הבית רושם את התיקון דרך /api/faults/{id}/repairs, כמו מהממשק.
"""

import json

from db.database import connect
from tests.test_fault_detection import COLD_AIR, DAY, OFF, ROOM, WARM_AIR, FaultDetectionBase


class RepairCheckBase(FaultDetectionBase):
    def setUp(self):
        super().setUp()
        self.send_many("09:00", "09:20")  # 101-A עובד בלי לקרר: נפתח חשד
        self.fault_id = self.ac_faults()[0]["id"]
        self.action(self.fault_id, "confirm")

    def repair(self, fault_id=None, cost=450):
        res = self.client.post(f"/api/faults/{fault_id or self.fault_id}/repairs",
                               json={"work_done": "הוחלף קבל", "cost": cost, "technician": "יוסי"},
                               headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def fault(self, fault_id=None):
        return self.rows("SELECT * FROM faults WHERE id = ?", (fault_id or self.fault_id,))[0]

    def history(self, fault_id=None):
        return self.rows("SELECT to_status, action, note FROM fault_status_history WHERE fault_id = ? ORDER BY id",
                         (fault_id or self.fault_id,))

    def repair_alerts(self):
        return self.rows("SELECT recipient_role, message FROM alerts WHERE type = 'repair_failed' ORDER BY id")


class TestAcRepair(RepairCheckBase):
    def test_repair_starts_the_test(self):
        self.assertEqual(self.repair()["status"], "fixed_testing")
        self.assertEqual(self.rows("SELECT check_from FROM repairs")[0]["check_from"], f"{DAY}T09:20:00")

    def test_successful_repair_closes_the_fault(self):
        self.repair()
        self.send_many("09:25", "09:35", a_temp=COLD_AIR)
        self.assertEqual(self.fault()["status"], "fixed_testing")  # עוד לא עברו 15 דקות
        self.send("09:40", a_temp=COLD_AIR)
        fault = self.fault()
        self.assertEqual((fault["status"], fault["close_reason"]), ("closed", "fixed"))
        self.assertEqual(fault["closed_at"], f"{DAY}T09:40:00")
        last = self.history()[-1]
        self.assertEqual(last["action"], "fix_verified")
        self.assertIn("הבדיקה אחרי התיקון עברה", last["note"])
        self.assertEqual(self.ac_status(), "ok")
        self.assertEqual(self.repair_alerts(), [])

    def test_failed_repair_reopens_the_fault_with_the_note(self):
        self.repair()
        self.send_many("09:25", "09:40", a_temp=WARM_AIR)
        fault = self.fault()
        self.assertEqual((fault["status"], fault["reopened"]), ("open", 1))
        last = self.history()[-1]
        self.assertEqual(last["action"], "fix_failed")
        self.assertTrue(last["note"].startswith("התיקון לא הצליח"))
        alerts = self.repair_alerts()
        self.assertEqual([a["recipient_role"] for a in alerts], ["caretaker"])
        self.assertIn("התקלה נפתחה מחדש", alerts[0]["message"])

    def test_waits_while_the_ac_is_off(self):
        self.repair()
        self.send_many("09:25", "11:00", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(self.fault()["status"], "fixed_testing")

    def test_old_readings_do_not_count(self):
        # לפני התיקון המזגן עבד 20 דקות בלי לקרר. זה לא נחשב ככישלון של התיקון.
        self.repair()
        self.send("09:25", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(self.fault()["status"], "fixed_testing")

    def test_short_run_with_cooling_passes(self):
        self.repair()
        self.send_many("09:25", "09:30", a_temp=COLD_AIR)
        self.send("09:35", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(self.fault()["status"], "closed")

    def test_short_run_without_cooling_waits_for_the_next_run(self):
        self.repair()
        self.send_many("09:25", "09:30", a_temp=WARM_AIR)
        self.send_many("09:35", "10:00", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(self.fault()["status"], "fixed_testing")
        self.send_many("10:05", "10:20", a_temp=COLD_AIR)
        self.assertEqual(self.fault()["status"], "closed")

    def test_ac_that_ignores_the_on_command_fails(self):
        self.repair()
        self.send("09:25", a_amps=OFF, a_temp=ROOM)
        self.command("101-A", "on")
        self.send("09:30", a_amps=OFF, a_temp=ROOM)
        self.send("09:35", a_amps=OFF, a_temp=ROOM)
        fault = self.fault()
        self.assertEqual(fault["status"], "open")
        self.assertIn("לא הגיב לפקודת הדלקה", self.history()[-1]["note"])

    def test_cost_shows_in_the_ac_card(self):
        self.repair(cost=450)
        self.send_many("09:25", "09:40", a_temp=COLD_AIR)
        repairs = self.rows("SELECT cost, technician FROM repairs WHERE ac_id = '101-A'")
        self.assertEqual(repairs, [{"cost": 450, "technician": "יוסי"}])

    def test_second_repair_is_tested_again(self):
        self.repair()
        self.send_many("09:25", "09:40", a_temp=WARM_AIR)
        self.assertEqual(self.fault()["status"], "open")
        self.repair()
        self.assertEqual(self.rows("SELECT check_from FROM repairs ORDER BY id")[-1]["check_from"],
                         f"{DAY}T09:40:00")
        self.send_many("09:45", "10:00", a_temp=COLD_AIR)
        self.assertEqual(self.fault()["status"], "closed")

    def test_repair_from_before_the_upgrade_is_checked_from_the_next_reading(self):
        self.repair()
        with connect(self.path) as conn:
            conn.execute("UPDATE repairs SET check_from = NULL")
        self.send("09:25", a_temp=WARM_AIR)
        self.assertEqual(self.rows("SELECT check_from FROM repairs")[0]["check_from"], f"{DAY}T09:25:00")
        self.send_many("09:30", "09:40", a_temp=WARM_AIR)
        self.assertEqual(self.fault()["status"], "fixed_testing")  # 09:25 עד 09:40 לא נספר: מתחילים אחרי 09:25
        self.send("09:45", a_temp=WARM_AIR)
        self.assertEqual(self.fault()["status"], "open")

    def test_rule_off_does_not_check(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-19b'")
        self.repair()
        self.send_many("09:25", "10:00", a_temp=WARM_AIR)
        self.assertEqual(self.fault()["status"], "fixed_testing")

    def test_check_minutes_come_from_the_rule(self):
        with connect(self.path) as conn:
            row = conn.execute("SELECT params FROM rules WHERE code = 'BR-19b'").fetchone()
            params = json.loads(row["params"])
            params["check_min"] = 30
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-19b'", (json.dumps(params),))
        self.repair()
        self.send_many("09:25", "09:50", a_temp=WARM_AIR)
        self.assertEqual(self.fault()["status"], "fixed_testing")
        self.send("09:55", a_temp=WARM_AIR)
        self.assertEqual(self.fault()["status"], "open")


class TestSensorRepair(FaultDetectionBase):
    """תקלת חיישן נוכחות: החיישן לא שלח 15 דקות (#41)."""

    def setUp(self):
        super().setUp()
        self.send_many("09:00", "09:15", a_amps=OFF, a_temp=ROOM, presence=None)
        rows = self.rows("SELECT id FROM faults WHERE kind = 'sensor' AND sensor = 'presence'")
        self.fault_id = rows[0]["id"]
        self.action(self.fault_id, "confirm")
        res = self.client.post(f"/api/faults/{self.fault_id}/repairs", json={"work_done": "הוחלף חיישן"},
                               headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)

    def status(self):
        return self.rows("SELECT status FROM faults WHERE id = ?", (self.fault_id,))[0]["status"]

    def test_sensor_sending_again_passes(self):
        self.send_many("09:20", "09:30", a_amps=OFF, a_temp=ROOM, presence=True)
        self.assertEqual(self.status(), "fixed_testing")
        self.send("09:35", a_amps=OFF, a_temp=ROOM, presence=True)
        self.assertEqual(self.status(), "closed")

    def test_sensor_still_silent_fails(self):
        self.send_many("09:20", "09:25", a_amps=OFF, a_temp=ROOM, presence=None)
        self.assertEqual(self.status(), "fixed_testing")
        self.send("09:30", a_amps=OFF, a_temp=ROOM, presence=None)
        self.assertEqual(self.status(), "open")
        self.assertIn("לא הגיע מהחיישן נתון", self.rows(
            "SELECT note FROM fault_status_history WHERE fault_id = ? ORDER BY id DESC LIMIT 1",
            (self.fault_id,))[0]["note"])

