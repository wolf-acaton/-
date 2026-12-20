"""Tests for the savings report and the live meter (issue #31). From the backend folder:
    python -m unittest tests.test_savings -v
"""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from db.database import connect
from db.seed import seed
from decision_log import record_decision
from savings import _choose_days, savings_report

PRICE = 0.64       # מהנתונים ההתחלתיים
CLASSROOM_KW = 2.5
COMPUTER_KW = 3.5


class SavingsTestBase(unittest.TestCase):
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

    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def period(self, start, end=None):
        with connect(self.path) as conn:
            conn.execute("INSERT INTO monitoring_periods (started_at, ended_at) VALUES (?, ?)", (start, end))

    def readings(self, day, ac_id="101-A", on=(0, 0), present=(0, 0), hours=(0, 24), other_on=None):
        """יום של קריאות כל 5 דקות. on / present / other_on: משעה עד שעה. present=None: החיישן לא שלח."""
        room = ac_id.split("-")[0]
        other = f"{room}-{'B' if ac_id.endswith('A') else 'A'}"
        inside = lambda span, hour: span[0] <= hour < span[1]
        rows = []
        for i in range(hours[0] * 12, hours[1] * 12):
            stamp, hour = (datetime.fromisoformat(day) + timedelta(minutes=5 * i)).isoformat(), i / 12
            rows.append((stamp, room, None, None if present is None else int(inside(present, hour)), 25, None))
            rows.append((stamp, room, ac_id, None, 25, 9 if inside(on, hour) else 0.05))
            if other_on is not None:
                rows.append((stamp, room, other, None, 25, 9 if inside(other_on, hour) else 0.05))
        with connect(self.path) as conn:
            conn.executemany("INSERT INTO sensor_readings (timestamp, room_id, ac_id, presence, temperature, "
                             "current_amps) VALUES (?, ?, ?, ?, ?, ?)", rows)

    def now(self, stamp):
        """השעה של המערכת: הקריאה האחרונה, מחדר שלא משתתף בהשוואה."""
        with connect(self.path) as conn:
            conn.execute("INSERT INTO sensor_readings (timestamp, room_id, presence) VALUES (?, '310', 0)", (stamp,))

    def report(self):
        with connect(self.path) as conn:
            return savings_report(conn)


class TestReport(SavingsTestBase):
    def two_weeks(self, before=(14, 18), after=(14, 15), ac_id="101-A"):
        """מעקב ב-1-2 בינואר, ואחריו 3-4 בינואר."""
        self.period("2026-01-01T00:00:00", "2026-01-03T00:00:00")
        for day in ("2026-01-01", "2026-01-02"):
            self.readings(day, ac_id, on=before)
        for day in ("2026-01-03", "2026-01-04"):
            self.readings(day, ac_id, on=after)
        self.now("2026-01-05T00:00:00")

    def test_saved_hours_and_shekels(self):
        self.two_weeks()
        r = self.report()
        self.assertEqual(r["status"], "ready")
        self.assertEqual(r["baseline"], {"from": "2026-01-01", "to": "2026-01-02", "days": 2, "hours_per_day": 4})
        self.assertEqual(r["current"], {"from": "2026-01-03", "to": "2026-01-04", "days": 2, "hours_per_day": 1})
        # 3 שעות ביום * יומיים = 6 שעות, * 2.5 קילוואט = 15 קוט"ש, * 0.64 = 9.6 ש"ח
        self.assertEqual(r["saved"], {"hours": 6, "kwh": 15, "ils": 9.6, "hours_per_day": 3, "percent": 75})
        self.assertEqual((r["acs_compared"], r["acs_total"], r["acs_without_power"]), (1, 76, 0))

    def test_each_ac_uses_its_own_power(self):
        self.two_weeks(ac_id="401-A")
        self.assertEqual(self.report()["saved"]["kwh"], 6 * COMPUTER_KW)

    def test_price_comes_from_the_settings(self):
        self.two_weeks()
        self.client.put("/api/settings/kwh_price", json={"value": 1}, headers=self.login("caretaker"))
        self.assertEqual(self.report()["saved"]["ils"], 15)

    def test_more_waste_is_reported_as_negative(self):
        self.two_weeks(before=(14, 15), after=(14, 18))
        saved = self.report()["saved"]
        self.assertEqual((saved["hours"], saved["ils"], saved["percent"]), (-6, -9.6, -300))

    def test_no_waste_before_has_no_percent(self):
        self.two_weeks(before=(0, 0), after=(0, 0))
        saved = self.report()["saved"]
        self.assertEqual((saved["hours"], saved["percent"]), (0, None))

    def test_ac_without_power_counts_hours_only(self):
        self.two_weeks()
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET power_kw = NULL WHERE id = '101-A'")
        r = self.report()
        self.assertEqual((r["saved"]["hours"], r["saved"]["ils"], r["acs_without_power"]), (6, 0, 1))

    def test_occupied_room_is_not_waste(self):
        self.period("2026-01-01T00:00:00", "2026-01-02T00:00:00")
        self.readings("2026-01-01", on=(8, 16), present=(8, 13))
        self.now("2026-01-02T01:00:00")
        self.assertEqual(self.report()["baseline"]["hours_per_day"], 3)

    def test_partial_days_are_not_compared(self):
        self.period("2026-01-01T10:00:00", "2026-01-03T10:00:00")
        for day in ("2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"):
            self.readings(day, on=(14, 18))
        self.readings("2026-01-05", hours=(0, 12))      # היום, עוד לא נגמר
        r = self.report()
        self.assertEqual((r["baseline"]["from"], r["baseline"]["days"]), ("2026-01-02", 1))
        self.assertEqual((r["current"]["from"], r["current"]["days"]), ("2026-01-04", 1))
        self.assertEqual(r["saved"]["hours"], 0)

    def test_day_with_missing_sensor_data_is_not_a_saving(self):
        self.period("2026-01-01T00:00:00", "2026-01-02T00:00:00")
        self.readings("2026-01-01", on=(14, 18))
        self.readings("2026-01-02", on=(14, 18), hours=(0, 14))   # החיישן נפל לפני הבזבוז
        self.readings("2026-01-03", on=(14, 18), present=None)    # חיישן הנוכחות לא שלח
        self.now("2026-01-04T00:00:00")
        r = self.report()
        self.assertEqual((r["status"], r["saved"]), ("waiting", None))
        self.assertEqual(r["baseline"]["hours_per_day"], 4)

    def test_one_reading_lasts_at_most_15_minutes(self):
        self.period("2026-01-01T00:00:00", "2026-01-02T00:00:00")
        self.readings("2026-01-01", on=(0, 24), hours=(0, 10))
        self.readings("2026-01-01", on=(0, 24), hours=(11, 24))
        self.now("2026-01-02T00:00:00")
        # הקריאה של 09:55 תקפה עד 10:10, ולכן חסרות 50 דקות
        self.assertEqual(self.report()["baseline"]["hours_per_day"], round(24 - 50 / 60, 2))

    def test_compares_the_last_week_of_each_side(self):
        self.period("2026-01-01T00:00:00", "2026-01-11T00:00:00")
        with connect(self.path) as conn:
            before, after, active = _choose_days(conn, datetime(2026, 1, 21, 12))
        self.assertEqual((str(before[0]), str(before[-1]), len(before)), ("2026-01-04", "2026-01-10", 7))
        self.assertEqual((str(after[0]), str(after[-1]), len(after)), ("2026-01-14", "2026-01-20", 7))
        self.assertFalse(active)

    def test_short_monitoring_by_mistake_keeps_the_baseline(self):
        self.two_weeks()
        self.period("2026-01-04T09:00:00", "2026-01-04T09:05:00")
        r = self.report()
        self.assertEqual(r["baseline"]["from"], "2026-01-01")
        self.assertEqual((r["current"]["from"], r["current"]["to"]), ("2026-01-03", "2026-01-03"))

    def test_statuses_before_there_is_a_result(self):
        r = self.report()
        self.assertEqual((r["status"], r["baseline"], r["saved"], r["one_ac"]), ("no_baseline", None, None, None))
        self.period("2026-01-01T00:00:00")
        self.readings("2026-01-01", on=(14, 18))
        self.now("2026-01-02T01:00:00")
        r = self.report()
        self.assertEqual((r["status"], r["baseline"]["hours_per_day"], r["saved"]), ("monitoring", 4, None))
        with connect(self.path) as conn:
            conn.execute("UPDATE monitoring_periods SET ended_at = '2026-01-02T01:00:00'")
        self.assertEqual(self.report()["status"], "waiting")


class TestOneAc(SavingsTestBase):
    def setUp(self):
        super().setUp()
        self.period("2026-01-01T00:00:00", "2026-01-02T00:00:00")
        self.readings("2026-01-01", "101-B", present=(8, 13), other_on=(8, 13))
        # הראשי פועל 8-14, השני כבוי מ-9, ויש בנות עד 13
        self.readings("2026-01-02", "101-B", on=(8, 9), present=(8, 13), other_on=(8, 14))
        self.now("2026-01-03T00:00:00")

    def off(self, rule="BR-09", **more):
        with connect(self.path) as conn:
            record_decision(conn, "101-B", "off", "מספיק מזגן אחד", "auto", rule, timestamp="2026-01-02T09:00:00", **more)

    def test_separate_line(self):
        self.off()
        r = self.report()
        # 9 עד 13 = 4 שעות * 2.5 * 0.64
        self.assertEqual(r["one_ac"], {"hours": 4, "kwh": 10, "ils": 6.4})
        self.assertEqual(r["saved"]["hours"], -1)     # השעה של הראשי בחדר ריק לא מתערבבת

    def test_only_a_real_shutdown_by_the_rule_counts(self):
        self.off(rule="BR-06")
        self.off(would_do=True)
        self.assertEqual(self.report()["one_ac"], {"hours": 0, "kwh": 0, "ils": 0})

    def test_stops_at_the_next_action(self):
        self.off()
        with connect(self.path) as conn:
            record_decision(conn, "101-B", "off", "כיבוי", "dashboard", timestamp="2026-01-02T11:00:00")
        self.assertEqual(self.report()["one_ac"]["hours"], 2)


class TestApi(SavingsTestBase):
    def test_caretaker_and_management_only(self):
        for username, status in (("caretaker", 200), ("management", 200), ("secretary_d", 403)):
            self.assertEqual(self.client.get("/api/savings", headers=self.login(username)).status_code, status, username)
        self.assertEqual(self.client.get("/api/savings").status_code, 401)

    def test_setting_records_the_monitoring_period(self):
        headers = self.login("caretaker")
        put = lambda value: self.client.put("/api/settings/monitoring_only", json={"value": value}, headers=headers)
        self.now("2026-01-01T08:00:00")
        put(False)
        put(True)
        self.now("2026-01-02T08:00:00")
        put(True)            # כבר פעיל: לא נפתחת תקופה שנייה
        self.now("2026-01-08T08:00:00")
        put(False)
        put("yes")           # ערך לא תקין
        with connect(self.path) as conn:
            rows = [tuple(r) for r in conn.execute("SELECT started_at, ended_at FROM monitoring_periods")]
        self.assertEqual(rows, [("2026-01-01T08:00:00", "2026-01-08T08:00:00")])

    def test_live_meter_goes_up_and_down(self):
        headers = {name: self.login(name) for name in ("caretaker", "secretary_h")}

        def cost(username="caretaker"):
            floors = self.client.get("/api/floors", headers=headers[username]).json()
            return round(sum(f["empty_rooms_cost_per_hour"] for f in floors), 2)

        self.assertEqual(cost(), 0)
        self.readings("2026-01-01", on=(0, 24), hours=(8, 9), other_on=(0, 24))
        self.assertEqual(cost(), round(2 * CLASSROOM_KW * PRICE, 2))          # שני מזגנים בחדר ריק
        self.assertEqual(cost("secretary_h"), 0)                             # חדר 101 לא בשנתון שלה
        self.readings("2026-01-01", "401-A", on=(0, 24), hours=(8, 9))
        self.assertEqual(cost(), round((2 * CLASSROOM_KW + COMPUTER_KW) * PRICE, 2))
        self.readings("2026-01-01", on=(0, 24), present=(0, 24), hours=(9, 10), other_on=(0, 24))
        self.readings("2026-01-01", "401-A", on=(0, 24), hours=(9, 10))
        self.assertEqual(cost(), round(COMPUTER_KW * PRICE, 2))               # נכנסו בנות ל-101
        self.readings("2026-01-01", "401-A", hours=(10, 11))
        self.assertEqual(cost(), 0)                                          # כיבוי

    def test_live_meter_skips_rooms_without_fresh_data_and_counts_missing_power(self):
        headers = self.login("caretaker")
        floors = lambda: self.client.get("/api/floors", headers=headers).json()
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET power_kw = NULL WHERE id = '102-A'")
        self.readings("2026-01-01", on=(0, 24), hours=(8, 9))                # 101-A, החיישנים הפסיקו ב-09:00
        self.readings("2026-01-01", "102-A", on=(0, 24), hours=(8, 9))
        self.readings("2026-01-01", "401-A", on=(0, 24), hours=(9, 10))      # רק חדר 401 עדיין שולח
        f1, f4 = floors()[0], floors()[3]
        self.assertEqual((f1["acs_running_in_empty_rooms"], f1["empty_rooms_cost_per_hour"]), (0, 0))
        self.assertEqual(round(f4["empty_rooms_cost_per_hour"], 2), round(COMPUTER_KW * PRICE, 2))
        self.readings("2026-01-01", "102-A", on=(0, 24), hours=(9, 10))
        f1 = floors()[0]
        self.assertEqual((f1["acs_running_in_empty_rooms"], f1["empty_rooms_acs_without_power"]), (1, 1))
        self.assertEqual(f1["empty_rooms_cost_per_hour"], 0)


if __name__ == "__main__":
    unittest.main()
