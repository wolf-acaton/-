"""Tests for rooms state, floors and the live WebSocket (issue #12). From the backend folder:
    python -m unittest discover -v
"""

import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient
from starlette.websockets import WebSocketDisconnect

from db.database import connect
from db.seed import seed
from decision_log import record_decision
from room_state import running_by_sensors


def reading(room_id, ts, presence=True, room_temp=26.0, a_amps=9.5, a_temp=18.0, b_temp=26.3):
    return {
        "room_id": room_id, "timestamp": ts, "presence": presence, "room_temp": room_temp,
        "acs": [
            {"ac_id": f"{room_id}-A", "temp_near_ac": a_temp, "current_amps": a_amps},
            {"ac_id": f"{room_id}-B", "temp_near_ac": b_temp},
        ],
    }


class LiveTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        import api.live
        api.live.POLL_SECONDS = 0.2
        api.live.hub.__init__()
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def token(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["token"]

    def headers(self, username):
        return {"Authorization": f"Bearer {self.token(username)}"}

    def send(self, msg):
        res = self.client.post("/api/sensors/readings", json=msg)
        self.assertEqual(res.status_code, 200, res.text)


class TestRunningBySensors(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(running_by_sensors(9.5, None, None))
        self.assertFalse(running_by_sensors(0.05, 15.0, 26.0))   # current wins
        self.assertTrue(running_by_sensors(0.4, 25.5, 26.0))     # on, fan only
        self.assertTrue(running_by_sensors(None, 18.0, 26.0))
        self.assertFalse(running_by_sensors(None, 25.5, 26.0))
        self.assertIsNone(running_by_sensors(None, None, 26.0))


class TestRoomsAPI(LiveTestBase):
    def test_room_state_from_readings(self):
        self.send(reading("101", "2026-12-17T09:00:00"))
        room = self.client.get("/api/rooms/101", headers=self.headers("caretaker")).json()
        self.assertTrue(room["presence"])
        self.assertEqual(room["temperature"], 26.0)
        self.assertFalse(room["sensors_stale"])
        a, b = room["acs"]
        self.assertEqual((a["id"], a["is_main"]), ("101-A", True))
        self.assertTrue(a["running"])
        self.assertFalse(b["running"])
        self.assertEqual(room["acs_running"], 1)
        self.assertTrue(room["can_control"])

    def test_no_readings_yet(self):
        room = self.client.get("/api/rooms/102", headers=self.headers("caretaker")).json()
        self.assertIsNone(room["presence"])
        self.assertTrue(room["sensors_stale"])
        self.assertFalse(room["acs"][0]["running"])  # nothing known: falls back to the log (off)

    def test_log_used_when_no_sensor_answer(self):
        with connect(self.path) as conn:
            record_decision(conn, "102-B", "on", "בדיקה", "auto", timestamp="2026-12-17T09:00:00")
        room = self.client.get("/api/rooms/102", headers=self.headers("caretaker")).json()
        b = [a for a in room["acs"] if a["id"] == "102-B"][0]
        self.assertTrue(b["is_on"])
        self.assertTrue(b["running"])

    def test_filter_by_floor(self):
        rooms = self.client.get("/api/rooms?floor=4", headers=self.headers("caretaker")).json()
        self.assertEqual(len(rooms), 8)
        self.assertTrue(all(r["floor"] == 4 for r in rooms))

    def test_secretary_only_her_floor(self):
        h = self.headers("secretary_d")
        self.assertEqual({r["floor"] for r in self.client.get("/api/rooms", headers=h).json()}, {1})
        self.assertEqual(self.client.get("/api/rooms?floor=2", headers=h).json(), [])
        self.assertEqual(self.client.get("/api/rooms/201", headers=h).status_code, 403)
        self.assertEqual([f["floor"] for f in self.client.get("/api/floors", headers=h).json()], [1])

    def test_floors_summary(self):
        self.send(reading("101", "2026-12-17T09:00:00", presence=False))
        floors = self.client.get("/api/floors", headers=self.headers("management")).json()
        self.assertEqual([f["floor"] for f in floors], [1, 2, 3, 4])
        f1 = floors[0]
        self.assertEqual(f1["rooms"], 10)
        self.assertEqual(f1["acs_running"], 1)
        self.assertEqual(f1["acs_running_in_empty_rooms"], 1)

    def test_login_required(self):
        self.assertEqual(self.client.get("/api/floors").status_code, 401)
        self.assertEqual(self.client.get("/api/rooms?floor=1").status_code, 401)


class TestLiveWebSocket(LiveTestBase):
    def receive_update(self, ws, room_id, timeout=5):
        """Wait for a room_update about room_id. Fails if it takes more than `timeout` seconds."""
        result = {}
        self.seen_rooms = getattr(self, "seen_rooms", set())

        def wait():
            while True:
                msg = ws.receive_json()
                if msg["type"] == "room_update":
                    self.seen_rooms.add(msg["room"]["id"])
                if msg["type"] == "room_update" and msg["room"]["id"] == room_id:
                    result["room"] = msg["room"]
                    return

        t = threading.Thread(target=wait, daemon=True)
        start = time.monotonic()
        t.start()
        t.join(timeout)
        self.assertIn("room", result, f"no update for room {room_id} within {timeout} seconds")
        return result["room"], time.monotonic() - start

    def test_needs_token(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/api/live?token=bad") as ws:
                ws.receive_json()

    def test_snapshot_filtered_by_permissions(self):
        with self.client.websocket_connect(f"/api/live?token={self.token('secretary_h')}") as ws:
            msg = ws.receive_json()
        self.assertEqual(msg["type"], "snapshot")
        self.assertEqual({r["floor"] for r in msg["rooms"]}, {2})

    def test_ac_change_reaches_screen_within_5_seconds(self):
        self.send(reading("101", "2026-12-17T09:00:00"))
        with self.client.websocket_connect(f"/api/live?token={self.token('caretaker')}") as ws:
            snapshot = ws.receive_json()
            self.assertEqual(len(snapshot["rooms"]), 38)
            # someone turns 101-A off with the remote: the next reading shows no current
            self.send(reading("101", "2026-12-17T09:05:00", a_amps=0.05, a_temp=26.2))
            room, seconds = self.receive_update(ws, "101")
        self.assertFalse(room["acs"][0]["running"])
        self.assertLess(seconds, 5)

    def test_decision_change_is_pushed(self):
        with self.client.websocket_connect(f"/api/live?token={self.token('caretaker')}") as ws:
            ws.receive_json()
            with connect(self.path) as conn:
                record_decision(conn, "305-B", "on", "בדיקה", "dashboard", timestamp="2026-12-17T10:00:00")
            room, _ = self.receive_update(ws, "305")
        self.assertTrue([a for a in room["acs"] if a["id"] == "305-B"][0]["is_on"])

    def test_secretary_does_not_get_other_floors(self):
        with self.client.websocket_connect(f"/api/live?token={self.token('secretary_d')}") as ws:
            ws.receive_json()
            self.send(reading("201", "2026-12-17T09:00:00"))   # floor 2: not hers
            self.send(reading("102", "2026-12-17T09:00:00"))   # floor 1: hers
            room, _ = self.receive_update(ws, "102")
        self.assertEqual(room["floor"], 1)
        self.assertNotIn("201", self.seen_rooms)


if __name__ == "__main__":
    unittest.main()
