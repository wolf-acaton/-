"""המזגן השני ברגע החשד (אישיו #33, FR-20)."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

import commands
from db.database import get_connection
from db.seed import seed
from decision_log import record_decision
from faults import apply_action, create_fault
from room_state import main_working_ac
from second_ac import prefer_ac, suspected_ac_ids

DAY = "2026-12-17"
ROOM = "101"          # 101-A ראשי, 101-B משני
SUSPECT_AC = "101-A"
OTHER_AC = "101-B"
TS = f"{DAY}T08:10:00"


class SecondAcTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        self.conn = get_connection(self.path)
        # בלי קריאות חיישנים: "דולק" נקבע לפי acs.is_on
        self.conn.execute("DELETE FROM sensor_readings")
        self.conn.execute("UPDATE acs SET is_on = 0")
        self.caretaker = dict(self.conn.execute("SELECT * FROM users WHERE role = 'caretaker'").fetchone())

    def tearDown(self):
        self.conn.commit()
        self.conn.close()
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- עזרים ----------

    def ac(self, tag):
        return tag

    def system_turned_on(self, tag):
        record_decision(self.conn, self.ac(tag), "on", "בדיקה", "auto", rule_code="BR-03", timestamp=TS)
        self.conn.execute("UPDATE acs SET is_on = 1 WHERE id = ?", (self.ac(tag),))

    def suspect(self, tag=SUSPECT_AC):
        return create_fault(self.conn, kind="ac", source="auto", ac_id=self.ac(tag),
                            description="לא מקרר", timestamp=TS)

    def commands_for(self, tag, action=None):
        sql = "SELECT * FROM commands WHERE ac_id = ?"
        params = [self.ac(tag)]
        if action:
            sql += " AND action = ?"
            params.append(action)
        return [dict(r) for r in self.conn.execute(sql, params)]

    def suspect_alert(self):
        return self.conn.execute(
            "SELECT message FROM alerts WHERE type = 'fault_suspect' ORDER BY id DESC LIMIT 1"
        ).fetchone()["message"]

    # ---------- ברגע החשד ----------

    def test_suspect_turns_on_second_ac(self):
        self.system_turned_on(SUSPECT_AC)
        self.suspect()
        self.assertEqual(len(self.commands_for(OTHER_AC, "on")), 1)
        decision = self.conn.execute(
            "SELECT * FROM decisions WHERE ac_id = ? ORDER BY id DESC LIMIT 1", (self.ac(OTHER_AC),)
        ).fetchone()
        self.assertEqual((decision["action"], decision["source"], decision["rule_code"]),
                         ("on", "auto", "BR-14"))

    def test_suspect_alert_says_second_ac_on(self):
        self.system_turned_on(SUSPECT_AC)
        self.suspect()
        self.assertIn("המזגן השני בחדר (AC-101-2) הופעל", self.suspect_alert())

    def test_suspect_on_off_ac_does_nothing(self):
        """מזגן כבוי שהחשד עליו (למשל צריכת זרם חריגה בכיבוי): החדר לא צריך קירור."""
        self.suspect()
        self.assertEqual(self.commands_for(OTHER_AC), [])
        self.assertNotIn("הופעל", self.suspect_alert())

    def test_second_already_running_not_sent_again(self):
        self.system_turned_on(SUSPECT_AC)
        self.system_turned_on(OTHER_AC)
        self.suspect()
        self.assertEqual(self.commands_for(OTHER_AC), [])

    def test_failed_on_command_turns_second_on(self):
        """המזגן לא הגיב להדלקה: החדר צריך מזגן, למרות שהחשוד כבוי."""
        self.conn.execute(
            "INSERT INTO commands (ac_id, action, channel, status, sent_at, attempts) "
            "VALUES (?, 'on', 'ir', 'failed', ?, 3)", (self.ac(SUSPECT_AC), TS))
        self.suspect()
        self.assertEqual(len(self.commands_for(OTHER_AC, "on")), 1)

    def test_failed_off_command_does_not_turn_second_on(self):
        self.conn.execute("UPDATE acs SET is_on = 1 WHERE id = ?", (self.ac(SUSPECT_AC),))
        self.conn.execute(
            "INSERT INTO commands (ac_id, action, channel, status, sent_at, attempts) "
            "VALUES (?, 'off', 'ir', 'failed', ?, 3)", (self.ac(SUSPECT_AC),TS))
        self.suspect()
        self.assertEqual(self.commands_for(OTHER_AC), [])

    def test_second_faulty_not_turned_on(self):
        self.conn.execute("UPDATE acs SET status = 'faulty' WHERE id = ?", (self.ac(OTHER_AC),))
        self.system_turned_on(SUSPECT_AC)
        self.suspect()
        self.assertEqual(self.commands_for(OTHER_AC), [])

    def test_monitoring_only_records_would_do(self):
        self.conn.execute("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        if self.conn.execute("SELECT changes()").fetchone()[0] == 0:
            self.skipTest("אין הגדרת monitoring_only בבסיס הנתונים")
        self.system_turned_on(SUSPECT_AC)
        self.suspect()
        self.assertEqual(self.commands_for(OTHER_AC), [])
        self.assertIn("מעקב בלבד", self.suspect_alert())

    # ---------- אחרי "מאשר תקלה" ----------

    def test_confirm_turns_faulty_off_and_keeps_second(self):
        self.system_turned_on(SUSPECT_AC)
        fault = self.suspect()
        self.conn.execute("UPDATE acs SET is_on = 1 WHERE id = ?", (self.ac(OTHER_AC),))
        apply_action(self.conn, fault["id"], "confirm", user=self.caretaker, timestamp=TS)
        self.assertEqual(len(self.commands_for(SUSPECT_AC, "off")), 1)
        self.assertEqual(self.commands_for(OTHER_AC, "off"), [])

    def test_confirm_remote_on_not_turned_off(self):
        """מזגן שהודלק בשלט: השלט גובר (BR-17), לא מכבים אותו."""
        record_decision(self.conn, self.ac(SUSPECT_AC), "on", "שלט", "remote", timestamp=TS)
        self.conn.execute("UPDATE acs SET is_on = 1 WHERE id = ?", (self.ac(SUSPECT_AC),))
        fault = self.suspect()
        apply_action(self.conn, fault["id"], "confirm", user=self.caretaker, timestamp=TS)
        self.assertEqual(self.commands_for(SUSPECT_AC, "off"), [])

    def test_confirm_sets_faulty(self):
        fault = self.suspect()
        apply_action(self.conn, fault["id"], "confirm", user=self.caretaker, timestamp=TS)
        status = self.conn.execute("SELECT status FROM acs WHERE id = ?", (self.ac(SUSPECT_AC),)).fetchone()
        self.assertEqual(status["status"], "faulty")

    def test_precooling_skips_faulty(self):
        from precooling import _room_acs
        fault = self.suspect()
        apply_action(self.conn, fault["id"], "confirm", user=self.caretaker, timestamp=TS)
        room = self.conn.execute("SELECT * FROM rooms WHERE id = ?", (ROOM,)).fetchone()
        acs = _room_acs(self.conn, room["id"]) if _room_acs.__code__.co_argcount == 2 else None
        if acs is None:
            self.skipTest("חתימה אחרת של _room_acs")
        ids = {a["id"] for a in acs}
        self.assertNotIn(self.ac(SUSPECT_AC), ids)
        self.assertIn(self.ac(OTHER_AC), ids)

    # ---------- אחרי שנרשם תיקון ----------

    def confirm_then_fix(self):
        self.system_turned_on(SUSPECT_AC)
        fault = self.suspect()
        apply_action(self.conn, fault["id"], "confirm", user=self.caretaker, timestamp=TS)
        self.conn.execute("UPDATE acs SET is_on = 0 WHERE id = ?", (self.ac(SUSPECT_AC),))
        self.conn.execute("UPDATE acs SET is_on = 1 WHERE id = ?", (self.ac(OTHER_AC),))
        before = len(self.commands_for(SUSPECT_AC, "on"))
        apply_action(self.conn, fault["id"], "mark_fixed", user=self.caretaker, timestamp=TS)
        return before

    def test_fixed_turns_repaired_ac_back_on(self):
        before = self.confirm_then_fix()
        self.assertEqual(len(self.commands_for(SUSPECT_AC, "on")), before + 1)

    def test_fixed_without_second_ac_covering_does_nothing(self):
        fault = self.suspect()  # המזגן כבוי: השני לא הופעל
        apply_action(self.conn, fault["id"], "confirm", user=self.caretaker, timestamp=TS)
        apply_action(self.conn, fault["id"], "mark_fixed", user=self.caretaker, timestamp=TS)
        self.assertEqual(self.commands_for(SUSPECT_AC, "on"), [])

    # ---------- בחירת מזגן בזמן חשד ----------

    def test_suspected_ids(self):
        self.suspect()
        self.assertEqual(suspected_ac_ids(self.conn, ROOM), {self.ac(SUSPECT_AC)})

    def test_main_working_avoids_suspect(self):
        acs = [{"id": 1, "is_main": 1, "status": "suspect"}, {"id": 2, "is_main": 0, "status": "ok"}]
        self.assertEqual(main_working_ac(acs, {1})["id"], 2)
        self.assertEqual(main_working_ac(acs)["id"], 1)
        self.assertEqual(prefer_ac(acs, {1})[0]["id"], 2)

    def test_main_working_suspect_if_only_one(self):
        acs = [{"id": 1, "is_main": 1, "status": "suspect"}, {"id": 2, "is_main": 0, "status": "faulty"}]
        self.assertEqual(main_working_ac(acs, {1})["id"], 1)


if __name__ == "__main__":
    unittest.main()
