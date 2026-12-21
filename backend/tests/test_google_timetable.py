"""מערכת השעות מ-Google Sheets (#9): רק חדרי המחשבים, בלי לגעת בשאר החדרים. בלי רשת – fetch מזויף."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from db.database import connect
from db.seed import seed
from google_timetable import computer_rooms, parse_values, sheet_config, sheet_source
from timetable import TimetableUnavailable, sync_timetable

DAY = "2026-12-17"
HEADER = ["תאריך", "חדר", "שעת התחלה", "שעת סיום", "מקצוע", "בוטל"]


class GoogleTimetableTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        with connect(self.path) as conn:
            self.computer = sorted(r["id"] for r in conn.execute("SELECT id FROM rooms WHERE is_computer_room = 1"))
            self.other_before = conn.execute(
                "SELECT COUNT(*) FROM lessons WHERE date = ? AND room_id NOT IN (SELECT id FROM rooms WHERE is_computer_room = 1)",
                (DAY,)).fetchone()[0]
            conn.execute("DELETE FROM lessons WHERE room_id IN (SELECT id FROM rooms WHERE is_computer_room = 1)")
        self.values = [HEADER,
                       ["17/12/2026", self.computer[0], "8:00", "8:45", "מחשבים", ""],
                       ["17/12/2026", self.computer[1], "08:50", "09:35", "מחשבים", ""],
                       ["18/12/2026", self.computer[0], "08:00", "08:45", "מחשבים", ""],  # מחר
                       ["17/12/2026", "101", "08:00", "08:45", "הלכה", ""]]          # לא חדר מחשבים

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def source(self):
        return sheet_source("ID", None, fetch=lambda *_: self.values, rooms=lambda: set(self.computer))

    def sync(self, source):
        with connect(self.path) as conn:
            return sync_timetable(conn, f"{DAY}T07:00:00", source)

    def lessons(self, where="1"):
        with connect(self.path) as conn:
            return conn.execute(f"SELECT * FROM lessons WHERE date = ? AND {where} ORDER BY room_id, start_time",
                                (DAY,)).fetchall()

    def test_only_computer_rooms_of_today(self):
        result = self.sync(self.source())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["added"], 2)
        rooms = {r["room_id"] for r in self.lessons("is_cancelled = 0 AND room_id IN (SELECT id FROM rooms WHERE is_computer_room = 1)")}
        self.assertEqual(rooms, set(self.computer[:2]))

    def test_other_rooms_untouched(self):
        self.sync(self.source())
        other = self.lessons("is_cancelled = 0 AND room_id NOT IN (SELECT id FROM rooms WHERE is_computer_room = 1)")
        self.assertEqual(len(other), self.other_before)

    def test_removed_row_cancels(self):
        self.sync(self.source())
        del self.values[2]
        result = self.sync(self.source())
        self.assertEqual(result["cancelled"], 1)

    def test_cancelled_column(self):
        self.values[1][5] = "בוטל"
        self.sync(self.source())
        row = self.lessons(f"room_id = '{self.computer[0]}' AND start_time = '08:00'")[0]
        self.assertEqual(row["is_cancelled"], 1)

    def test_google_down_keeps_last_version(self):
        self.sync(self.source())

        def down(*_):
            raise TimetableUnavailable("אין חיבור")

        result = self.sync(sheet_source("ID", fetch=down, rooms=lambda: set(self.computer)))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(self.lessons("is_cancelled = 0 AND room_id IN (SELECT id FROM rooms WHERE is_computer_room = 1)")), 2)

    def test_no_header_fails_safely(self):
        self.assertRaises(TimetableUnavailable, parse_values, [["משהו", "אחר"]])

    def test_sheet_link(self):
        link = "https://docs.google.com/spreadsheets/d/1U_n90s9bOSPHXhvPcJjUmtetfVnvmRVzfWqKB3b1Iko/edit?gid=1552525628#gid=1552525628"
        with mock.patch.dict(os.environ, {"AKLIMA_TIMETABLE_SHEET": link}):
            self.assertEqual(sheet_config(), ("1U_n90s9bOSPHXhvPcJjUmtetfVnvmRVzfWqKB3b1Iko", 1552525628))



class RealComputerRoomsTest(unittest.TestCase):
    """בבניין האמיתי חדרי המחשבים נמצאים גם לפי השם וגם לפי המספר הישן."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "real.db", lessons_date=DAY)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_names_and_old_numbers(self):
        with mock.patch.dict(os.environ, {"AKLIMA_DB": str(self.path)}):
            aliases = computer_rooms()
        for text, room in (("4C05", "4C05"), ("אננס", "4C05"), ("חדר אפרסק", "4C06"),
                           ("412", "4C05"), ("415", "4C06"), ("אתרוג", "4C03"), ("104", "104")):
            self.assertEqual(aliases.get(text), room, text)
        self.assertNotIn("101", aliases)

    def test_sheet_with_names(self):
        values = [HEADER, ["17/12/2026", "חדר  אננס", "8:00", "8:45", "מחשבים", ""],
                  ["17/12/2026", "415", "8:50", "9:35", "מחשבים", ""],
                  ["17/12/2026", "101", "8:00", "8:45", "הלכה", ""]]
        with mock.patch.dict(os.environ, {"AKLIMA_DB": str(self.path)}):
            source = sheet_source("ID", fetch=lambda *_: values)
            lessons = source(DAY)
        self.assertEqual([lesson["room"] for lesson in lessons], ["4C05", "4C06"])
        self.assertIn("4C03", source.rooms)


if __name__ == "__main__":
    unittest.main()
