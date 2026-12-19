"""Tests for the database and the demo data. From the backend folder:
    python -m unittest discover -v
"""

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from db.database import connect
from db.passwords import verify_password
from db.seed import seed


class TestSeed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.path, cls.counts = seed(Path(cls.tmp) / "test.db", data="demo", data="demo", lessons_date="2026-12-17")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def query(self, sql, *params):
        with connect(self.path) as conn:
            return conn.execute(sql, params).fetchall()

    def test_all_tables_exist(self):
        names = {r["name"] for r in self.query("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("grades", "rooms", "acs", "lessons", "users", "sensor_readings", "decisions",
                      "alerts", "faults", "repairs", "cleanings", "rules", "settings"):
            self.assertIn(table, names)

    def test_38_rooms(self):
        self.assertEqual(self.counts["rooms"], 38)
        self.assertEqual(self.query("SELECT COUNT(*) n FROM rooms WHERE is_computer_room=1")[0]["n"], 8)
        for floor in (1, 2, 3):
            n = self.query("SELECT COUNT(*) n FROM rooms WHERE floor=? AND is_computer_room=0", floor)[0]["n"]
            self.assertEqual(n, 10)

    def test_two_acs_per_room_one_main(self):
        rows = self.query("SELECT room_id, COUNT(*) n, SUM(is_main) mains FROM acs GROUP BY room_id")
        self.assertEqual(len(rows), 38)
        for r in rows:
            self.assertEqual((r["n"], r["mains"]), (2, 1), r["room_id"])

    def test_ac_names_match_the_simulator(self):
        ids = {r["id"] for r in self.query("SELECT id FROM acs")}
        self.assertIn("101-A", ids)
        self.assertIn("408-B", ids)

    def test_user_for_every_role(self):
        roles = {r["role"] for r in self.query("SELECT role FROM users")}
        self.assertEqual(roles, {"caretaker", "secretary", "management"})
        for g in self.query("SELECT secretary_id FROM grades"):
            self.assertIsNotNone(g["secretary_id"])

    def test_demo_password(self):
        row = self.query("SELECT password_hash FROM users WHERE username='caretaker'")[0]
        self.assertTrue(verify_password("1234", row["password_hash"]))
        self.assertFalse(verify_password("wrong", row["password_hash"]))

    def test_rules_have_valid_json(self):
        rows = self.query("SELECT code, params FROM rules")
        self.assertGreaterEqual(len(rows), 20)
        for r in rows:
            json.loads(r["params"])
        setpoint = json.loads(self.query("SELECT params FROM rules WHERE code='BR-05'")[0]["params"])
        self.assertEqual(setpoint["cool_setpoint"], 24)

    def test_settings(self):
        keys = {r["key"] for r in self.query("SELECT key FROM settings")}
        self.assertTrue({"closing_time", "kwh_price", "monitoring_only"} <= keys)

    def test_foreign_keys_are_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with connect(self.path) as conn:
                conn.execute("INSERT INTO acs (id, tag, room_id, added_at) VALUES ('999-A', 'x', '999', 'now')")

    def test_sensor_reading_can_be_saved(self):
        with connect(self.path) as conn:
            conn.execute("INSERT INTO sensor_readings (timestamp, room_id, presence, temperature) "
                         "VALUES ('2026-12-17T09:05:00', '101', 1, 26.6)")
            conn.execute("INSERT INTO sensor_readings (timestamp, room_id, ac_id, temperature, current_amps) "
                         "VALUES ('2026-12-17T09:05:00', '101', '101-A', 19.4, 9.77)")
        n = self.query("SELECT COUNT(*) n FROM sensor_readings")[0]["n"]
        self.assertEqual(n, 2)


if __name__ == "__main__":
    unittest.main()
