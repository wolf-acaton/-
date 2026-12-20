"""בדיקות למסך החדר (אישיו #24): פקודה מהלוח, שיעורי היום ומצב החשמל."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from db.database import connect
from db.seed import seed

# 101-A עם ממסר ומד זרם, 101-B בלי. חדר 101 של שנתון ד׳, 201 של שנתון ה׳.
WITH_RELAY, NO_RELAY = "101-A", "101-B"


class TestRoomPage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def headers(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def get(self, username, path):
        return self.client.get(path, headers=self.headers(username))

    def command(self, username, ac_id, action):
        return self.client.post(f"/api/acs/{ac_id}/command", json={"action": action},
                                headers=self.headers(username))

    def reading(self, timestamp, amps):
        res = self.client.post("/api/sensors/readings", json={
            "room_id": "101", "timestamp": timestamp, "presence": True, "room_temp": 27.0,
            "acs": [{"ac_id": WITH_RELAY, "temp_near_ac": 27.0, "current_amps": amps}],
        })
        self.assertEqual(res.status_code, 200, res.text)

    def power(self):
        acs = self.get("caretaker", "/api/rooms/101").json()["acs"]
        return {ac["id"]: ac["power_connected"] for ac in acs}

    # פקודה מהלוח

    def test_command_is_sent_and_logged(self):
        res = self.command("caretaker", WITH_RELAY, "on")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertFalse(res.json()["monitoring_only"])
        self.assertEqual(self.sent, [{"ac_id": WITH_RELAY, "action": "on"}])
        row = self.get("caretaker", "/api/decisions?room_id=101").json()[0]
        self.assertEqual((row["ac_id"], row["action"], row["source_text"]),
                         (WITH_RELAY, "on", "פקודה מהלוח"))
        self.assertEqual(row["reason"], f"פקודה ידנית מהלוח – {row['user_name']}")

    def test_secretary_controls_only_her_grade(self):
        self.assertEqual(self.command("secretary_d", "101-A", "on").status_code, 200)
        self.assertEqual(self.command("secretary_d", "201-A", "on").status_code, 403)
        self.assertEqual(len(self.sent), 1)

    def test_management_cannot_control(self):
        self.assertEqual(self.command("management", WITH_RELAY, "off").status_code, 403)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.get("management", "/api/decisions?room_id=101").json(), [])

    def test_login_required(self):
        res = self.client.post(f"/api/acs/{WITH_RELAY}/command", json={"action": "on"})
        self.assertEqual(res.status_code, 401)
        self.assertEqual(self.client.get("/api/rooms/101/lessons").status_code, 401)

    def test_impossible_commands(self):
        res = self.command("caretaker", NO_RELAY, "relay_off")
        self.assertEqual(res.status_code, 400)
        self.assertIn("ממסר", res.json()["detail"])
        self.assertEqual(self.command("caretaker", WITH_RELAY, "explode").status_code, 400)
        self.assertEqual(self.command("caretaker", "999-A", "on").status_code, 404)
        self.assertEqual(self.sent, [])

    def test_monitoring_only_is_logged_and_not_sent(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        res = self.command("caretaker", WITH_RELAY, "relay_off")
        self.assertTrue(res.json()["monitoring_only"])
        self.assertEqual(self.sent, [])
        self.assertTrue(self.get("caretaker", "/api/decisions?room_id=101").json()[0]["would_do"])
        self.assertTrue(self.power()[WITH_RELAY])

    # מצב החשמל

    def test_power_follows_relay_commands(self):
        self.assertEqual(self.power(), {WITH_RELAY: True, NO_RELAY: None})
        self.command("caretaker", WITH_RELAY, "relay_off")
        self.assertFalse(self.power()[WITH_RELAY])
        self.command("caretaker", WITH_RELAY, "on")  # פקודת IR לא מחזירה את החשמל
        self.assertFalse(self.power()[WITH_RELAY])
        self.command("caretaker", WITH_RELAY, "relay_on")
        self.assertTrue(self.power()[WITH_RELAY])

    def test_failed_disconnect_means_still_connected(self):
        self.reading("2026-12-17T09:00:00", 9.8)
        self.command("caretaker", WITH_RELAY, "relay_off")
        self.assertFalse(self.power()[WITH_RELAY])  # הקריאה מלפני הניתוק לא קובעת
        for minute in ("05", "10"):  # המזגן ממשיך לעבוד: ניסיון חוזר ואז כישלון
            self.reading(f"2026-12-17T09:{minute}:00", 9.8)
        self.reading("2026-12-17T09:15:00", 0.05)
        self.assertTrue(self.power()[WITH_RELAY])

    # שיעורי היום

    def test_lessons_of_today_sorted_with_cancelled(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE lessons SET is_cancelled = 1 WHERE id = "
                         "(SELECT id FROM lessons WHERE room_id = '101' ORDER BY start_time LIMIT 1)")
            conn.execute("INSERT INTO lessons (room_id, date, start_time, end_time, subject) "
                         "VALUES ('101', '2000-01-01', '08:00', '09:00', 'ישן')")
        lessons = self.get("secretary_d", "/api/rooms/101/lessons").json()
        starts = [lesson["start_time"] for lesson in lessons]
        self.assertTrue(starts)
        self.assertEqual(starts, sorted(starts))
        self.assertEqual([lesson["is_cancelled"] for lesson in lessons],
                         [True] + [False] * (len(lessons) - 1))
        self.assertNotIn("ישן", [lesson["subject"] for lesson in lessons])

    def test_lessons_permissions(self):
        self.assertEqual(self.get("secretary_d", "/api/rooms/201/lessons").status_code, 403)
        self.assertEqual(self.get("management", "/api/rooms/201/lessons").status_code, 200)
        self.assertEqual(self.get("caretaker", "/api/rooms/999/lessons").status_code, 404)


if __name__ == "__main__":
    unittest.main()
