"""The real ACs from the survey (data/acs.csv) and `python -m db.seed` with them."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from db.real_data import RealDataError, load_acs, load_rooms, parse_row
from db.seed import seed


def row(**values):
    base = {"תג": "AC-101-1", "חדר": "101", "קומה": "א'"}
    base.update(values)
    return base


class TestParseRow(unittest.TestCase):
    def test_tag_gives_the_ids(self):
        ac = parse_row(row(**{"תג": "AC-120-4", "חדר": "120"}))
        self.assertEqual((ac["id"], ac["room_id"], ac["floor"]), ("120-D", "120", 1))

    def test_room_with_a_name(self):
        ac = parse_row(row(**{"תג": "AC-2C03-1", "חדר": "תפוח", "קומה": "ב'"}))
        self.assertEqual((ac["id"], ac["room_id"], ac["room_name"], ac["floor"]),
                         ("2C03-A", "2C03", "תפוח", 2))

    def test_missing_stays_empty(self):
        ac = parse_row(row(**{"יצרן": "Tadiran"}))
        for field in ("power_kw", "is_main", "is_new", "model", "year", "control_method"):
            self.assertIsNone(ac[field], field)
        self.assertEqual(ac["needs_check"], 0)

    def test_needs_check(self):
        self.assertEqual(parse_row(row())["needs_check"], 1)   # no manufacturer
        ac = parse_row(row(**{"יצרן": "Electra", "הערות": "החדר היה נעול – צריך לבדוק שוב"}))
        self.assertEqual(ac["needs_check"], 1)

    def test_values(self):
        ac = parse_row(row(**{"יצרן": "Tadiran", "שנה": "2021", "חדש או ישן": "ישן מאוד",
                              "ראשי או משני": "ראשי", "WiFi": "כן", "בדיקה אחרונה": "2021-06-10"}))
        self.assertEqual((ac["year"], ac["is_new"], ac["age_label"], ac["is_main"], ac["has_wifi"],
                          ac["last_checked"]), (2021, 0, "ישן מאוד", 1, 1, "2021-06-10"))

    def test_bad_rows(self):
        with self.assertRaises(RealDataError):
            parse_row(row(**{"תג": "101-1"}))
        with self.assertRaises(RealDataError):
            parse_row(row(**{"חדר": "102"}))
        with self.assertRaises(RealDataError):
            parse_row(row(**{"קומה": "ט'"}))


class TestSurveyFile(unittest.TestCase):
    def test_counts(self):
        acs = load_acs()
        rooms = load_rooms(acs)
        self.assertEqual(len(acs), 168)
        self.assertEqual(len(rooms), 93)
        self.assertEqual(len({a["tag"] for a in acs}), 168)
        self.assertEqual({r["id"] for r in rooms if r["is_computer"]}, {"104", "412", "415", "4C03"})


class TestSeedReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.path, cls.counts = seed(Path(cls.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        cls.conn = sqlite3.connect(cls.path)
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def one(self, sql, *params):
        return self.conn.execute(sql, params).fetchone()

    def test_counts(self):
        self.assertEqual(self.counts["rooms"], 93)
        self.assertEqual(self.counts["acs"], 168)

    def test_every_tag_opens_its_ac(self):
        ac = self.one("SELECT * FROM acs WHERE tag = 'AC-104-1'")
        self.assertEqual((ac["id"], ac["room_id"], ac["manufacturer"]), ("104-A", "104", "Electra"))
        self.assertEqual(self.one("SELECT name FROM rooms WHERE id = '2C03'")["name"], "תפוח")

    def test_unknown_details_are_null(self):
        self.assertEqual(self.one("SELECT COUNT(*) n FROM acs WHERE power_kw IS NOT NULL")["n"], 0)
        self.assertEqual(self.one("SELECT COUNT(*) n FROM acs WHERE is_main IS NOT NULL")["n"], 0)
        self.assertEqual(self.one("SELECT COUNT(*) n FROM acs WHERE can_remote_power = 1")["n"], 0)
        self.assertGreater(self.one("SELECT COUNT(*) n FROM acs WHERE needs_check = 1")["n"], 0)

    def test_not_working_ac_has_an_open_fault(self):
        self.assertEqual(self.one("SELECT status FROM acs WHERE id = '412-A'")["status"], "faulty")
        fault = self.one("SELECT * FROM faults WHERE ac_id = '412-A'")
        self.assertEqual((fault["status"], fault["source"]), ("open", "caretaker"))

    def test_rooms_and_grades(self):
        self.assertEqual(self.one("SELECT is_computer_room FROM rooms WHERE id = '415'")[0], 1)
        # the principal's room: not a classroom, no grade and no lessons
        self.assertIsNone(self.one("SELECT grade_id FROM rooms WHERE id = '103'")[0])
        self.assertEqual(self.one("SELECT COUNT(*) FROM lessons WHERE room_id = '103'")[0], 0)
        self.assertGreater(self.one("SELECT COUNT(*) FROM lessons WHERE room_id = '201'")[0], 0)


if __name__ == "__main__":
    unittest.main()
