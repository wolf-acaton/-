"""בדיקות לפקודה מהלוח עם תוקף (אישיו #40, FR-10, BR-11)."""

import os
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from board_command import active_board_command, recheck_expired, rules_may_act
from commands import send_command
from db.database import connect
from db.seed import seed

ON_AMPS = 9.8
OFF_AMPS = 0.05


def at(hhmm):
    return f"2026-12-17T{hhmm}:00"


class TestBoardCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        with connect(self.path) as conn:  # הבדיקה מחדש היא לחדר בלי שיעור. בזמן שיעור BR-06 מטפל
            conn.execute("DELETE FROM lessons WHERE room_id = '101'")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        from main import app
        self.client = TestClient(app)
        self.tokens = {}
        self.reading(at("09:00"), OFF_AMPS, presence=False)

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def headers(self, username):
        if username not in self.tokens:
            res = self.client.post("/api/login", json={"username": username, "password": "1234"})
            self.tokens[username] = res.json()["token"]
        return {"Authorization": f"Bearer {self.tokens[username]}"}

    def command(self, ac_id, action, username="caretaker"):
        return self.client.post(f"/api/acs/{ac_id}/command", json={"action": action},
                                headers=self.headers(username))

    def reading(self, timestamp, amps, presence=True, room_id="101"):
        res = self.client.post("/api/sensors/readings", json={
            "room_id": room_id, "timestamp": timestamp, "presence": presence, "room_temp": 27.0,
            "acs": [{"ac_id": f"{room_id}-A", "temp_near_ac": 18.0 if amps > 1 else 27.0,
                     "current_amps": amps}],
        })
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def active(self, ac_id, hhmm):
        with connect(self.path) as conn:
            return active_board_command(conn, ac_id, datetime.fromisoformat(at(hhmm)))

    def may_act(self, ac_id, hhmm):
        with connect(self.path) as conn:
            return rules_may_act(conn, ac_id, datetime.fromisoformat(at(hhmm)))

    def set_rule(self, changes):
        res = self.client.patch("/api/rules/BR-11", json=changes, headers=self.headers("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)

    def recheck_alerts(self, alert_type="board_command_expired", room_id="101"):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM alerts WHERE type = ? AND room_id = ? ORDER BY id", (alert_type, room_id))]

    def room_ac(self, ac_id):
        room = self.client.get(f"/api/rooms/{ac_id.split('-')[0]}", headers=self.headers("caretaker")).json()
        return next(ac for ac in room["acs"] if ac["id"] == ac_id)

    # התוקף

    def test_board_on_is_valid_for_60_minutes(self):
        res = self.command("101-A", "on")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["valid_until"], at("10:00"))
        self.assertEqual(self.active("101-A", "09:59")["action"], "on")
        self.assertFalse(self.may_act("101-A", "09:59"))
        self.assertIsNone(self.active("101-A", "10:00"))
        self.assertTrue(self.may_act("101-A", "10:00"))

    def test_board_off_is_valid_too(self):
        self.command("101-A", "off")
        self.assertEqual(self.active("101-A", "09:30")["action"], "off")
        self.assertTrue(self.may_act("101-A", "10:01"))

    def test_other_ac_and_automatic_decisions_are_not_protected(self):
        self.command("101-A", "on")
        self.assertTrue(self.may_act("101-B", "09:10"))
        with connect(self.path) as conn:
            send_command(conn, "102-A", "on", "קירור מראש", "auto", rule_code="BR-02")
        self.assertTrue(self.may_act("102-A", "09:10"))

    def test_turn_off_now_from_alert_has_no_validity(self):
        """"לכבות עכשיו" מהתראת חדר ריק נשלח מהלוח עם BR-06, ולא חוסם את הכללים."""
        with connect(self.path) as conn:
            send_command(conn, "101-A", "off", "כיבוי עכשיו מהתראת חדר ריק", source="dashboard",
                         rule_code="BR-06")
        self.assertIsNone(self.active("101-A", "09:05"))
        self.assertTrue(self.may_act("101-A", "09:05"))

    def test_relay_commands_have_no_validity(self):
        res = self.command("101-A", "relay_off")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIsNone(res.json()["valid_until"])
        self.assertTrue(self.may_act("101-A", "09:10"))

    def test_remote_change_ends_the_board_command(self):
        self.command("101-A", "on")
        self.reading(at("09:05"), ON_AMPS)
        self.command("101-A", "off")
        self.reading(at("09:10"), ON_AMPS)  # בשלט: נשאר דולק, שתי קריאות ברצף
        self.reading(at("09:15"), ON_AMPS)
        self.assertIsNone(self.active("101-A", "09:20"))

    def test_validity_follows_the_rules_screen(self):
        self.set_rule({"params": {"valid_min": 30}})
        self.command("101-A", "on")
        self.assertIsNotNone(self.active("101-A", "09:29"))
        self.assertIsNone(self.active("101-A", "09:30"))

    def test_rule_turned_off_means_no_validity(self):
        self.set_rule({"is_active": False})
        res = self.command("101-A", "on")
        self.assertIsNone(res.json()["valid_until"])
        self.assertTrue(self.may_act("101-A", "09:00"))

    def test_monitoring_only_board_command_still_has_validity(self):
        res = self.client.put("/api/settings/monitoring_only", json={"value": True},
                              headers=self.headers("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        res = self.command("101-A", "on")
        self.assertTrue(res.json()["monitoring_only"])
        self.assertEqual(res.json()["valid_until"], at("10:00"))

    def test_room_state_shows_the_board_command(self):
        self.command("101-A", "on")
        self.reading(at("09:05"), ON_AMPS, presence=False)
        self.assertEqual(self.room_ac("101-A")["board_command"], {"action": "on", "until": at("10:00")})
        self.assertIsNone(self.room_ac("101-B")["board_command"])
        self.reading(at("10:00"), ON_AMPS)
        self.assertIsNone(self.room_ac("101-A")["board_command"])

    # הרשאות

    def test_permissions(self):
        self.assertEqual(self.command("101-A", "on", "secretary_d").status_code, 200)
        self.assertEqual(self.command("201-A", "on", "secretary_d").status_code, 403)
        self.assertEqual(self.command("201-A", "on", "caretaker").status_code, 200)
        self.assertEqual(self.command("101-A", "off", "management").status_code, 403)

    # בדיקה חוזרת אחרי 60 דקות (תנאי הסיום)

    def test_board_on_in_empty_room_is_rechecked_after_60_minutes(self):
        self.command("101-A", "on")
        for hhmm in ("09:05", "09:30", "09:55"):
            self.assertEqual(self.reading(at(hhmm), ON_AMPS, presence=False)["board_command_expired"], [])
        self.assertEqual(self.recheck_alerts(), [])

        result = self.reading(at("10:00"), ON_AMPS, presence=False)
        self.assertEqual(result["board_command_expired"], ["101-A"])
        alerts = self.recheck_alerts()
        self.assertEqual({a["recipient_role"] for a in alerts}, {"caretaker", "secretary"})
        self.assertIn("60 דקות", alerts[0]["message"])
        self.assertEqual(alerts[0]["timestamp"], at("10:00"))

        # פעם אחת לכל פקודה
        self.assertEqual(self.reading(at("10:05"), ON_AMPS, presence=False)["board_command_expired"], [])
        self.assertEqual(len(self.recheck_alerts()), len(alerts))

    def test_occupied_room_is_rechecked_when_it_empties(self):
        self.command("101-A", "on")
        self.reading(at("10:00"), ON_AMPS, presence=True)
        self.assertEqual(self.recheck_alerts(), [])
        self.assertEqual(self.reading(at("10:20"), ON_AMPS, presence=False)["board_command_expired"],
                         ["101-A"])

    def test_no_recheck_when_ac_is_off_or_presence_unknown(self):
        self.command("101-A", "on")
        self.reading(at("09:05"), OFF_AMPS, presence=False)  # לא נדלק: הפקודה לא בוצעה עדיין
        with connect(self.path) as conn:
            conn.execute("UPDATE commands SET status = 'verified'")  # לא לבדוק שוב את הפקודה כאן
        self.assertEqual(self.reading(at("10:00"), OFF_AMPS, presence=False)["board_command_expired"], [])
        res = self.client.post("/api/sensors/readings", json={
            "room_id": "101", "timestamp": at("10:05"), "room_temp": 27.0,
            "acs": [{"ac_id": "101-A", "temp_near_ac": 18.0, "current_amps": ON_AMPS}],
        })
        self.assertEqual(res.json()["board_command_expired"], [])

    def test_board_off_is_not_rechecked(self):
        self.reading(at("09:01"), ON_AMPS, presence=False)
        self.command("101-A", "off")
        self.assertEqual(self.reading(at("10:05"), ON_AMPS, presence=False)["board_command_expired"], [])

    def test_new_board_command_gets_its_own_recheck(self):
        self.command("101-A", "on")
        self.reading(at("10:00"), ON_AMPS, presence=False)
        alert = self.recheck_alerts()[0]
        res = self.client.post(f"/api/alerts/{alert['id']}/respond", json={"choice": "keep_on"},
                               headers=self.headers("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        before = len(self.recheck_alerts())
        self.command("101-A", "on")  # 10:00: עוד 60 דקות
        self.assertEqual(self.reading(at("10:30"), ON_AMPS, presence=False)["board_command_expired"], [])
        self.assertEqual(self.reading(at("11:00"), ON_AMPS, presence=False)["board_command_expired"],
                         ["101-A"])
        self.assertGreater(len(self.recheck_alerts()), before)

    def test_no_recheck_during_lesson_br06_handles_the_room(self):
        with connect(self.path) as conn:
            conn.execute("INSERT INTO lessons (room_id, date, start_time, end_time, subject) "
                         "VALUES ('101', '2026-12-17', '09:00', '11:00', 'חשבון')")
        self.command("101-A", "on")
        result = self.reading(at("10:00"), ON_AMPS, presence=False)
        self.assertEqual(result["board_command_expired"], [])
        self.assertEqual(result["empty_room"], [])  # BR-06 סופר מסוף התוקף, 10:00
        result = self.reading(at("10:05"), ON_AMPS, presence=False)
        self.assertEqual(result["board_command_expired"], [])
        self.assertEqual(result["empty_room"], [["alert", "101"]])
        self.assertIn("בזמן שיעור", self.recheck_alerts("empty_room")[0]["message"])
        self.assertEqual(self.recheck_alerts(), [])

    def test_recheck_alert_has_buttons_but_no_countdown(self):
        """המערכת לא מכבה לבד אחרי הבדיקה מחדש, ולכן המסך לא מציג ספירה לאחור."""
        self.command("101-A", "on")
        self.reading(at("10:00"), ON_AMPS, presence=False)
        for username in ("caretaker", "secretary_d"):
            alerts = self.client.get("/api/alerts", headers=self.headers(username)).json()
            alert = next(a for a in alerts if a["type"] == "board_command_expired")
            self.assertTrue(alert["needs_response"])
            self.assertIsNone(alert["countdown_minutes"])

        res = self.client.post(f"/api/alerts/{alert['id']}/respond", json={"choice": "turn_off"},
                               headers=self.headers("secretary_d"))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["turned_off"], ["101-A"])
        self.assertFalse(res.json()["alert"]["needs_response"])
        with connect(self.path) as conn:
            last = conn.execute("SELECT action, source, rule_code FROM decisions WHERE ac_id = '101-A' "
                                "ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(tuple(last), ("off", "dashboard", "BR-11"))
        self.assertTrue(self.may_act("101-A", "10:05"))  # "לכבות עכשיו" בלי תוקף

    def test_recheck_function_directly(self):
        self.command("101-A", "on")
        self.reading(at("10:10"), ON_AMPS, presence=False)
        with connect(self.path) as conn:
            self.assertEqual(recheck_expired(conn, "101", at("10:10")), [])  # כבר נבדק בקריאה


if __name__ == "__main__":
    unittest.main()
