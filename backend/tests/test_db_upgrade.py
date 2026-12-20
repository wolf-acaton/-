"""עדכון מסד ישן בלי db.seed (db/upgrade.py)."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from db.database import connect
from db.seed import RULES, seed
from db.upgrade import upgrade


class TestDbUpgrade(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sql(self, sql, *params):
        with connect(self.path) as conn:
            return [tuple(r) for r in conn.execute(sql, params)]

    def make_it_old(self):
        """כמו מסד שנבנה לפני כמה משימות: חסרות טבלאות, עמודה, כלל, הגדרה ופרמטר."""
        with connect(self.path) as conn:
            conn.execute("INSERT INTO sensor_readings (timestamp, room_id, presence, temperature) "
                         "VALUES ('2026-12-17T09:00:00', '101', 1, 25)")
            conn.execute("DROP TABLE weather_fetches")
            conn.execute("DROP TABLE weather_forecast")
            conn.execute("ALTER TABLE acs DROP COLUMN on_since")
            conn.execute("DELETE FROM rules WHERE code = 'BR-20b'")
            conn.execute("DELETE FROM settings WHERE key = 'evening_ends'")
            conn.execute("UPDATE rules SET params = '{\"on_at\": 31, \"off_at\": 28}' WHERE code = 'BR-10'")

    def test_new_database_needs_nothing(self):
        self.assertEqual(upgrade(self.path), [])

    def test_old_database_gets_what_is_missing_and_keeps_its_data(self):
        self.make_it_old()
        changes = upgrade(self.path)
        for expected in ("weather_fetches", "weather_forecast", "acs.on_since", "BR-20b", "evening_ends",
                         "BR-10"):
            self.assertTrue(any(expected in c for c in changes), expected)

        tables = {name for (name,) in self.sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue({"weather_fetches", "weather_forecast"} <= tables)
        self.assertIn("on_since", [r[1] for r in self.sql("PRAGMA table_info(acs)")])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM sensor_readings"), [(1,)])  # הנתונים נשארו
        self.assertEqual(self.sql("SELECT COUNT(*) FROM acs"), [(76,)])
        self.assertEqual(self.sql("SELECT value FROM settings WHERE key = 'evening_ends'"), [("07:00",)])
        params = json.loads(self.sql("SELECT params FROM rules WHERE code = 'BR-10'")[0][0])
        default = next(r[3] for r in RULES if r[0] == "BR-10")
        self.assertEqual(params, {**default, "on_at": 31})  # מה שאב הבית שינה נשאר

        self.assertEqual(upgrade(self.path), [])  # פעם שנייה: אין מה לעשות

    def test_the_server_upgrades_on_startup(self):
        self.make_it_old()
        from main import app
        with TestClient(app) as client:
            res = client.post("/api/sensors/readings", json={
                "room_id": "101", "timestamp": "2026-12-17T09:05:00", "presence": True, "room_temp": 25.0,
                "acs": []})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(upgrade(self.path), [])

    def test_evening_rule_moves_from_grade_end_time_to_last_lesson(self):
        with connect(self.path) as conn:
            conn.execute("""UPDATE rules SET params = '{"from": "grade_day_end_time"}', note = 'ישן' """
                         "WHERE code = 'BR-20a'")
        self.assertIn("עודכן כלל BR-20a: from = last_lesson", upgrade(self.path))
        (params, note), = self.sql("SELECT params, note FROM rules WHERE code = 'BR-20a'")
        self.assertEqual(json.loads(params), {"from": "last_lesson"})
        self.assertIn("מערכת השעות", note)
        self.assertEqual(upgrade(self.path), [])

    def test_no_database_file_is_left_alone(self):
        missing = Path(self.tmp) / "none.db"
        self.assertEqual(upgrade(missing), [])
        self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()
