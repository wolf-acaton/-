"""קבלת מערכת השעות (אישיו #9, FR-03, BR-19a).

תנאי הסיום: שיעור שבוטל נעלם מהתוכנית תוך 15 דקות. כשהמקור נופל, המערכת ממשיכה לפי הגרסה האחרונה.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import commands
from db.database import connect
from db.seed import seed
from timetable import TimetableUnavailable, file_source, run_timetable_sync, sync_timetable

DAY = "2026-12-17"
SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "timetable_sample.json"


def at(hhmm, day=DAY):
    return f"{day}T{hhmm}:00"


def lesson(room="101", start="08:00", end="08:45", subject="מתמטיקה", cancelled=False, **extra):
    return {"room": room, "start": start, "end": end, "subject": subject, "cancelled": cancelled, **extra}


class FakeSource:
    """מקור שאפשר לשנות באמצע הבדיקה, או "להפיל"."""

    def __init__(self, rows):
        self.rows = rows
        self.down = False
        self.calls = 0

    def __call__(self, day):
        self.calls += 1
        if self.down:
            raise TimetableUnavailable("אין חיבור")
        return [dict(r) if isinstance(r, dict) else r for r in self.rows]


class TimetableTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        with connect(self.path) as conn:  # מתחילים בלי שיעורים: הם מגיעים מהמקור
            conn.execute("DELETE FROM lessons")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sync(self, source, hhmm, day=DAY):
        with connect(self.path) as conn:
            return sync_timetable(conn, at(hhmm, day), source)

    def run_due(self, source, hhmm, day=DAY):
        with connect(self.path) as conn:
            return run_timetable_sync(conn, at(hhmm, day), source)

    def lessons(self, room="101", day=DAY):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT start_time, end_time, subject, is_cancelled FROM lessons "
                "WHERE room_id = ? AND date = ? ORDER BY start_time", (room, day))]

    def active(self, room="101", day=DAY):
        return [(x["start_time"], x["end_time"]) for x in self.lessons(room, day) if not x["is_cancelled"]]

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]


class TestSync(TimetableTestBase):
    def test_morning_fetch_adds_the_lessons(self):
        source = FakeSource([lesson(), lesson(start="08:50", end="09:35"), lesson(room="102")])
        result = self.sync(source, "06:30")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["added"], 3)
        self.assertEqual(self.active(), [("08:00", "08:45"), ("08:50", "09:35")])
        self.assertEqual(self.active("102"), [("08:00", "08:45")])

    def test_same_timetable_twice_changes_nothing(self):
        source = FakeSource([lesson(), lesson(room="102")])
        self.sync(source, "06:30")
        result = self.sync(source, "06:45")
        self.assertEqual((result["added"], result["changed"], result["cancelled"], result["restored"]), (0, 0, 0, 0))
        self.assertEqual(len(self.rows("SELECT * FROM lessons")), 2)

    def test_lesson_marked_cancelled(self):
        source = FakeSource([lesson(), lesson(start="08:50", end="09:35")])
        self.sync(source, "06:30")
        source.rows[1]["cancelled"] = True
        result = self.sync(source, "08:15")
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(self.active(), [("08:00", "08:45")])
        # לא נמחק: נשאר עם סימון "בוטל"
        self.assertEqual(self.lessons()[1]["is_cancelled"], 1)

    def test_lesson_that_disappeared_is_cancelled(self):
        source = FakeSource([lesson(), lesson(start="08:50", end="09:35")])
        self.sync(source, "06:30")
        source.rows.pop()  # הכיתה ירדה לאולם, השיעור כבר לא במערכת
        result = self.sync(source, "08:15")
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(self.active(), [("08:00", "08:45")])

    def test_cancelled_lesson_that_came_back(self):
        source = FakeSource([lesson()])
        self.sync(source, "06:30")
        source.rows[0]["cancelled"] = True
        self.sync(source, "06:45")
        source.rows[0]["cancelled"] = False
        result = self.sync(source, "07:00")
        self.assertEqual(result["restored"], 1)
        self.assertEqual(self.active(), [("08:00", "08:45")])

    def test_changed_end_time_and_subject(self):
        source = FakeSource([lesson()])
        self.sync(source, "06:30")
        source.rows[0].update(end="09:00", subject="אנגלית")
        result = self.sync(source, "06:45")
        self.assertEqual(result["changed"], 1)
        self.assertEqual(self.lessons(), [
            {"start_time": "08:00", "end_time": "09:00", "subject": "אנגלית", "is_cancelled": 0}])

    def test_only_today_is_touched(self):
        source = FakeSource([lesson(date=DAY), lesson(date="2026-12-18", start="09:00", end="09:45")])
        self.sync(source, "06:30")
        self.assertEqual(self.active(), [("08:00", "08:45")])
        self.assertEqual(self.active(day="2026-12-18"), [])
        # מחר: השיעורים של היום לא מבוטלים כי הם לא במקור של מחר
        self.sync(source, "06:30", day="2026-12-18")
        self.assertEqual(self.active(), [("08:00", "08:45")])
        self.assertEqual(self.active(day="2026-12-18"), [("09:00", "09:45")])

    def test_bad_rows_are_skipped_and_reported(self):
        source = FakeSource([
            lesson(),
            lesson(room="999"),                       # חדר לא מוכר
            lesson(room="102", start="9am"),          # שעה לא תקינה
            lesson(room="103", start="10:00", end="09:00"),
            lesson(start="08:00", end="08:30"),       # כפול
            "not a lesson",
        ])
        result = self.sync(source, "06:30")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["added"], 1)
        self.assertEqual(len(result["skipped"]), 5)
        self.assertIn("חדר לא מוכר: 999", [s["reason"] for s in result["skipped"]])
        saved = self.rows("SELECT skipped FROM timetable_syncs")[0]["skipped"]
        self.assertEqual(len(json.loads(saved)), 5)

    def test_times_without_leading_zero(self):
        source = FakeSource([lesson(start="8:00", end="8:45"), lesson(room="102", start="09:00:00", end=" 09:45 ")])
        self.assertEqual(self.sync(source, "06:30")["added"], 2)
        self.assertEqual(self.active(), [("08:00", "08:45")])
        self.assertEqual(self.active("102"), [("09:00", "09:45")])

    def test_invalid_times_are_skipped(self):
        for bad in ("24:00", "08:60", "8", "8.00", "", None, 800):
            with self.subTest(start=bad):
                result = self.sync(FakeSource([lesson(), lesson(room="103", start=bad)]), "06:30")
                self.assertEqual(result["status"], "ok")
                self.assertEqual([s["reason"] for s in result["skipped"]], ["שעת התחלה או סיום לא תקינה"])
        self.assertEqual(self.active("103"), [])

    def test_bad_row_does_not_cancel_an_existing_lesson(self):
        source = FakeSource([lesson(), lesson(start="08:50", end="09:35")])
        self.sync(source, "06:30")
        source.rows[1]["end"] = "oops"  # השיעור עוד קיים, רק השורה פגומה
        result = self.sync(source, "06:45")
        self.assertEqual(result["cancelled"], 0)
        self.assertEqual(len(result["skipped"]), 1)
        self.assertEqual(self.active(), [("08:00", "08:45"), ("08:50", "09:35")])

    def test_blank_subject_is_empty(self):
        self.sync(FakeSource([lesson(subject="  ")]), "06:30")
        self.assertIsNone(self.lessons()[0]["subject"])

    def test_timestamp_with_time_zone(self):
        source = FakeSource([lesson()])
        with connect(self.path) as conn:
            self.assertEqual(sync_timetable(conn, "2026-12-17T06:30:00+02:00", source)["status"], "ok")
            self.assertIsNone(run_timetable_sync(conn, "2026-12-17T06:35:00", source))
            self.assertIsNotNone(run_timetable_sync(conn, "2026-12-17T06:45:00+02:00", source))


class TestSourceDown(TimetableTestBase):
    """BR-19a: המקור לא זמין, ממשיכים לפי הגרסה האחרונה."""

    def setUp(self):
        super().setUp()
        self.source = FakeSource([lesson(), lesson(start="08:50", end="09:35")])
        self.sync(self.source, "06:30")

    def alerts(self):
        return self.rows("SELECT * FROM alerts WHERE type = 'timetable_unavailable'")

    def test_keeps_the_last_version(self):
        self.source.down = True
        result = self.sync(self.source, "08:15")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.active(), [("08:00", "08:45"), ("08:50", "09:35")])

    def test_one_alert_to_the_caretaker_per_outage(self):
        self.source.down = True
        self.sync(self.source, "08:15")
        self.sync(self.source, "08:30")
        alerts = self.alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["recipient_role"], "caretaker")
        self.assertEqual(alerts[0]["message"],
                         "מערכת השעות לא זמינה (אין חיבור). ממשיכים לפי הגרסה שהתקבלה ב-17.12 06:30.")
        # חזר, ונפל שוב: תקלה חדשה, התראה חדשה
        self.source.down = False
        self.sync(self.source, "08:45")
        self.source.down = True
        self.sync(self.source, "09:00")
        self.assertEqual(len(self.alerts()), 2)

    def test_alert_when_nothing_was_ever_received(self):
        with connect(self.path) as conn:
            conn.execute("DELETE FROM timetable_syncs")
        self.source.down = True
        self.sync(self.source, "08:15")
        self.assertEqual(self.alerts()[0]["message"],
                         "מערכת השעות לא זמינה (אין חיבור). ממשיכים לפי השיעורים שכבר במערכת.")

    def test_any_error_in_the_source_counts_as_down(self):
        def broken(day):
            raise ConnectionError("timeout")
        self.assertEqual(self.sync(broken, "08:15")["status"], "failed")
        self.assertEqual(self.sync(lambda day: {"oops": 1}, "08:30")["status"], "failed")
        self.assertEqual(len(self.active()), 2)

    def test_empty_timetable_does_not_cancel_the_day(self):
        result = self.sync(FakeSource([]), "08:15")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(self.active()), 2)

    def test_nothing_usable_does_not_cancel_the_day(self):
        """למשל שמות חדרים אחרים במערכת של הסמינר ("כיתה 101")."""
        result = self.sync(FakeSource([lesson(room="כיתה 101")]), "08:15")
        self.assertEqual(result["status"], "failed")
        self.assertIn("חדר לא מוכר", result["error"])
        self.assertEqual(len(self.active()), 2)

    def test_error_while_processing_leaves_nothing_half_done(self):
        import timetable
        old = timetable._clean
        calls = []

        def breaks_on_second(row, rooms):
            calls.append(row)
            if len(calls) == 2:
                raise RuntimeError("boom")
            return old(row, rooms)

        self.source.rows = [lesson(room="102"), lesson(room="103")]
        timetable._clean = breaks_on_second
        try:
            result = self.sync(self.source, "08:15")
        finally:
            timetable._clean = old
        self.assertEqual(result["status"], "failed")
        self.assertIn("boom", result["error"])
        self.assertEqual(len(self.active()), 2)
        self.assertEqual(self.active("102"), [])

    def test_back_up_picks_up_changes(self):
        self.source.down = True
        self.sync(self.source, "08:15")
        self.source.down = False
        self.source.rows[1]["cancelled"] = True
        self.assertEqual(self.sync(self.source, "08:30")["cancelled"], 1)
        self.assertEqual(self.active(), [("08:00", "08:45")])


class TestSchedule(TimetableTestBase):
    """בבוקר, ואז כל 15 דקות."""

    def test_first_reading_of_the_day_fetches(self):
        source = FakeSource([lesson()])
        self.assertEqual(self.run_due(source, "06:00")["status"], "ok")
        self.assertEqual(self.active(), [("08:00", "08:45")])

    def test_every_15_minutes(self):
        source = FakeSource([lesson()])
        self.run_due(source, "06:00")
        self.assertIsNone(self.run_due(source, "06:05"))
        self.assertIsNone(self.run_due(source, "06:14"))
        self.assertIsNotNone(self.run_due(source, "06:15"))
        self.assertEqual(source.calls, 2)

    def test_a_failure_is_retried_after_15_minutes(self):
        source = FakeSource([lesson()])
        source.down = True
        self.run_due(source, "06:00")
        self.assertIsNone(self.run_due(source, "06:10"))
        source.down = False
        self.assertEqual(self.run_due(source, "06:15")["status"], "ok")

    def test_clock_went_back(self):
        """"לקבל עכשיו" בשעה אמיתית (23:00), ואחר כך סימולטור שרץ מ-08:00 באותו יום."""
        source = FakeSource([lesson()])
        self.run_due(source, "23:00")
        self.assertIsNotNone(self.run_due(source, "08:00"))
        self.assertIsNone(self.run_due(source, "08:10"))
        self.assertIsNotNone(self.run_due(source, "08:15"))

    def test_new_day_fetches_again(self):
        source = FakeSource([lesson()])
        self.run_due(source, "23:55", day="2026-12-17")
        self.assertIsNotNone(self.run_due(source, "00:05", day="2026-12-18"))

    def test_cancelled_lesson_gone_within_15_minutes(self):
        """תנאי הסיום: ביטול ב-08:01 נקלט לכל המאוחר ב-08:15."""
        source = FakeSource([lesson(start="10:00", end="10:45")])
        self.run_due(source, "08:00")
        source.rows[0]["cancelled"] = True  # בוטל ב-08:01
        for hhmm in ("08:05", "08:10"):
            self.run_due(source, hhmm)
        self.assertEqual(self.active(), [("10:00", "10:45")])  # עוד לא הגיע הזמן לבדוק
        self.run_due(source, "08:15")
        self.assertEqual(self.active(), [])

    def test_no_source_does_nothing(self):
        old = os.environ.pop("AKLIMA_TIMETABLE_FILE", None)
        try:
            with connect(self.path) as conn:
                self.assertIsNone(run_timetable_sync(conn, at("06:00")))
                self.assertEqual(sync_timetable(conn, at("06:00"))["status"], "not_configured")
            self.assertEqual(self.rows("SELECT * FROM timetable_syncs"), [])
        finally:
            if old is not None:
                os.environ["AKLIMA_TIMETABLE_FILE"] = old


class TestFileSource(TimetableTestBase):
    def write(self, content):
        path = Path(self.tmp) / "timetable.json"
        path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False),
                        encoding="utf-8")
        return file_source(path)

    def test_sample_file_works_every_day(self):
        source = file_source(SAMPLE)
        result = self.sync(source, "06:30")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["skipped"], [])
        self.assertGreater(result["added"], 100)
        self.assertEqual(self.sync(source, "06:30", day="2026-12-20")["added"], result["added"])

    def test_list_or_object(self):
        self.assertEqual(self.sync(self.write([lesson()]), "06:30")["added"], 1)
        self.assertEqual(self.sync(self.write({"lessons": [lesson(room="102")]}), "06:45")["added"], 1)

    def test_file_saved_with_bom(self):
        path = Path(self.tmp) / "bom.json"
        path.write_text(json.dumps([lesson()], ensure_ascii=False), encoding="utf-8-sig")
        self.assertEqual(self.sync(file_source(path), "06:30")["added"], 1)

    def test_relative_path_is_from_the_backend_folder(self):
        self.assertEqual(self.sync(file_source("samples/timetable_sample.json"), "06:30")["status"], "ok")

    def test_missing_or_broken_file_is_down(self):
        self.sync(self.write([lesson()]), "06:30")
        missing = file_source(Path(self.tmp) / "nope.json")
        self.assertEqual(self.sync(missing, "06:45")["error"], "הקובץ nope.json לא נמצא")
        self.assertEqual(self.sync(self.write("{not json"), "07:00")["status"], "failed")
        self.assertEqual(self.sync(self.write({"rows": []}), "07:15")["status"], "failed")
        self.assertEqual(self.active(), [("08:00", "08:45")])


class TestApi(TimetableTestBase):
    """דרך השרת: קריאת חיישנים מפעילה את הבדיקה, ומסך המצב."""

    def setUp(self):
        super().setUp()
        self.file = Path(self.tmp) / "timetable.json"
        self.file.write_text(json.dumps([lesson()], ensure_ascii=False), encoding="utf-8")
        self.old_env = {k: os.environ.get(k) for k in ("AKLIMA_DB", "AKLIMA_TIMETABLE_FILE")}
        os.environ["AKLIMA_DB"] = str(self.path)
        os.environ["AKLIMA_TIMETABLE_FILE"] = str(self.file)
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: True
        from tests.device_auth import DeviceClient as TestClient
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        commands.transmit = self.old_transmit
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        super().tearDown()

    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def reading(self, hhmm):
        res = self.client.post("/api/sensors/readings", json={
            "room_id": "101", "timestamp": at(hhmm), "presence": True, "room_temp": 25.0, "acs": []})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["timetable"]

    def test_reading_triggers_the_sync(self):
        self.assertEqual(self.reading("07:00")["added"], 1)
        self.assertIsNone(self.reading("07:05"))
        self.file.write_text(json.dumps([lesson(cancelled=True)]), encoding="utf-8")
        self.assertEqual(self.reading("07:15")["cancelled"], 1)
        self.assertEqual(self.active(), [])

    def test_status(self):
        self.reading("07:00")
        status = self.client.get("/api/timetable/status", headers=self.login("secretary_d")).json()
        self.assertTrue(status["configured"])
        self.assertEqual(status["sync_every_min"], 15)
        self.assertEqual(status["last_success"]["added"], 1)

    def test_old_database_without_the_table_does_not_break_readings(self):
        with connect(self.path) as conn:
            conn.execute("DROP TABLE timetable_syncs")
        result = self.reading("07:00")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(self.rows("SELECT * FROM sensor_readings WHERE room_id = '101'")), 1)

    def test_without_a_source_readings_say_nothing(self):
        os.environ.pop("AKLIMA_TIMETABLE_FILE")
        self.assertIsNone(self.reading("07:00"))
        status = self.client.get("/api/timetable/status", headers=self.login("caretaker")).json()
        self.assertFalse(status["configured"])
        self.assertIsNone(status["last_attempt"])

    def test_only_the_caretaker_can_sync_now(self):
        self.assertEqual(self.client.post("/api/timetable/sync", headers=self.login("secretary_d")).status_code, 403)
        res = self.client.post("/api/timetable/sync", headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["status"], "ok")


if __name__ == "__main__":
    unittest.main()
