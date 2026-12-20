"""מזגן אחד מספיק ומזגן ראשי (אישיו #29, FR-09, FR-32 א', BR-09)."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from ac_cards import update_ac
from db.database import connect
from db.seed import seed
from decision_log import record_decision
from one_ac import run_one_ac, turned_on_by_system
from sensor_readings import save_message

DAY = "2026-12-17"
CLASSROOM = "101"      # 101-A ראשי, 101-B משני
COMPUTER_ROOM = "401"  # 401-A ראשי, 401-B משני
ON_AMPS = 9.8


def at(hhmm):
    return f"{DAY}T{hhmm}:00"


class OneAcBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        for room in (CLASSROOM, COMPUTER_ROOM):  # שיעור אחד בכל חדר, 08:00 עד 08:45
            self.sql("DELETE FROM lessons WHERE room_id = ?", room)
            self.add_lesson(room, "08:00", "08:45")

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- עזרים ----------

    def sql(self, sql, *params):
        with connect(self.path) as conn:
            conn.execute(sql, params)

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def add_lesson(self, room, start, end, cancelled=0):
        self.sql("INSERT INTO lessons (room_id, date, start_time, end_time, subject, is_cancelled) "
                 "VALUES (?, ?, ?, ?, 'חומש', ?)", room, DAY, start, end, cancelled)

    def set_rule(self, code, is_active=None, **params):
        with connect(self.path) as conn:
            rule = conn.execute("SELECT params, is_active FROM rules WHERE code = ?", (code,)).fetchone()
            new_params = {**json.loads(rule["params"]), **params}
            active = rule["is_active"] if is_active is None else int(is_active)
            conn.execute("UPDATE rules SET params = ?, is_active = ? WHERE code = ?",
                         (json.dumps(new_params), active, code))

    def decide(self, ac_id, action, source="auto", rule_code=None, hhmm="08:05"):
        """פעולה ביומן, כמו שהמערכת (auto), השלט (remote) או הלוח (dashboard) היו רושמים."""
        with connect(self.path) as conn:
            record_decision(conn, ac_id, action, "בדיקה", source, rule_code=rule_code, timestamp=at(hhmm))

    def system_turns_on(self, *ac_ids):
        for ac_id in ac_ids:
            self.decide(ac_id, "on", "auto", "BR-03")

    def run_at(self, hhmm, room_temp, room=CLASSROOM):
        """קריאת חיישנים מהחדר בשעה hhmm (בלי קריאות מזגנים: "דולק" לפי היומן), ואז הכלל."""
        with connect(self.path) as conn:
            save_message(conn, {"room_id": room, "timestamp": at(hhmm), "presence": True,
                                "room_temp": room_temp, "acs": []})
            return [tuple(a) for a in run_one_ac(conn, room, at(hhmm))]

    def is_on(self, ac_id):
        return bool(self.rows("SELECT is_on FROM acs WHERE id = ?", ac_id)[0]["is_on"])

    def rule_log(self):
        return self.rows("SELECT ac_id, action, source, reason, would_do FROM decisions "
                         "WHERE rule_code = 'BR-09' ORDER BY id")


class TestCooledRoom(OneAcBase):
    """תנאי הסיום: בחדר של 24° רץ רק הראשי."""

    def test_only_main_runs_at_24_degrees(self):
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("08:20", 24.0), [("101-B", "off")])
        self.assertTrue(self.is_on("101-A"))
        self.assertFalse(self.is_on("101-B"))

    def test_logged_for_the_savings_report(self):
        self.system_turns_on("101-A", "101-B")
        self.run_at("08:20", 24.0)
        (row,) = self.rule_log()
        self.assertEqual((row["ac_id"], row["action"], row["source"], row["would_do"]),
                         ("101-B", "off", "auto", 0))
        self.assertIn("24°", row["reason"])
        self.assertIn("AC-101-1", row["reason"])

    def test_command_sent_to_the_secondary_only(self):
        self.system_turns_on("101-A", "101-B")
        self.run_at("08:20", 24.0)
        self.assertEqual(self.sent, [{"ac_id": "101-B", "action": "off"}])
        self.assertEqual(self.rows("SELECT ac_id, action, status FROM commands"),
                         [{"ac_id": "101-B", "action": "off", "status": "pending"}])

    def test_does_not_repeat_on_next_reading(self):
        self.system_turns_on("101-A", "101-B")
        self.run_at("08:20", 24.0)
        self.assertEqual(self.run_at("08:25", 24.0), [])
        self.assertEqual(len(self.rule_log()), 1)

    def test_only_one_ac_running_does_nothing(self):
        self.system_turns_on("101-A")
        self.assertEqual(self.run_at("08:20", 24.0), [])
        self.assertEqual(self.rule_log(), [])

    def test_no_ac_running_does_nothing(self):
        self.assertEqual(self.run_at("08:20", 24.0), [])

    def test_main_not_running_keeps_the_secondary(self):
        self.system_turns_on("101-B")
        self.assertEqual(self.run_at("08:20", 24.0), [])
        self.assertTrue(self.is_on("101-B"))


class TestTemperatureLimit(OneAcBase):
    """שני מזגנים רק מ-27° (בחדר מחשבים מ-26°)."""

    def test_two_acs_allowed_from_27(self):
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("08:20", 27.0), [])
        self.assertTrue(self.is_on("101-B"))

    def test_secondary_off_just_below_27(self):
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("08:20", 26.9), [("101-B", "off")])

    def test_computer_room_two_acs_allowed_from_26(self):
        self.system_turns_on("401-A", "401-B")
        self.assertEqual(self.run_at("08:20", 26.0, COMPUTER_ROOM), [])

    def test_computer_room_secondary_off_below_26(self):
        self.system_turns_on("401-A", "401-B")
        self.assertEqual(self.run_at("08:20", 25.9, COMPUTER_ROOM), [("401-B", "off")])

    def test_classroom_uses_27_not_26(self):
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("08:20", 26.5), [("101-B", "off")])

    def test_limits_come_from_the_rule_settings(self):
        self.set_rule("BR-09", two_acs_from=25, two_acs_from_computer_room=23)
        self.system_turns_on("101-A", "101-B", "401-A", "401-B")
        self.assertEqual(self.run_at("08:20", 25.0), [])
        self.assertEqual(self.run_at("08:21", 24.9), [("101-B", "off")])
        self.assertEqual(self.run_at("08:22", 23.0, COMPUTER_ROOM), [])
        self.assertEqual(self.run_at("08:23", 22.9, COMPUTER_ROOM), [("401-B", "off")])

    def test_no_room_temperature_does_nothing(self):
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("08:20", None), [])
        self.assertTrue(self.is_on("101-B"))


class TestMainAc(OneAcBase):
    """תנאי הסיום: הראשי שאב הבית בחר, ואם הוא תקול – השני."""

    def test_changed_main_is_the_one_that_stays(self):
        with connect(self.path) as conn:
            update_ac(conn, "AC-101-2", {"is_main": True})
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("08:20", 24.0), [("101-A", "off")])
        self.assertFalse(self.is_on("101-A"))
        self.assertTrue(self.is_on("101-B"))

    def test_faulty_main_secondary_stays(self):
        self.system_turns_on("101-A", "101-B")
        self.sql("UPDATE acs SET status = 'faulty' WHERE id = '101-A'")
        self.assertEqual(self.run_at("08:20", 24.0), [])  # לא שולחים פקודה למזגן תקול
        self.assertEqual(self.sent, [])
        self.assertTrue(self.is_on("101-B"))

    def test_faulty_main_not_running_secondary_stays(self):
        self.system_turns_on("101-B")
        self.sql("UPDATE acs SET status = 'faulty' WHERE id = '101-A'")
        self.assertEqual(self.run_at("08:20", 24.0), [])
        self.assertTrue(self.is_on("101-B"))

    def test_faulty_secondary_does_not_stop_the_main(self):
        self.system_turns_on("101-A", "101-B")
        self.sql("UPDATE acs SET status = 'faulty' WHERE id = '101-B'")
        self.assertEqual(self.run_at("08:20", 24.0), [])
        self.assertTrue(self.is_on("101-A"))

    def test_suspect_main_is_still_the_main(self):
        self.system_turns_on("101-A", "101-B")
        self.sql("UPDATE acs SET status = 'suspect' WHERE id = '101-A'")
        self.assertEqual(self.run_at("08:20", 24.0), [("101-B", "off")])

    def test_both_faulty_does_nothing(self):
        self.system_turns_on("101-A", "101-B")
        self.sql("UPDATE acs SET status = 'faulty' WHERE room_id = ?", CLASSROOM)
        self.assertEqual(self.run_at("08:20", 24.0), [])


class TestOnlySystemTurnedOn(OneAcBase):
    """הכלל חל רק על מזגנים שהמערכת הדליקה."""

    def test_secondary_turned_on_by_remote_is_left_alone(self):
        self.system_turns_on("101-A")
        self.decide("101-B", "on", "remote")
        self.assertEqual(self.run_at("08:20", 24.0), [])
        self.assertTrue(self.is_on("101-B"))

    def test_secondary_turned_on_from_the_board_is_left_alone(self):
        self.system_turns_on("101-A")
        self.decide("101-B", "on", "dashboard")
        self.assertEqual(self.run_at("08:20", 24.0), [])

    def test_remote_change_after_the_system_turned_on(self):
        self.system_turns_on("101-A", "101-B")
        self.decide("101-B", "off", "remote", hhmm="08:10")
        self.decide("101-B", "on", "remote", hhmm="08:12")
        self.assertEqual(self.run_at("08:20", 24.0), [])
        self.assertTrue(self.is_on("101-B"))

    def test_turned_on_by_system_helper(self):
        with connect(self.path) as conn:
            self.assertFalse(turned_on_by_system(conn, "101-B"))
        self.system_turns_on("101-B")
        with connect(self.path) as conn:
            self.assertTrue(turned_on_by_system(conn, "101-B"))
        self.decide("101-B", "off", "auto", "BR-06", hhmm="08:10")
        with connect(self.path) as conn:
            self.assertFalse(turned_on_by_system(conn, "101-B"))


class TestWhenTheRuleActs(OneAcBase):
    def test_not_outside_a_lesson(self):
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("09:30", 24.0), [])
        self.assertTrue(self.is_on("101-B"))

    def test_not_in_a_cancelled_lesson(self):
        self.sql("UPDATE lessons SET is_cancelled = 1 WHERE room_id = ?", CLASSROOM)
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("08:20", 24.0), [])

    def test_rule_switched_off_does_nothing(self):
        self.set_rule("BR-09", is_active=False)
        self.system_turns_on("101-A", "101-B")
        self.assertEqual(self.run_at("08:20", 24.0), [])
        self.assertTrue(self.is_on("101-B"))

    def test_unknown_room_does_nothing(self):
        with connect(self.path) as conn:
            self.assertEqual(run_one_ac(conn, "999", at("08:20")), [])

    def test_monitoring_only_logs_would_do_once(self):
        self.system_turns_on("101-A", "101-B")
        self.sql("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.assertEqual(self.run_at("08:20", 24.0), [("101-B", "off")])
        self.assertEqual(self.run_at("08:25", 24.0), [])
        self.assertEqual(self.sent, [])
        self.assertTrue(self.is_on("101-B"))
        (row,) = self.rule_log()
        self.assertEqual(row["would_do"], 1)


class TestSensorsApi(OneAcBase):
    def test_runs_after_a_sensor_reading(self):
        self.system_turns_on("101-A", "101-B")
        from main import app
        res = TestClient(app).post("/api/sensors/readings", json={
            "room_id": CLASSROOM, "timestamp": at("08:20"), "presence": True, "room_temp": 24.0,
            "acs": [{"ac_id": f"{CLASSROOM}-{letter}", "temp_near_ac": 18.0, "current_amps": ON_AMPS}
                    for letter in "AB"],
        })
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["one_ac"], [["101-B", "off"]])
        self.assertFalse(self.is_on("101-B"))
        self.assertEqual([r["ac_id"] for r in self.rule_log()], ["101-B"])


if __name__ == "__main__":
    unittest.main()
