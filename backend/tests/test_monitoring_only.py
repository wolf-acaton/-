"""Tests for "monitoring only" mode (issue #23, FR-15). From the backend folder:
    python -m unittest discover -v

In monitoring mode no command reaches the hardware, except the night shutoff (BR-12),
and the log says "הייתי עושה...".
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from commands import send_command
from db.database import connect
from db.seed import seed
from tests.test_commands import OFF_AMPS, ON_AMPS, reading


class TestMonitoringOnly(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        # הבדיקות כאן על שליחת פקודות, לא על הקירור מראש (#20): בנתוני הדמה יש שיעור בחדר 101
        # ב-08:50–09:35, ובלי זה BR-03 מדליק מזגן בקריאה של 09:00 ומוסיף פקודה שהבדיקות לא מצפות לה.
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code IN ('BR-01', 'BR-02', 'BR-03')")
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        # הכלל של #20 (BR-03) מדליק מזגן בשיעור כשבחדר מעל 24°, וקריאת הפתיחה כאן היא 27° בזמן שיעור.
        # הבדיקות כאן סופרות פקודות, אז מכבים אותו כדי שלא תצא פקודה נוספת שאינה חלק מהבדיקה.
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-03'")
        from main import app
        self.client = TestClient(app)
        self.headers = {}
        self.send_reading("101", "2026-12-17T09:00:00", OFF_AMPS)

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- helpers ----------

    def login(self, username):
        if username not in self.headers:
            res = self.client.post("/api/login", json={"username": username, "password": "1234"})
            self.assertEqual(res.status_code, 200, res.text)
            self.headers[username] = {"Authorization": f"Bearer {res.json()['token']}"}
        return self.headers[username]

    def set_monitoring(self, value, username="caretaker"):
        return self.client.put("/api/settings/monitoring_only", json={"value": value},
                               headers=self.login(username))

    def monitoring_on(self):
        self.assertEqual(self.set_monitoring(True).status_code, 200)

    def send_reading(self, *args, **kwargs):
        res = self.client.post("/api/sensors/readings", json=reading(*args, **kwargs))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def command(self, ac_id, action, reason="בדיקה", source="auto", **kwargs):
        with connect(self.path) as conn:
            return send_command(conn, ac_id, action, reason, source, **kwargs)

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def ac(self, ac_id):
        return self.rows("SELECT is_on, on_since, work_hours FROM acs WHERE id = ?", ac_id)[0]

    def turn_on_for_real(self, ac_id="101-A"):
        """Monitoring off: the AC is turned on and the sensors confirm it."""
        result = self.command(ac_id, "on")
        self.send_reading("101", "2026-12-17T09:05:00", ON_AMPS)
        self.assertEqual(self.rows("SELECT status FROM commands WHERE id = ?", result["command_id"]),
                         [{"status": "verified"}])
        self.sent.clear()

    # ---------- no commands, only "הייתי עושה..." ----------

    def test_command_is_not_sent_and_is_logged_as_would_do(self):
        self.monitoring_on()
        result = self.command("101-A", "on", reason="שיעור מתחיל", rule_code="BR-01")
        self.assertEqual(self.sent, [])
        self.assertTrue(result["monitoring_only"])
        self.assertEqual(result["status"], "not_sent")
        self.assertIsNone(result["command_id"])
        self.assertFalse(result["delivered"])
        self.assertEqual(self.rows("SELECT * FROM commands"), [])
        log = self.rows("SELECT id, action, reason, source, rule_code, would_do FROM decisions "
                        "WHERE ac_id = '101-A'")
        self.assertEqual(log, [{"id": result["decision_id"], "action": "on", "reason": "שיעור מתחיל",
                                "source": "auto", "rule_code": "BR-01", "would_do": 1}])

    def test_would_do_does_not_change_the_ac_or_its_work_hours(self):
        self.turn_on_for_real()
        before = self.ac("101-A")
        self.monitoring_on()
        self.command("101-A", "off", reason="החדר ריק 15 דקות", rule_code="BR-06")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.ac("101-A"), before)
        self.assertEqual(before["is_on"], 1)

    def test_every_kind_of_command_is_held(self):
        self.monitoring_on()
        self.command("101-A", "on", source="dashboard", user_id=1)
        self.command("101-A", "set", setpoint=24, mode="cool")
        self.command("101-A", "relay_off")
        self.command("101-A", "off", source="system")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows("SELECT * FROM commands"), [])
        self.assertEqual(self.rows("SELECT DISTINCT would_do FROM decisions"), [{"would_do": 1}])

    def test_bad_command_is_still_rejected_in_monitoring_mode(self):
        self.monitoring_on()
        with self.assertRaises(commands.CommandError):
            self.command("101-B", "relay_off")  # no relay on this AC
        with self.assertRaises(commands.CommandError):
            self.command("999-A", "on")
        self.assertEqual(self.rows("SELECT * FROM decisions"), [])

    # ---------- the night shutoff still works ----------

    def test_night_shutoff_is_sent_in_monitoring_mode(self):
        self.turn_on_for_real()
        self.monitoring_on()
        off = self.command("101-A", "off", reason="כיבוי לילה: שעת הסגירה", source="system",
                           rule_code="BR-12")
        relay = self.command("101-A", "relay_off", reason="כיבוי לילה: ניתוק הקונטקטור",
                             source="system", rule_code="BR-12")
        self.assertFalse(off["monitoring_only"])
        self.assertFalse(relay["monitoring_only"])
        self.assertEqual(self.sent, [{"ac_id": "101-A", "action": "off"},
                                     {"ac_id": "101-A", "action": "off", "channel": "relay"}])
        self.assertEqual(self.ac("101-A")["is_on"], 0)
        self.assertEqual(self.rows("SELECT DISTINCT would_do FROM decisions WHERE rule_code = 'BR-12'"),
                         [{"would_do": 0}])

    def test_morning_reconnect_is_sent_in_monitoring_mode(self):
        self.monitoring_on()
        self.command("101-A", "relay_on", reason="חיבור הקונטקטור בבוקר", source="system",
                     rule_code="BR-12")
        self.assertEqual(self.sent, [{"ac_id": "101-A", "action": "on", "channel": "relay"}])

    def test_night_rule_does_not_open_other_actions(self):
        self.monitoring_on()
        self.command("101-A", "on", rule_code="BR-12")
        self.command("101-A", "set", setpoint=24, rule_code="BR-12")
        self.assertEqual(self.sent, [])

    def test_night_shutoff_that_failed_is_still_resent(self):
        self.turn_on_for_real()
        self.monitoring_on()
        result = self.command("101-A", "off", reason="כיבוי לילה", source="system", rule_code="BR-12")
        self.send_reading("101", "2026-12-17T09:10:00", ON_AMPS)
        self.assertEqual(self.rows("SELECT status, attempts FROM commands WHERE id = ?",
                                   result["command_id"]), [{"status": "pending", "attempts": 2}])
        self.assertEqual(len(self.sent), 2)

    # ---------- switching the mode ----------

    def test_pending_command_is_not_resent_after_switching_to_monitoring(self):
        result = self.command("101-A", "on")
        self.assertEqual(len(self.sent), 1)
        self.monitoring_on()
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS)  # the AC did not turn on
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.rows("SELECT status FROM commands WHERE id = ?", result["command_id"]),
                         [{"status": "cancelled"}])
        self.assertEqual(self.rows("SELECT * FROM alerts"), [])
        self.assertEqual(self.ac("101-A")["is_on"], 0)
        last = self.rows("SELECT action, source, reason FROM decisions ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(last["action"], "off")
        self.assertEqual(last["source"], "system")
        self.assertIn("מעקב בלבד", last["reason"])
        # The log matches reality, so the next reading is not taken as a remote change.
        res = self.send_reading("101", "2026-12-17T09:10:00", OFF_AMPS)
        self.assertEqual(res["remote_changes"], [])

    def test_commands_are_sent_again_when_monitoring_is_turned_off(self):
        self.monitoring_on()
        self.command("101-A", "on")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.set_monitoring(False).status_code, 200)
        result = self.command("101-A", "on")
        self.assertEqual(self.sent, [{"ac_id": "101-A", "action": "on"}])
        self.assertFalse(result["monitoring_only"])
        self.assertEqual(self.ac("101-A")["is_on"], 1)

    def test_only_the_caretaker_can_switch_the_mode(self):
        for username in ("secretary_d", "management"):
            self.assertEqual(self.set_monitoring(True, username).status_code, 403)
        self.assertEqual(self.client.put("/api/settings/monitoring_only", json={"value": True})
                         .status_code, 401)
        self.command("101-A", "on")
        self.assertEqual(self.sent, [{"ac_id": "101-A", "action": "on"}])

    # ---------- the log in the API ----------

    def test_log_api_shows_would_do(self):
        self.monitoring_on()
        self.command("101-A", "off", reason="החדר ריק 15 דקות", rule_code="BR-06")
        res = self.client.get("/api/decisions?ac_id=101-A", headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        entry = res.json()[0]
        self.assertIs(entry["would_do"], True)
        self.assertEqual(entry["action_text"], "הייתי עושה: כיבוי")
        self.assertEqual(entry["reason"], "החדר ריק 15 דקות")

    def test_log_api_marks_real_actions(self):
        self.command("101-A", "on")
        entry = self.client.get("/api/decisions?ac_id=101-A", headers=self.login("caretaker")).json()[0]
        self.assertIs(entry["would_do"], False)
        self.assertEqual(entry["action_text"], "הדלקה")


if __name__ == "__main__":
    unittest.main()
