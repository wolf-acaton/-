"""דוח התחזוקה (אישיו #48). מתיקיית backend:
    python -m unittest tests.test_maintenance_report -v
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import demo_maintenance
from db.database import connect
from db.seed import seed
from faults import apply_action, create_fault
from maintenance_report import maintenance_report


class MaintenanceReportBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        with connect(self.path) as conn:
            self.caretaker = dict(conn.execute("SELECT * FROM users WHERE role = 'caretaker'").fetchone())

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def report(self):
        with connect(self.path) as conn:
            return maintenance_report(conn)

    def fault(self, ac_id, opened, source="auto", kind="ac", sensor=None):
        with connect(self.path) as conn:
            if source == "auto":
                fid = create_fault(conn, kind, "auto", "חשד", ac_id=ac_id if kind == "ac" else None,
                                   room_id="101" if kind == "sensor" else None, sensor=sensor,
                                   notify=False, timestamp=opened)["id"]
                apply_action(conn, fid, "confirm", user=self.caretaker, notify=False, timestamp=opened)
            else:
                fid = create_fault(conn, "ac", "caretaker", "מטפטף", ac_id=ac_id, user=self.caretaker,
                                   notify=False, timestamp=opened)["id"]
        return fid

    def fix(self, fid, ac_id, fixed_at, cost=300, fail_first=False):
        with connect(self.path) as conn:
            apply_action(conn, fid, "mark_fixed", notify=False, timestamp=fixed_at)
            conn.execute("INSERT INTO repairs (fault_id, ac_id, work_done, cost, date) VALUES (?, ?, 'תיקון', ?, ?)",
                         (fid, ac_id, cost, fixed_at[:10]))
            if fail_first:
                apply_action(conn, fid, "fix_failed", notify=False, timestamp=fixed_at)
                apply_action(conn, fid, "mark_fixed", notify=False, timestamp=fixed_at)
            apply_action(conn, fid, "fix_verified", notify=False, timestamp=fixed_at)

    def cleaning(self, ac_id, day, hours):
        with connect(self.path) as conn:
            conn.execute("INSERT INTO cleanings (ac_id, date, work_hours_at_cleaning) VALUES (?, ?, ?)",
                         (ac_id, day, hours))


class TestMetrics(MaintenanceReportBase):
    def test_empty_database(self):
        report = self.report()
        self.assertEqual(report["faults"]["total"], 0)
        self.assertIsNone(report["faults"]["auto_percent"])
        self.assertEqual(report["repairs"], {"fixed": 0, "avg_hours": None, "first_time": 0,
                                             "first_time_percent": None})
        self.assertEqual(report["by_month"], [])
        self.assertIsNone(report["cleanings"]["on_time_percent"])

    def test_faults_recorded_and_found_by_the_system(self):
        self.fault("101-A", "2026-10-01T09:00:00")
        self.fault("102-A", "2026-10-02T09:00:00")
        self.fault("103-A", "2026-10-03T09:00:00", source="caretaker")
        self.fault(None, "2026-10-04T09:00:00", kind="sensor", sensor="presence")
        faults = self.report()["faults"]
        self.assertEqual((faults["total"], faults["ac"], faults["sensor"], faults["auto"]), (4, 3, 1, 3))
        self.assertEqual(faults["auto_percent"], 75.0)

    def test_average_time_to_repair_and_first_time_fixes(self):
        a = self.fault("101-A", "2026-10-01T09:00:00")
        b = self.fault("102-A", "2026-10-01T09:00:00")
        self.fix(a, "101-A", "2026-10-02T09:00:00")                    # יום אחד
        self.fix(b, "102-A", "2026-10-04T09:00:00", fail_first=True)   # 3 ימים, ונפתחה מחדש
        repairs = self.report()["repairs"]
        self.assertEqual(repairs["fixed"], 2)
        self.assertEqual(repairs["avg_hours"], 48.0)
        self.assertEqual((repairs["first_time"], repairs["first_time_percent"]), (1, 50.0))

    def test_false_alarm_is_not_a_repair(self):
        fid = self.fault("101-A", "2026-10-01T09:00:00")
        with connect(self.path) as conn:
            conn.execute("UPDATE faults SET status = 'suspect' WHERE id = ?", (fid,))
            apply_action(conn, fid, "false_alarm", user=self.caretaker, notify=False,
                         timestamp="2026-10-01T10:00:00")
        report = self.report()
        self.assertEqual(report["faults"]["total"], 1)
        self.assertEqual(report["repairs"]["fixed"], 0)

    def test_by_month_uses_the_closing_month(self):
        a = self.fault("101-A", "2026-10-28T09:00:00")
        b = self.fault("102-A", "2026-11-10T09:00:00")
        self.fix(a, "101-A", "2026-11-02T09:00:00")
        self.fix(b, "102-A", "2026-11-11T09:00:00")
        months = self.report()["by_month"]
        self.assertEqual([(m["month"], m["fixed"]) for m in months], [("2026-11", 2)])

    def test_acs_with_repair_history(self):
        a = self.fault("101-A", "2026-10-01T09:00:00")
        self.fix(a, "101-A", "2026-10-02T09:00:00")
        acs = self.report()["acs"]
        self.assertEqual(acs["with_repairs"], 1)
        with connect(self.path) as conn:
            self.assertEqual(acs["total"], conn.execute("SELECT COUNT(*) FROM acs").fetchone()[0])

    def test_cleanings_on_time_count_hours_since_the_previous_cleaning(self):
        self.cleaning("101-A", "2026-09-01", 280)   # 280 מההתחלה: בזמן
        self.cleaning("101-A", "2026-10-01", 600)   # 320 מהניקוי הקודם: באיחור
        self.cleaning("101-A", "2026-11-01", 890)   # 290: בזמן
        self.cleaning("102-A", "2026-09-15", 310)   # 310: באיחור
        cleanings = self.report()["cleanings"]
        self.assertEqual((cleanings["total"], cleanings["on_time"]), (4, 2))
        self.assertEqual(cleanings["on_time_percent"], 50.0)
        self.assertEqual(cleanings["limit_hours"], 300)

    def test_cleaning_limit_comes_from_br15(self):
        with connect(self.path) as conn:
            row = conn.execute("SELECT params FROM rules WHERE code = 'BR-15'").fetchone()
            params = {**json.loads(row["params"]), "every_work_hours": 350}
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-15'", (json.dumps(params),))
        self.cleaning("102-A", "2026-09-15", 310)
        self.assertEqual(self.report()["cleanings"]["on_time"], 1)

    def test_replacement_recommendations_from_47(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET year = 2000")
            total = conn.execute("SELECT COUNT(*) FROM acs").fetchone()[0]
        replacements = self.report()["replacements"]
        self.assertEqual(replacements["count"], total)
        self.assertTrue(replacements["is_active"])


class TestApi(MaintenanceReportBase):
    def setUp(self):
        super().setUp()
        from main import app
        self.client = TestClient(app)

    def get(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        token = res.json()["token"]
        return self.client.get("/api/reports/maintenance", headers={"Authorization": f"Bearer {token}"})

    def test_caretaker_and_management_see_the_report(self):
        for username in ("caretaker", "management"):
            res = self.get(username)
            self.assertEqual(res.status_code, 200, res.text)
            self.assertIn("faults", res.json())

    def test_secretary_does_not(self):
        self.assertEqual(self.get("secretary_d").status_code, 403)

    def test_needs_login(self):
        self.assertEqual(self.client.get("/api/reports/maintenance").status_code, 401)

    def test_report_is_read_only(self):
        res = self.client.post("/api/login", json={"username": "management", "password": "1234"})
        headers = {"Authorization": f"Bearer {res.json()['token']}"}
        self.assertEqual(self.client.post("/api/reports/maintenance", headers=headers).status_code, 405)


class TestDemoData(MaintenanceReportBase):
    def test_demo_shows_every_metric_and_the_trend(self):
        demo_maintenance.main()
        report = self.report()
        self.assertGreater(report["faults"]["total"], 0)
        self.assertGreater(report["faults"]["auto"], 0)
        self.assertGreater(report["repairs"]["fixed"], 0)
        self.assertGreater(report["acs"]["with_repairs"], 0)
        self.assertGreater(report["cleanings"]["total"], 0)
        months = report["by_month"]
        self.assertEqual(len(months), 3)
        hours = [m["avg_hours"] for m in months]
        first_time = [m["first_time_percent"] for m in months]
        self.assertEqual(hours, sorted(hours, reverse=True))   # הזמן עד תיקון יורד
        self.assertEqual(first_time, sorted(first_time))       # ההצלחה בפעם הראשונה עולה

    def test_demo_refuses_to_run_twice(self):
        demo_maintenance.main()
        with self.assertRaises(SystemExit):
            demo_maintenance.main()


if __name__ == "__main__":
    unittest.main()
