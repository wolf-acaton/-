import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from alerts import CARETAKER, EMPTY_ROOM, GRADE_SECRETARY, create_alert
from db.database import connect
from db.seed import seed
from tests.clock import use_system_clock


def reading(room_id, ts, a_amps=9.5):
    return {
        "room_id": room_id, "timestamp": ts, "presence": False, "room_temp": 26.0,
        "acs": [
            {"ac_id": f"{room_id}-A", "temp_near_ac": 18.0 if a_amps > 1 else 26.0, "current_amps": a_amps},
            {"ac_id": f"{room_id}-B", "temp_near_ac": 26.0},
        ],
    }


class AlertScreenBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.addCleanup(use_system_clock(self.path, default="2026-12-17T23:59:00"))  # tests/clock.py
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        import api.live
        api.live.POLL_SECONDS = 0.2
        api.live.hub.__init__()
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def token(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return res.json()["token"]

    def headers(self, username):
        return {"Authorization": f"Bearer {self.token(username)}"}

    def empty_room_alert(self, room_id="101", evening=False):
        with connect(self.path) as conn:
            create_alert(conn, EMPTY_ROOM, f"חדר {room_id} ריק 5 דקות, המזגנים ייכבו בעוד 10 דקות",
                         [CARETAKER, GRADE_SECRETARY], room_id=room_id, is_evening=evening or None,
                         timestamp="2026-12-17T12:05:00")

    def my_alerts(self, username):
        return self.client.get("/api/alerts", headers=self.headers(username)).json()

    def respond(self, username, alert_id, choice):
        return self.client.post(f"/api/alerts/{alert_id}/respond", json={"choice": choice},
                                headers=self.headers(username))


class TestRespond(AlertScreenBase):
    def test_empty_room_alert_needs_response(self):
        self.empty_room_alert()
        alert = self.my_alerts("caretaker")[0]
        self.assertTrue(alert["needs_response"])
        self.assertEqual(alert["countdown_minutes"], 10)

    def test_turn_off_now_sends_off_and_writes_outcome(self):
        self.client.post("/api/sensors/readings", json=reading("101", "2026-12-17T12:00:00"))
        self.client.post("/api/sensors/readings", json=reading("101", "2026-12-17T12:05:00"))
        self.empty_room_alert()
        alert_id = self.my_alerts("caretaker")[0]["id"]
        res = self.respond("caretaker", alert_id, "turn_off")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["turned_off"], ["101-A"])
        self.assertIn({"ac_id": "101-A", "action": "off"}, self.sent)
        self.assertTrue(res.json()["alert"]["outcome"].startswith("כובה עכשיו"))
        self.assertTrue(res.json()["alert"]["is_read"])
        self.assertFalse(res.json()["alert"]["needs_response"])
        with connect(self.path) as conn:
            last = conn.execute("SELECT action, source FROM decisions WHERE ac_id = '101-A' "
                                "ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual((last["action"], last["source"]), ("off", "dashboard"))

    def test_turn_off_in_monitoring_mode_says_nothing_was_sent(self):
        self.client.post("/api/sensors/readings", json=reading("101", "2026-12-17T12:00:00"))
        with connect(self.path) as conn:
            conn.execute("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.empty_room_alert()
        res = self.respond("caretaker", self.my_alerts("caretaker")[0]["id"], "turn_off")
        self.assertEqual((res.status_code, res.json()["turned_off"], self.sent), (200, [], []))
        self.assertIn("מעקב בלבד", res.json()["alert"]["outcome"])

    def test_turn_off_that_did_not_reach_the_room_says_so(self):
        commands.transmit = lambda payload, url: False
        self.client.post("/api/sensors/readings", json=reading("101", "2026-12-17T12:00:00"))
        self.empty_room_alert()
        res = self.respond("caretaker", self.my_alerts("caretaker")[0]["id"], "turn_off")
        self.assertEqual(res.json()["turned_off"], [])
        self.assertIn("לא ענה", res.json()["alert"]["outcome"])

    def test_keep_on_sends_nothing(self):
        self.empty_room_alert()
        alert_id = self.my_alerts("caretaker")[0]["id"]
        res = self.respond("caretaker", alert_id, "keep_on")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.sent, [])
        self.assertTrue(res.json()["alert"]["outcome"].startswith("הושאר פועל"))

    def test_outcome_reaches_the_secretary_too(self):
        self.empty_room_alert()
        alert_id = self.my_alerts("caretaker")[0]["id"]
        self.respond("caretaker", alert_id, "keep_on")
        theirs = self.my_alerts("secretary_d")[0]
        self.assertTrue(theirs["outcome"].startswith("הושאר פועל"))
        self.assertFalse(theirs["needs_response"])

    def test_answer_twice_is_rejected(self):
        self.empty_room_alert()
        alert_id = self.my_alerts("caretaker")[0]["id"]
        self.respond("caretaker", alert_id, "keep_on")
        self.assertEqual(self.respond("caretaker", alert_id, "turn_off").status_code, 409)

    def test_bell_count_goes_down(self):
        self.empty_room_alert()
        headers = self.headers("caretaker")
        self.assertEqual(self.client.get("/api/alerts/unread-count", headers=headers).json()["unread"], 1)
        alert_id = self.my_alerts("caretaker")[0]["id"]
        self.respond("caretaker", alert_id, "keep_on")
        self.assertEqual(self.client.get("/api/alerts/unread-count", headers=headers).json()["unread"], 0)

    def test_cannot_answer_someone_elses_alert(self):
        self.empty_room_alert("101")
        caretaker_alert = self.my_alerts("caretaker")[0]["id"]
        self.assertEqual(self.respond("secretary_h", caretaker_alert, "keep_on").status_code, 404)

    def test_only_empty_room_alerts_take_an_answer(self):
        with connect(self.path) as conn:
            create_alert(conn, "fault_suspect", "חשד לתקלה", [CARETAKER], ac_id="101-A",
                         timestamp="2026-12-17T12:06:00")
        alert_id = self.my_alerts("caretaker")[0]["id"]
        self.assertFalse(self.my_alerts("caretaker")[0]["needs_response"])
        self.assertEqual(self.respond("caretaker", alert_id, "turn_off").status_code, 400)

    def test_bad_choice_is_rejected(self):
        self.empty_room_alert()
        alert_id = self.my_alerts("caretaker")[0]["id"]
        self.assertEqual(self.respond("caretaker", alert_id, "explode").status_code, 422)


class TestLivePopup(AlertScreenBase):
    def receive_until(self, ws, kind, seconds=3):
        end = time.time() + seconds
        while time.time() < end:
            msg = ws.receive_json()
            if msg["type"] == kind:
                return msg
        return None

    def test_new_alert_is_pushed_to_the_screen(self):
        with self.client.websocket_connect(f"/api/live?token={self.token('caretaker')}") as ws:
            self.assertEqual(ws.receive_json()["type"], "snapshot")
            self.empty_room_alert()
            msg = self.receive_until(ws, "alert")
        self.assertIsNotNone(msg)
        self.assertEqual(msg["alert"]["type"], EMPTY_ROOM)
        self.assertTrue(msg["alert"]["needs_response"])

    def test_alert_goes_only_to_its_recipients(self):
        with self.client.websocket_connect(f"/api/live?token={self.token('secretary_h')}") as ws:
            ws.receive_json()
            self.empty_room_alert("101")
            with connect(self.path) as conn:
                create_alert(conn, "fault_suspect", "חשד לתקלה בקומה 2", [GRADE_SECRETARY], room_id="201",
                             timestamp="2026-12-17T12:06:00")
            msg = self.receive_until(ws, "alert")
        self.assertEqual(msg["alert"]["room_id"], "201")

    def test_evening_alert_does_not_pop_up(self):
        with self.client.websocket_connect(f"/api/live?token={self.token('caretaker')}") as ws:
            ws.receive_json()
            self.empty_room_alert(evening=True)
            with connect(self.path) as conn:
                create_alert(conn, "fault_suspect", "חשד לתקלה", [CARETAKER], ac_id="102-A",
                             timestamp="2026-12-17T12:06:00")
            msg = self.receive_until(ws, "alert")
        self.assertEqual(msg["alert"]["type"], "fault_suspect")


if __name__ == "__main__":
    unittest.main()
