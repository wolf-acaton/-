import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from alerts import AlertError, create_alert, set_outcome
from db.database import connect
from db.seed import seed


class TestAlerts(unittest.TestCase):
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

    def now(self, minutes=0):
        return (datetime.now() + timedelta(minutes=minutes)).isoformat(timespec="seconds")

    def create(self, **kwargs):
        with connect(self.path) as conn:
            return create_alert(conn, **kwargs)

    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def bell(self, username):
        headers = self.login(username)
        count = self.client.get("/api/alerts/unread-count", headers=headers).json()["unread"]
        alerts = self.client.get("/api/alerts", headers=headers).json()
        return count, alerts, headers

    def empty_room_alert(self, room_id="205"):
        return self.create(
            alert_type="empty_room_in_lesson",
            message=f"חדר {room_id} ריק כבר 5 דקות, המזגן פועל",
            targets={"caretaker", "grade_secretary"},
            room_id=room_id,
            timestamp=self.now(),
        )

    def test_alert_goes_to_caretaker_and_the_rooms_secretary_only(self):
        self.empty_room_alert("205")
        self.assertEqual(self.bell("caretaker")[0], 1)
        self.assertEqual(self.bell("secretary_h")[0], 1)
        self.assertEqual(self.bell("secretary_d")[0], 0)
        self.assertEqual(self.bell("management")[0], 0)

    def test_computer_room_alert_goes_only_to_caretaker(self):
        ids = self.empty_room_alert("401")
        self.assertEqual(len(ids), 1)
        self.assertEqual(self.bell("caretaker")[0], 1)
        for username in ("secretary_d", "secretary_h", "secretary_v"):
            self.assertEqual(self.bell(username)[0], 0)

    def test_unread_alert_shows_in_bell_until_read(self):
        self.empty_room_alert("205")
        count, alerts, headers = self.bell("secretary_h")
        self.assertEqual(count, 1)
        self.assertFalse(alerts[0]["is_read"])
        res = self.client.post(f"/api/alerts/{alerts[0]['id']}/read", headers=headers)
        self.assertEqual(res.status_code, 200)
        count, alerts, _ = self.bell("secretary_h")
        self.assertEqual(count, 0)
        self.assertTrue(alerts[0]["is_read"])
        self.assertEqual(self.bell("caretaker")[0], 1)

    def test_cannot_read_someone_elses_alert(self):
        self.empty_room_alert("205")
        alert_id = self.bell("caretaker")[1][0]["id"]
        res = self.client.post(f"/api/alerts/{alert_id}/read", headers=self.login("secretary_d"))
        self.assertEqual(res.status_code, 404)

    def test_outcome_appears_after_the_system_acted(self):
        ids = self.empty_room_alert("205")
        self.assertIsNone(self.bell("caretaker")[1][0]["outcome"])
        with connect(self.path) as conn:
            set_outcome(conn, ids, "אין תגובה. המזגן נכבה אוטומטית אחרי 15 דקות (BR-06)")
        for username in ("caretaker", "secretary_h"):
            alert = self.bell(username)[1][0]
            self.assertIn("נכבה אוטומטית", alert["outcome"])

    def test_old_alerts_are_removed_after_30_days(self):
        self.create(alert_type="cleaning_due", message="מזגן 101-A הגיע לזמן ניקוי",
                    targets={"caretaker"}, ac_id="101-A", timestamp=self.now(-31 * 24 * 60))
        self.create(alert_type="cleaning_due", message="מזגן 102-A הגיע לזמן ניקוי",
                    targets={"caretaker"}, ac_id="102-A", timestamp=self.now())
        with connect(self.path) as conn:
            n = conn.execute("SELECT COUNT(*) n FROM alerts").fetchone()["n"]
        self.assertEqual(n, 1)
        alerts = self.bell("caretaker")[1]
        self.assertEqual([a["ac_id"] for a in alerts], ["102-A"])
        self.assertEqual(alerts[0]["room_id"], "102")

    def test_invalid_alerts_are_rejected(self):
        with self.assertRaises(AlertError):
            self.create(alert_type="x", message="hi", targets={"teachers"}, room_id="101")
        with self.assertRaises(AlertError):
            self.create(alert_type="x", message="  ", targets={"caretaker"}, room_id="101")
        with self.assertRaises(AlertError):
            self.create(alert_type="x", message="hi", targets={"caretaker"}, room_id="999")

    def test_bell_needs_login(self):
        self.assertEqual(self.client.get("/api/alerts").status_code, 401)


if __name__ == "__main__":
    unittest.main()
