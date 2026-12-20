import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from db.database import connect
from db.seed import seed
from tests.clock import use_system_clock

DAY = "2026-12-17"
ROOM = "201"
ON_AMPS = 9.5
OFF_AMPS = 0.05


class TestEmptyRoom(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.addCleanup(use_system_clock(self.path, default="2026-12-17T23:59:00"))  # tests/clock.py
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append((payload["ac_id"], payload["action"])) or True
        with connect(self.path) as conn:
            conn.execute("DELETE FROM lessons WHERE room_id = ?", (ROOM,))
            conn.execute("INSERT INTO lessons (room_id, date, start_time, end_time, subject) "
                         "VALUES (?, ?, '11:30', '13:00', 'הלכה')", (ROOM, DAY))
        from main import app
        self.client = TestClient(app)
        self.a_on = True
        self.b_on = False

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def reading(self, hhmm, presence, a_on=None):
        if a_on is not None:
            self.a_on = a_on
        amps = ON_AMPS if self.a_on else OFF_AMPS
        ac_b = {"ac_id": f"{ROOM}-B", "temp_near_ac": 23.0}
        if self.b_on:
            ac_b.update(temp_near_ac=16.0, current_amps=ON_AMPS)
        res = self.client.post("/api/sensors/readings", json={
            "room_id": ROOM, "timestamp": f"{DAY}T{hhmm}:00", "presence": presence, "room_temp": 23.0,
            "acs": [
                {"ac_id": f"{ROOM}-A", "temp_near_ac": 16.0 if self.a_on else 23.0, "current_amps": amps},
                ac_b,
            ],
        })
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["empty_room"]

    def walk(self, start, end, presence, step=5):
        h, m = map(int, start.split(":"))
        eh, em = map(int, end.split(":"))
        results = {}
        while (h, m) <= (eh, em):
            hhmm = f"{h:02d}:{m:02d}"
            results[hhmm] = self.reading(hhmm, presence)
            m += step
            h, m = h + m // 60, m % 60
        return results

    def alerts(self):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT timestamp, outcome, recipient_role FROM alerts WHERE type = 'empty_room' ORDER BY id")]

    def last_decision(self, ac_id):
        with connect(self.path) as conn:
            return dict(conn.execute("SELECT action, source, rule_code FROM decisions WHERE ac_id = ? "
                                     "ORDER BY id DESC LIMIT 1", (ac_id,)).fetchone())

    def test_done_criteria(self):
        self.walk("11:45", "11:55", True)
        results = self.walk("12:00", "12:15", False)
        self.assertEqual(results["12:00"], [])
        self.assertEqual(results["12:05"], [["alert", ROOM]])
        self.assertEqual(results["12:10"], [])
        self.assertEqual(results["12:15"], [["off", f"{ROOM}-A"]])
        self.assertEqual(self.reading("12:20", False, a_on=False), [])
        self.assertEqual(self.sent, [(f"{ROOM}-A", "off")])
        alert_times = {a["timestamp"][11:16] for a in self.alerts()}
        self.assertEqual(alert_times, {"12:05"})
        self.assertEqual({a["recipient_role"] for a in self.alerts()}, {"caretaker", "secretary"})
        self.assertTrue(all(a["outcome"] == "כובה אוטומטית אחרי 15 דקות" for a in self.alerts()))
        self.assertEqual(self.reading("12:25", True), [["on", f"{ROOM}-A"]])
        self.assertEqual(self.sent[-1], (f"{ROOM}-A", "on"))
        self.assertEqual(self.last_decision(f"{ROOM}-A")["rule_code"], "BR-07")

    def test_remote_off_is_not_turned_back_on(self):
        self.walk("11:45", "11:55", True)
        self.reading("12:00", True, a_on=False)
        self.reading("12:05", True)
        self.assertEqual(self.last_decision(f"{ROOM}-A")["source"], "remote")
        self.walk("12:10", "12:30", False)
        self.assertEqual(self.reading("12:35", True), [])
        self.assertNotIn((f"{ROOM}-A", "on"), self.sent)

    def test_keep_on_lasts_until_end_of_lesson(self):
        self.walk("11:45", "11:55", True)
        self.walk("12:00", "12:05", False)
        headers = self.login("caretaker")
        alert_id = self.client.get("/api/alerts", headers=headers).json()[0]["id"]
        res = self.client.post(f"/api/alerts/{alert_id}/respond", json={"choice": "keep_on"}, headers=headers)
        self.assertEqual(res.status_code, 200, res.text)
        results = self.walk("12:10", "12:55", False)
        self.assertTrue(all(r == [] for r in results.values()), results)
        self.assertEqual(self.sent, [])

    def test_turn_off_now_then_return_turns_back_on(self):
        self.walk("11:45", "11:55", True)
        self.walk("12:00", "12:05", False)
        headers = self.login("caretaker")
        alert_id = self.client.get("/api/alerts", headers=headers).json()[0]["id"]
        self.client.post(f"/api/alerts/{alert_id}/respond", json={"choice": "turn_off"}, headers=headers)
        self.assertEqual(self.sent, [(f"{ROOM}-A", "off")])
        self.reading("12:10", False, a_on=False)
        self.assertEqual(self.reading("12:15", False), [])
        self.assertEqual(self.reading("12:20", True), [["on", f"{ROOM}-A"]])

    def test_first_15_minutes_of_lesson_are_quiet(self):
        results = self.walk("11:30", "11:45", False)
        self.assertTrue(all(r == [] for r in results.values()), results)
        self.assertEqual(self.reading("11:50", False), [["alert", ROOM]])

    def test_no_lesson_no_action(self):
        results = self.walk("13:05", "13:40", False)
        self.assertTrue(all(r == [] for r in results.values()), results)
        self.assertEqual(self.alerts(), [])

    def test_one_alert_per_emptying(self):
        self.walk("11:45", "11:55", True)
        self.walk("12:00", "12:12", False, step=1)
        self.assertEqual(len({a["timestamp"] for a in self.alerts()}), 1)

    def test_presence_sensor_silent_does_nothing(self):
        self.walk("11:45", "11:55", True)
        results = self.walk("12:00", "12:30", None)
        self.assertTrue(all(r == [] for r in results.values()), results)

    def test_monitoring_only_does_not_turn_off(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.walk("11:45", "11:55", True)
        self.walk("12:00", "12:20", False)
        self.assertEqual(self.sent, [])
        with connect(self.path) as conn:
            row = conn.execute("SELECT would_do FROM decisions WHERE ac_id = ? AND rule_code = 'BR-06'",
                               (f"{ROOM}-A",)).fetchone()
        self.assertEqual(row["would_do"], 1)

    def test_rule_turned_off(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-06'")
        self.walk("11:45", "11:55", True)
        results = self.walk("12:00", "12:20", False)
        self.assertTrue(all(r == [] for r in results.values()), results)

    # פקודה מהלוח בתוקף (BR-11, אישיו #40)

    def board(self, ac_id, action):
        res = self.client.post(f"/api/acs/{ac_id}/command", json={"action": action},
                               headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        self.sent.clear()

    def test_board_on_is_not_touched_until_it_expires(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE lessons SET end_time = '14:00' WHERE room_id = ?", (ROOM,))
        self.walk("11:45", "11:55", True)
        self.reading("12:00", False)
        self.board(f"{ROOM}-A", "on")  # 12:00: בתוקף עד 13:00
        results = self.walk("12:05", "12:55", False)
        self.assertTrue(all(r == [] for r in results.values()), results)
        self.assertEqual(self.alerts(), [])
        # התוקף נגמר: BR-06 סופר מ-13:00, לא מ-12:00
        self.assertEqual(self.reading("13:00", False), [])
        self.assertEqual(self.reading("13:05", False), [["alert", ROOM]])
        self.assertEqual(self.reading("13:10", False), [])
        self.assertEqual(self.reading("13:15", False), [["off", f"{ROOM}-A"]])
        self.assertEqual(self.sent, [(f"{ROOM}-A", "off")])

    def test_only_the_other_ac_is_handled(self):
        self.b_on = True
        self.walk("11:45", "11:55", True)
        self.reading("12:00", False)
        self.board(f"{ROOM}-A", "on")
        self.assertEqual(self.reading("12:05", False), [["alert", ROOM]])
        self.assertEqual(self.reading("12:10", False), [])
        self.assertEqual(self.reading("12:15", False), [["off", f"{ROOM}-B"]])
        self.assertEqual(self.sent, [(f"{ROOM}-B", "off")])

    def test_board_command_after_the_alert_stops_the_turn_off(self):
        self.walk("11:45", "11:55", True)
        self.walk("12:00", "12:05", False)
        self.assertEqual(len({a["timestamp"] for a in self.alerts()}), 1)
        self.board(f"{ROOM}-A", "on")  # 12:05: אב הבית רוצה שיישאר דולק
        results = self.walk("12:10", "12:55", False)
        self.assertTrue(all(r == [] for r in results.values()), results)
        self.assertEqual(self.sent, [])

    def test_board_off_is_not_turned_back_on(self):
        self.walk("11:45", "11:55", True)
        self.walk("12:00", "12:15", False)
        self.reading("12:20", False, a_on=False)
        self.board(f"{ROOM}-A", "off")  # 12:20: אב הבית מחליט שנשאר כבוי
        self.assertEqual(self.reading("12:25", True), [])
        self.assertEqual(self.sent, [])

    def test_board_off_that_expires_does_not_restart_the_count(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE lessons SET end_time = '14:00' WHERE room_id = ?", (ROOM,))
        self.b_on = True
        self.walk("11:45", "11:55", True)
        self.reading("12:00", False)
        self.board(f"{ROOM}-A", "off")  # 12:00: בתוקף עד 13:00
        self.reading("12:05", False, a_on=False)
        self.walk("12:10", "12:15", False)
        self.assertEqual(self.sent, [(f"{ROOM}-B", "off")])
        self.b_on = False
        results = self.walk("12:20", "13:20", False)
        self.assertTrue(all(r == [] for r in results.values()), results)  # אין מה לכבות: אין התראה חדשה
        self.assertEqual(len({a["timestamp"] for a in self.alerts()}), 1)

    def test_board_command_without_br11_does_not_protect(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-11'")
        self.walk("11:45", "11:55", True)
        self.reading("12:00", False)
        self.board(f"{ROOM}-A", "on")
        self.assertEqual(self.reading("12:05", False), [["alert", ROOM]])
        self.walk("12:10", "12:15", False)
        self.assertEqual(self.sent, [(f"{ROOM}-A", "off")])

    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}


if __name__ == "__main__":
    unittest.main()
