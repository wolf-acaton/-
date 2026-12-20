"""מערכת השעות של השרת כקובץ לסימולטור (אישיו #49)."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from db.database import connect
from db.seed import seed
from demo_schedule import ensure_full_day, export_schedule, write_schedule

SIMULATOR = Path(__file__).resolve().parents[2] / "hardware" / "simulator"
sys.path.insert(0, str(SIMULATOR))
from rooms import build_rooms, load_schedule_file  # noqa: E402

DAY = "2026-07-15"


class DemoScheduleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_every_room_with_its_lessons(self):
        with connect(self.path) as conn:
            schedule = export_schedule(conn, DAY)
            count = conn.execute("SELECT COUNT(*) FROM lessons WHERE date = ?", (DAY,)).fetchone()[0]
        self.assertEqual(len(schedule), 38)
        self.assertEqual(sum(len(b) for b in schedule.values()), count)
        self.assertEqual(schedule["101"][0], ["08:00", "08:45"])

    def test_cancelled_lesson_is_left_out(self):
        with connect(self.path) as conn:
            first = conn.execute("SELECT id, start_time FROM lessons WHERE room_id = '101' AND date = ? "
                                 "ORDER BY start_time LIMIT 1", (DAY,)).fetchone()
            conn.execute("UPDATE lessons SET is_cancelled = 1 WHERE id = ?", (first["id"],))
            schedule = export_schedule(conn, DAY)
        self.assertNotIn(first["start_time"][:5], [b[0] for b in schedule["101"]])

    def test_other_day_has_no_lessons(self):
        with connect(self.path) as conn:
            schedule = export_schedule(conn, "2026-07-16")
        self.assertEqual(sum(len(b) for b in schedule.values()), 0)

    def test_file_loads_in_the_simulator(self):
        out = Path(self.tmp) / "demo_schedule.json"
        count = write_schedule(out, DAY, db=self.path)
        loaded = load_schedule_file(out, build_rooms("demo"))
        self.assertEqual(sum(len(b) for b in loaded.values()), count)
        self.assertEqual(loaded["101"][0], (8 * 60, 8 * 60 + 45, "lesson"))
        self.assertIsInstance(json.loads(out.read_text(encoding="utf-8")), dict)

    def test_full_day_fills_every_period(self):
        with connect(self.path) as conn:
            conn.execute("DELETE FROM lessons WHERE room_id = '101'")
            ensure_full_day(conn, DAY, ["101", "401"])
            schedule = export_schedule(conn, DAY)
        # קומה 1 (ד׳) עד 13:30: שישה שיעורים. חדר מחשבים בלי שנתון: עד 15:00
        self.assertEqual(schedule["101"][0], ["08:00", "08:45"])
        self.assertEqual(schedule["101"][-1], ["12:30", "13:15"])
        self.assertEqual(len(schedule["101"]), 6)
        self.assertEqual(schedule["401"][-1][1] <= "15:00", True)
        self.assertGreater(len(schedule["401"]), 6)

    def test_full_day_replaces_old_lessons(self):
        with connect(self.path) as conn:
            ensure_full_day(conn, DAY, ["101"])
            ensure_full_day(conn, DAY, ["101"])
            schedule = export_schedule(conn, DAY)
        self.assertEqual(len(schedule["101"]), 6)

    def test_full_day_unknown_room(self):
        with connect(self.path) as conn, self.assertRaises(ValueError):
            ensure_full_day(conn, DAY, ["999"])


class RealBuildingScheduleTest(unittest.TestCase):
    """גם על המבנה האמיתי (python -m db.seed): כל חדר של השרת מוכר לסימולטור."""

    def test_real_rooms_load_in_the_simulator(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path, _ = seed(Path(tmp) / "test.db", lessons_date=DAY)
        out = Path(tmp) / "demo_schedule.json"
        count = write_schedule(out, DAY, db=path)
        loaded = load_schedule_file(out, build_rooms())
        self.assertEqual(sum(len(b) for b in loaded.values()), count)


if __name__ == "__main__":
    unittest.main()
