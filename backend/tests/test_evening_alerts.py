import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from alerts import CARETAKER, GRADE_SECRETARY, create_alert, is_evening_for_room, set_outcome
from db.database import connect
from db.seed import seed
from tests.clock import use_system_clock

DAY = "2026-12-17"


class TestEveningAlerts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.addCleanup(use_system_clock(self.path, default="2026-12-17T23:59:00"))  # tests/clock.py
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

    def evening(self, room_id, hhmm):
        with connect(self.path) as conn:
            room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
            return is_evening_for_room(conn, room, f"{DAY}T{hhmm}:00")

    def alert(self, room_id, hhmm, targets=(CARETAKER, GRADE_SECRETARY)):
        with connect(self.path) as conn:
            return create_alert(conn, "empty_room", f"חדר {room_id} ריק", list(targets),
                                room_id=room_id, timestamp=f"{DAY}T{hhmm}:00")

    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def computer_room(self):
        with connect(self.path) as conn:
            return conn.execute("SELECT id FROM rooms WHERE grade_id IS NULL LIMIT 1").fetchone()["id"]

    def test_school_hours_are_not_evening(self):
        self.assertFalse(self.evening("201", "12:00"))

    def last_lesson(self, room_id=None):
        with connect(self.path) as conn:
            sql = "SELECT MAX(end_time) AS t FROM lessons WHERE date = ? AND is_cancelled = 0"
            args = (DAY,)
            if room_id:
                sql += " AND room_id = ?"
                args += (room_id,)
            return conn.execute(sql, args).fetchone()["t"][:5]

    def minute_before(self, hhmm):
        h, m = map(int, hhmm.split(":"))
        total = h * 60 + m - 1
        return f"{total // 60:02d}:{total % 60:02d}"

    def test_evening_starts_after_the_last_lesson_in_the_room(self):
        end = self.last_lesson("201")
        self.assertFalse(self.evening("201", self.minute_before(end)))
        self.assertTrue(self.evening("201", end))

    def test_each_room_has_its_own_evening(self):
        early, late = self.last_lesson("101"), self.last_lesson("301")
        self.assertLess(early, late)
        self.assertTrue(self.evening("101", early))
        self.assertFalse(self.evening("301", early))

    def test_cancelled_last_lesson_ends_the_day_earlier(self):
        end = self.last_lesson("201")
        with connect(self.path) as conn:
            conn.execute("UPDATE lessons SET is_cancelled = 1 WHERE room_id = '201' AND date = ? AND end_time LIKE ?",
                         (DAY, end + "%"))
        new_end = self.last_lesson("201")
        self.assertLess(new_end, end)
        self.assertTrue(self.evening("201", new_end))

    def test_early_morning_is_still_evening(self):
        self.assertTrue(self.evening("201", "03:00"))
        self.assertTrue(self.evening("201", "06:59"))
        self.assertFalse(self.evening("201", "07:00"))

    def test_room_without_lessons_uses_the_last_lesson_in_the_seminary(self):
        room_id = self.computer_room()
        with connect(self.path) as conn:
            conn.execute("DELETE FROM lessons WHERE room_id = ?", (room_id,))
        end = self.last_lesson()
        self.assertFalse(self.evening(room_id, self.minute_before(end)))
        self.assertTrue(self.evening(room_id, end))

    def test_day_without_lessons_is_evening_only_early_morning(self):
        with connect(self.path) as conn:
            room = conn.execute("SELECT * FROM rooms WHERE id = '201'").fetchone()
            self.assertTrue(is_evening_for_room(conn, room, "2026-12-19T05:00:00"))
            self.assertFalse(is_evening_for_room(conn, room, "2026-12-19T20:00:00"))

    def test_rule_turned_off_means_no_evening(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-20a'")
        self.assertFalse(self.evening("201", "20:00"))

    def test_morning_end_can_be_changed(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE settings SET value = '08:00' WHERE key = 'evening_ends'")
        self.assertTrue(self.evening("201", "07:30"))

    def test_create_alert_marks_evening_by_itself(self):
        self.alert("201", "20:00")
        self.alert("201", "12:00")
        with connect(self.path) as conn:
            rows = conn.execute("SELECT timestamp, is_evening FROM alerts ORDER BY id").fetchall()
        flags = {r["timestamp"][11:16]: r["is_evening"] for r in rows}
        self.assertEqual(flags, {"20:00": 1, "12:00": 0})

    def test_explicit_choice_still_wins(self):
        with connect(self.path) as conn:
            create_alert(conn, "demo", "הדגמה", [CARETAKER], room_id="201",
                         timestamp=f"{DAY}T20:00:00", is_evening=False)
            row = conn.execute("SELECT is_evening FROM alerts").fetchone()
        self.assertEqual(row["is_evening"], 0)

    def test_evening_alert_is_seen_next_morning_with_outcome(self):
        ids = self.alert("201", "20:00")
        with connect(self.path) as conn:
            set_outcome(conn, ids, "כובה אוטומטית אחרי 15 דקות")
        for username in ("caretaker", "secretary_h"):
            alerts = self.client.get("/api/alerts", headers=self.login(username)).json()
            evening = [a for a in alerts if a["is_evening"]]
            self.assertEqual(len(evening), 1, username)
            self.assertEqual(evening[0]["outcome"], "כובה אוטומטית אחרי 15 דקות")

    def test_evening_alert_follows_permissions(self):
        self.alert("201", "20:00")
        alerts = self.client.get("/api/alerts", headers=self.login("secretary_d")).json()
        self.assertEqual(alerts, [])


if __name__ == "__main__":
    unittest.main()
