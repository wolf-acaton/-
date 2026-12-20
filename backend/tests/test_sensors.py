import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from db.database import connect
from db.seed import seed


def message(room_id, timestamp, presence=True, room_temp=26.6, acs=None):
    if acs is None:
        acs = [
            {"ac_id": f"{room_id}-A", "temp_near_ac": 19.4, "current_amps": 9.77},
            {"ac_id": f"{room_id}-B", "temp_near_ac": 27.0},
        ]
    return {
        "controller_id": f"esp32-{room_id}",
        "room_id": room_id,
        "timestamp": timestamp,
        "presence": presence,
        "room_temp": room_temp,
        "acs": acs,
    }


class TestSensorReadings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def send(self, msg):
        return self.client.post("/api/sensors/readings", json=msg)

    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def status(self, username="caretaker"):
        data = self.client.get("/api/sensors/status", headers=self.login(username)).json()
        return {r["room_id"]: r for r in data}

    def test_simulator_message_is_saved(self):
        res = self.send(message("101", "2026-12-17T09:05:00"))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["saved"], 3)
        room = self.rows("SELECT * FROM sensor_readings WHERE room_id='101' AND ac_id IS NULL")
        self.assertEqual(len(room), 1)
        self.assertEqual((room[0]["presence"], room[0]["temperature"]), (1, 26.6))
        ac = self.rows("SELECT * FROM sensor_readings WHERE ac_id='101-A'")[0]
        self.assertEqual((ac["temperature"], ac["current_amps"]), (19.4, 9.77))

    def test_missing_sensor_is_saved_as_null(self):
        msg = message("102", "2026-12-17T09:05:00")
        del msg["presence"]
        self.send(msg)
        room = self.rows("SELECT * FROM sensor_readings WHERE room_id='102' AND ac_id IS NULL")[0]
        self.assertIsNone(room["presence"])
        ac_b = self.rows("SELECT * FROM sensor_readings WHERE ac_id='102-B'")[0]
        self.assertIsNone(ac_b["current_amps"])

    def test_unknown_room_or_ac_is_rejected(self):
        self.assertEqual(self.send(message("999", "2026-12-17T09:05:00")).status_code, 400)
        bad = message("101", "2026-12-17T09:05:00", acs=[{"ac_id": "205-A", "temp_near_ac": 20}])
        self.assertEqual(self.send(bad).status_code, 400)
        self.assertEqual(self.rows("SELECT COUNT(*) n FROM sensor_readings")[0]["n"], 0)

    def test_stopped_controller_is_marked_after_15_minutes(self):
        self.send(message("101", "2026-12-17T09:00:00"))
        self.send(message("102", "2026-12-17T09:05:00"))
        self.send(message("103", "2026-12-17T09:15:00"))
        status = self.status()
        self.assertTrue(status["101"]["is_stale"])
        self.assertEqual(status["101"]["minutes_since"], 15)
        self.assertFalse(status["102"]["is_stale"])
        self.assertFalse(status["103"]["is_stale"])
        self.assertTrue(status["104"]["is_stale"])
        self.assertIsNone(status["104"]["last_reading"])

    def test_controller_that_comes_back_is_not_marked(self):
        self.send(message("101", "2026-12-17T09:00:00"))
        self.send(message("102", "2026-12-17T09:30:00"))
        self.assertTrue(self.status()["101"]["is_stale"])
        self.send(message("101", "2026-12-17T09:30:00"))
        self.assertFalse(self.status()["101"]["is_stale"])

    def test_readings_older_than_a_year_are_deleted(self):
        self.send(message("101", "2025-12-01T09:00:00"))
        self.send(message("101", "2026-12-17T09:00:00"))
        stamps = {r["timestamp"] for r in self.rows("SELECT timestamp FROM sensor_readings")}
        self.assertEqual(stamps, {"2026-12-17T09:00:00"})

    def test_status_respects_permissions(self):
        self.send(message("101", "2026-12-17T09:00:00"))
        status = self.status("secretary_h")
        self.assertTrue(status)
        self.assertTrue(all(room_id.startswith("2") for room_id in status))
        self.assertEqual(self.client.get("/api/sensors/status").status_code, 401)


if __name__ == "__main__":
    unittest.main()
