"""כמה המערכת חסכה היום, והספק משוער (אישיו #116). מתיקיית backend:
    python -m unittest tests.test_saved_today -v
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from db.database import connect
from db.seed import seed
from decision_log import record_decision
from saved_today import ac_powers, saved_hours_today, saved_value

PRICE = 0.64
DAY = "2026-01-05"


class SavedTodayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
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

    # ---------- עזרים ----------

    def now(self, hhmm, day=DAY):
        """השעה של המערכת = הקריאה האחרונה של החיישנים."""
        with connect(self.path) as conn:
            conn.execute("INSERT INTO sensor_readings (timestamp, room_id, presence) VALUES (?, '310', 0)",
                         (f"{day}T{hhmm}:00",))

    def decide(self, hhmm, action, source="auto", rule="BR-06", ac_id="101-A", day=DAY, would_do=False):
        with connect(self.path) as conn:
            if action == "on" or would_do:
                conn.execute("UPDATE acs SET is_on = 0 WHERE id = ?", (ac_id,))
            else:
                conn.execute("UPDATE acs SET is_on = 1 WHERE id = ?", (ac_id,))
            record_decision(conn, ac_id, action, "בדיקה", source, rule_code=rule,
                            timestamp=f"{day}T{hhmm}:00", would_do=would_do)

    def hours(self, ac_id="101-A"):
        with connect(self.path) as conn:
            return round(saved_hours_today(conn).get(ac_id, 0), 2)

    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def floors(self, username="caretaker"):
        return self.client.get("/api/floors", headers=self.login(username)).json()

    # ---------- הזמן שנחסך ----------

    def test_off_until_turned_on_again(self):
        self.decide("10:00", "off", rule="BR-06")
        self.decide("10:30", "on", rule="BR-07")
        self.now("11:00")
        self.assertEqual(self.hours(), 0.5)

    def test_still_off_counts_until_now(self):
        self.decide("10:00", "off", rule="BR-08")
        self.now("11:15")
        self.assertEqual(self.hours(), 1.25)

    def test_any_on_ends_it(self):
        """גם הדלקה בשלט מסיימת את החיסכון."""
        self.decide("10:00", "off", rule="BR-09")
        self.decide("10:20", "on", source="remote", rule=None)
        self.now("12:00")
        self.assertEqual(self.hours(), round(20 / 60, 2))

    def test_stops_at_closing_time(self):
        self.decide("21:00", "off", rule="BR-13")
        self.now("23:30")
        self.assertEqual(self.hours(), 1)  # עד 22:00

    def test_night_shutdown_counts_from_midnight_to_six(self):
        # כיבוי הלילה נרשם כ-system
        self.decide("22:00", "off", source="system", rule="BR-12", day="2026-01-04")
        self.decide("22:00", "relay_off", source="system", rule="BR-12", day="2026-01-04")
        self.now("07:00")
        self.assertEqual(self.hours(), 6)  # רק היום: 00:00 עד 06:00

    def test_auto_restart_turned_off_in_the_morning(self):
        """מזגן שנדלק מעצמו ב-06:00 ונכבה: נספר עד שנדלק שוב, ולא עד מחר בבוקר."""
        self.decide("06:05", "off", source="system", rule="BR-12")
        self.decide("07:45", "on", rule="BR-01")
        self.now("09:00")
        self.assertEqual(self.hours(), round(100 / 60, 2))

    def test_night_shutdown_tonight_until_now(self):
        self.decide("22:00", "off", source="system", rule="BR-12")
        self.now("23:00")
        self.assertEqual(self.hours(), 1)

    def test_not_a_saving_of_the_system(self):
        self.decide("10:00", "off", source="remote", rule=None)
        self.decide("10:00", "off", source="dashboard", rule=None, ac_id="102-A")
        self.decide("10:00", "off", rule="BR-14", ac_id="103-A")        # בגלל תקלה
        self.decide("10:00", "off", source="system", rule=None, ac_id="104-A")
        self.now("11:00")
        with connect(self.path) as conn:
            self.assertEqual(saved_hours_today(conn), {})

    def test_monitoring_only_counts_what_would_be_saved(self):
        self.decide("10:00", "off", rule="BR-06", would_do=True)
        self.now("11:00")
        self.assertEqual(self.hours(), 0)
        with connect(self.path) as conn:
            conn.execute("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.assertEqual(self.hours(), 1)

    def test_yesterday_daytime_does_not_count(self):
        self.decide("10:00", "off", rule="BR-06", day="2026-01-04")
        self.now("09:00")
        self.assertEqual(self.hours(), 0)  # נעצר ב-22:00 אתמול

    # ---------- הספק משוער ----------

    def test_estimated_power_for_ac_without_power(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET power_kw = NULL WHERE id = '101-A'")
            powers = ac_powers(conn)
        self.assertEqual(powers["101-A"], (2.5, True))
        self.assertEqual(powers["401-A"], (3.5, False))
        value = saved_value({"101-A": 2, "401-A": 1}, powers, PRICE)
        self.assertEqual(value, {"hours": 3, "kwh": 8.5, "ils": round(8.5 * PRICE, 2), "acs_estimated": 1})

    def test_estimated_power_setting_can_change(self):
        res = self.client.put("/api/settings/default_power_kw", json={"value": 1}, headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET power_kw = NULL WHERE id = '101-A'")
            self.assertEqual(ac_powers(conn)["101-A"], (1.0, True))
        bad = self.client.put("/api/settings/default_power_kw", json={"value": -1}, headers=self.login("caretaker"))
        self.assertEqual(bad.status_code, 400)

    def test_entering_the_real_power_replaces_the_estimate(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET power_kw = NULL WHERE id = '101-A'")
            tag = conn.execute("SELECT tag FROM acs WHERE id = '101-A'").fetchone()["tag"]
        # מכרטיס המזגן (#35)
        res = self.client.put(f"/api/acs/{tag}", json={"power_kw": 1}, headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        with connect(self.path) as conn:
            self.assertEqual(ac_powers(conn)["101-A"], (1.0, False))

    # ---------- מפת הקומות ----------

    def test_floors_show_saved_today(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET power_kw = NULL WHERE id = '101-A'")
        self.decide("10:00", "off", rule="BR-06")                    # קומה 1, הספק משוער 2.5
        self.decide("10:00", "off", rule="BR-06", ac_id="401-A")     # קומה 4, 3.5
        self.now("12:00")
        f1, f4 = self.floors()[0], self.floors()[3]
        self.assertEqual(f1["saved_today"], {"hours": 2, "kwh": 5, "ils": round(5 * PRICE, 2), "acs_estimated": 1})
        self.assertEqual(f4["saved_today"]["kwh"], 7)
        self.assertEqual((f1["default_power_kw"], f1["monitoring"]), (2.5, False))

    def test_secretary_sees_only_her_floor(self):
        self.decide("10:00", "off", rule="BR-06")  # 101: קומה 1
        self.now("12:00")
        floors = self.floors("secretary_h")
        self.assertEqual(sum(f["saved_today"]["hours"] for f in floors), 0)


if __name__ == "__main__":
    unittest.main()
