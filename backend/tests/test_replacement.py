"""בדיקות להמלצה לתקן או להחליף (אישיו #47, FR-25, BR-16)."""

import json
import unittest
from datetime import date

from db.database import connect
from replacement import reasons_for, replacement_report
from tests.test_ac_cards import CardTestCase

TODAY = date(2026, 12, 20)


class TestReplacement(CardTestCase):
    def setUp(self):
        super().setUp()
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET year = 2022")
            conn.execute("DELETE FROM repairs")

    def set_rule(self, active=1, **params):
        with connect(self.path) as conn:
            row = conn.execute("SELECT params FROM rules WHERE code = 'BR-16'").fetchone()
            conn.execute("UPDATE rules SET params = ?, is_active = ? WHERE code = 'BR-16'",
                         (json.dumps({**json.loads(row["params"]), **params}), active))

    def repair(self, cost, day="2026-06-01", ac_id="101-A"):
        with connect(self.path) as conn:
            fault = conn.execute("INSERT INTO faults (kind, ac_id, room_id, source, description, opened_at, updated_at) "
                                 "VALUES ('ac', ?, ?, 'caretaker', 'x', ?, ?)",
                                 (ac_id, ac_id.split("-")[0], day, day)).lastrowid
            conn.execute("INSERT INTO repairs (fault_id, ac_id, work_done, cost, date) VALUES (?, ?, 'x', ?, ?)",
                         (fault, ac_id, cost, day))

    def reasons(self, ac_id="101-A"):
        with connect(self.path) as conn:
            ac = conn.execute("SELECT * FROM acs WHERE id = ?", (ac_id,)).fetchone()
            return reasons_for(conn, ac, today=TODAY)

    def set_year(self, year):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET year = ? WHERE id = '101-A'", (year,))

    def test_age_over_12_years(self):
        for year, expected in ((2014, 0), (2013, 1), (None, 0)):
            self.set_year(year)
            self.assertEqual(len(self.reasons()), expected, year)

    def test_repairs_over_half_of_new_price(self):
        self.set_rule(new_ac_price=4000)
        self.repair(1500)
        self.repair(500)
        self.assertEqual(self.reasons(), [])  # בדיוק 50% עוד לא
        self.repair(1)
        [reason] = self.reasons()
        self.assertIn("2,001", reason)
        self.assertEqual(self.reasons("101-B"), [])

    def test_old_repairs_and_missing_cost_do_not_count(self):
        self.set_rule(new_ac_price=4000)
        self.repair(3000, day="2024-12-19")
        self.repair(None)
        self.assertEqual(self.reasons(), [])
        self.repair(3000, day="2024-12-20")
        self.assertEqual(len(self.reasons()), 1)

    def test_no_price_checks_only_age(self):
        self.repair(100000)
        self.assertEqual(self.reasons(), [])
        with connect(self.path) as conn:
            self.assertTrue(replacement_report(conn, TODAY)["price_missing"])

    def test_both_reasons_and_inactive_rule(self):
        self.set_rule(new_ac_price=4000)
        self.set_year(2000)
        self.repair(3000)
        self.assertEqual(len(self.reasons()), 2)
        self.set_rule(active=0)
        self.assertEqual(self.reasons(), [])

    def test_card_and_report(self):
        self.set_year(2000)
        card = self.client.get("/api/acs/AC-101-1", headers=self.headers("caretaker")).json()
        self.assertEqual(len(card["replacement_reasons"]), 1)
        for user in ("caretaker", "management"):
            res = self.client.get("/api/acs/replacements", headers=self.headers(user))
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual([i["tag"] for i in res.json()["items"]], ["AC-101-1"])
        res = self.client.get("/api/acs/replacements", headers=self.headers("secretary_d"))
        self.assertEqual(res.status_code, 403)


if __name__ == "__main__":
    unittest.main()
