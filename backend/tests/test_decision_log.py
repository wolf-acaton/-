"""Tests for the decision log and work hours (issue #7). From the backend folder:
    python -m unittest discover -v
"""

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from db.database import connect
from db.seed import seed
from decision_log import DecisionError, get_decisions, get_work_hours, record_decision, update_work_hours


class TestDecisionLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", lessons_date="2026-12-17")
        with connect(self.path) as conn:
            # start from zero hours so the numbers are easy to check
            conn.execute("UPDATE acs SET work_hours = 0, hours_since_cleaning = 0")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def hours(self, ac_id, now="2026-12-17T23:00:00"):
        with connect(self.path) as conn:
            return get_work_hours(conn, ac_id=ac_id, now=now)[0]

    def test_off_has_reason_and_source(self):
        with connect(self.path) as conn:
            record_decision(conn, "101-A", "on", "קירור מראש, בחוץ 31°", "auto", "BR-01",
                            timestamp="2026-12-17T07:45:00")
            record_decision(conn, "101-A", "off", "החדר ריק 15 דקות", "auto", "BR-06",
                            timestamp="2026-12-17T09:00:00")
            log = get_decisions(conn, ac_id="101-A")
        self.assertEqual(len(log), 2)
        off = log[0]  # newest first
        self.assertEqual(off["action"], "off")
        self.assertEqual(off["reason"], "החדר ריק 15 דקות")
        self.assertEqual(off["source"], "auto")
        self.assertEqual(off["source_text"], "החלטה אוטומטית")
        self.assertEqual(off["rule_code"], "BR-06")

    def test_reason_is_required(self):
        with connect(self.path) as conn:
            for reason in ("", "   ", None):
                with self.assertRaises(DecisionError):
                    record_decision(conn, "101-A", "off", reason, "auto")

    def test_reason_required_in_database_too(self):
        # even code that writes to the table directly cannot skip the reason
        with self.assertRaises(sqlite3.IntegrityError):
            with connect(self.path) as conn:
                conn.execute("INSERT INTO decisions (timestamp, ac_id, action, reason, source) "
                             "VALUES ('2026-12-17T09:00:00', '101-A', 'off', '', 'auto')")

    def test_bad_values(self):
        with connect(self.path) as conn:
            with self.assertRaises(DecisionError):
                record_decision(conn, "999-Z", "off", "x", "auto")
            with self.assertRaises(DecisionError):
                record_decision(conn, "101-A", "explode", "x", "auto")
            with self.assertRaises(DecisionError):
                record_decision(conn, "101-A", "off", "x", "teacher")
            with self.assertRaises(DecisionError):
                record_decision(conn, "101-A", "off", "x", "auto", rule_code="BR-99")

    def test_work_hours_counted(self):
        with connect(self.path) as conn:
            record_decision(conn, "101-A", "on", "שיעור", "auto", timestamp="2026-12-17T08:00:00")
            record_decision(conn, "101-A", "off", "סוף היום", "auto", timestamp="2026-12-17T10:30:00")
        h = self.hours("101-A")
        self.assertAlmostEqual(h["work_hours"], 2.5)
        self.assertAlmostEqual(h["hours_since_cleaning"], 2.5)
        self.assertFalse(h["is_on"])

    def test_remote_hours_also_count(self):
        # BR-15: hours when the AC was turned on with the remote count too
        with connect(self.path) as conn:
            record_decision(conn, "102-B", "on", "הודלק בשלט בכיתה", "remote", timestamp="2026-12-17T16:00:00")
            record_decision(conn, "102-B", "off", "כובה בשלט בכיתה", "remote", timestamp="2026-12-17T17:00:00")
        self.assertAlmostEqual(self.hours("102-B")["work_hours"], 1.0)

    def test_ac_that_is_still_on(self):
        with connect(self.path) as conn:
            record_decision(conn, "101-A", "on", "שיעור", "auto", timestamp="2026-12-17T08:00:00")
        h = self.hours("101-A", now="2026-12-17T11:00:00")
        self.assertTrue(h["is_on"])
        self.assertAlmostEqual(h["work_hours"], 3.0)

    def test_update_work_hours_does_not_count_twice(self):
        with connect(self.path) as conn:
            record_decision(conn, "101-A", "on", "שיעור", "auto", timestamp="2026-12-17T08:00:00")
            update_work_hours(conn, now="2026-12-17T09:00:00")
            update_work_hours(conn, now="2026-12-17T10:00:00")
            record_decision(conn, "101-A", "off", "סוף", "auto", timestamp="2026-12-17T10:30:00")
        self.assertAlmostEqual(self.hours("101-A")["work_hours"], 2.5)

    def test_double_on_or_off_does_not_break_hours(self):
        with connect(self.path) as conn:
            record_decision(conn, "101-A", "on", "א", "auto", timestamp="2026-12-17T08:00:00")
            record_decision(conn, "101-A", "on", "ב", "remote", timestamp="2026-12-17T09:00:00")
            record_decision(conn, "101-A", "off", "ג", "auto", timestamp="2026-12-17T10:00:00")
            record_decision(conn, "101-A", "off", "ד", "auto", timestamp="2026-12-17T11:00:00")
        self.assertAlmostEqual(self.hours("101-A")["work_hours"], 2.0)

    def test_relay_off_stops_counting(self):
        with connect(self.path) as conn:
            record_decision(conn, "101-A", "on", "שיעור", "auto", timestamp="2026-12-17T20:00:00")
            record_decision(conn, "101-A", "relay_off", "כיבוי לילה", "system", "BR-12",
                            timestamp="2026-12-17T22:00:00")
        self.assertAlmostEqual(self.hours("101-A")["work_hours"], 2.0)

    def test_filters(self):
        with connect(self.path) as conn:
            record_decision(conn, "101-A", "on", "א", "auto", timestamp="2026-12-17T08:00:00")
            record_decision(conn, "101-B", "on", "ב", "remote", timestamp="2026-12-17T08:05:00")
            record_decision(conn, "201-A", "on", "ג", "dashboard", user_id=1, timestamp="2026-12-17T08:10:00")
            self.assertEqual(len(get_decisions(conn, room_id="101")), 2)
            self.assertEqual(len(get_decisions(conn, source="remote")), 1)
            self.assertEqual(len(get_decisions(conn, since="2026-12-17T08:05:00")), 2)
            self.assertEqual(get_decisions(conn, source="dashboard")[0]["user_name"], "יוסף כהן")


if __name__ == "__main__":
    unittest.main()
