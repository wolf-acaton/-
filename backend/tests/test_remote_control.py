"""בדיקות ל"השלט בכיתה גובר" (אישיו #28, FR-29, BR-17, BR-13)."""

import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
import weather
from db.database import connect
from db.seed import seed
from tests.clock import use_system_clock
from decision_log import record_decision

DAY = "2026-12-17"
ROOM = "201"
ON_AMPS = 9.5
OFF_AMPS = 0.05


def times(start, end, step=5):
    h, m = map(int, start.split(":"))
    eh, em = map(int, end.split(":"))
    while (h, m) <= (eh, em):
        yield f"{h:02d}:{m:02d}"
        m += step
        h, m = h + m // 60, m % 60


class RemoteTestCase(unittest.TestCase):
    lesson = ("10:00", "11:30")

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.addCleanup(use_system_clock(self.path, default="2026-12-17T23:59:00"))  # tests/clock.py
        self.old_env = {k: os.environ.get(k) for k in ("AKLIMA_DB", "AKLIMA_WEATHER_FETCH")}
        os.environ["AKLIMA_DB"] = str(self.path)
        os.environ["AKLIMA_WEATHER_FETCH"] = "off"
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append((payload["ac_id"], payload["action"])) or True
        with connect(self.path) as conn:
            conn.execute("DELETE FROM lessons WHERE room_id = ?", (ROOM,))
            if self.lesson:
                conn.execute("INSERT INTO lessons (room_id, date, start_time, end_time, subject) "
                             "VALUES (?, ?, ?, ?, 'הלכה')", (ROOM, DAY, *self.lesson))
            weather.set_manual(conn, date.fromisoformat(DAY), 22)  # יום לא חם: BR-03 פעיל בשיעור
        from main import app
        self.client = TestClient(app)
        self.a_on = False

    def tearDown(self):
        commands.transmit = self.old_transmit
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def reading(self, hhmm, presence, a_on=None, room_temp=27.0):
        if a_on is not None:
            self.a_on = a_on
        res = self.client.post("/api/sensors/readings", json={
            "room_id": ROOM, "timestamp": f"{DAY}T{hhmm}:00", "presence": presence, "room_temp": room_temp,
            "acs": [
                {"ac_id": f"{ROOM}-A", "temp_near_ac": 16.0 if self.a_on else room_temp,
                 "current_amps": ON_AMPS if self.a_on else OFF_AMPS},
                {"ac_id": f"{ROOM}-B", "temp_near_ac": room_temp},
            ],
        })
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def walk(self, start, end, presence, a_on=None):
        out = {}
        for hhmm in times(start, end):
            out[hhmm] = self.reading(hhmm, presence, a_on)
        return out

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def decisions(self, ac_id=f"{ROOM}-A"):
        return self.rows("SELECT timestamp, action, source, rule_code FROM decisions WHERE ac_id = ? ORDER BY id",
                         ac_id)

    def is_on(self, ac_id=f"{ROOM}-A"):
        return bool(self.rows("SELECT is_on FROM acs WHERE id = ?", ac_id)[0]["is_on"])


class TestRemoteInLesson(RemoteTestCase):
    def test_done_criteria_remote_off_stays_off_until_end_of_lesson(self):
        """תלמידה כיבתה בשלט ב-10:20: המזגן נשאר כבוי עד סוף השיעור,
        בלי פקודה חוזרת ובלי "חשד לתקלה"."""
        with connect(self.path) as conn:  # המערכת הדליקה לפני השיעור
            record_decision(conn, f"{ROOM}-A", "on", "קירור מראש", "auto", timestamp=f"{DAY}T09:45:00")
        self.walk("09:50", "10:15", True, a_on=True)
        self.walk("10:20", "11:25", True, a_on=False)  # כובה בשלט, החדר חם (27°) ומלא

        self.assertEqual(self.sent, [])  # אף פקודה לא נשלחה
        self.assertFalse(self.is_on())
        remote = [d for d in self.decisions() if d["source"] == "remote"]
        self.assertEqual([(d["action"], d["timestamp"][11:16]) for d in remote], [("off", "10:25")])
        self.assertEqual(self.rows("SELECT * FROM commands"), [])
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE type = 'command_failed'"), [])
        self.assertEqual(self.rows("SELECT * FROM faults"), [])

    def test_without_remote_change_br03_still_works(self):
        """בלי שינוי בשלט, BR-03 מדליק כרגיל בחדר חם בשיעור (שלא שברנו אותו)."""
        self.walk("10:00", "10:10", True, a_on=False)
        self.assertIn((f"{ROOM}-A", "on"), self.sent)

    def test_after_lesson_system_acts_again(self):
        with connect(self.path) as conn:
            record_decision(conn, f"{ROOM}-A", "on", "קירור מראש", "auto", timestamp=f"{DAY}T09:45:00")
            conn.execute("INSERT INTO lessons (room_id, date, start_time, end_time, subject) "
                         "VALUES (?, ?, '11:45', '13:00', 'נביא')", (ROOM, DAY))
        self.walk("09:50", "10:15", True, a_on=True)
        self.walk("10:20", "11:25", True, a_on=False)
        self.assertEqual(self.sent, [])
        self.walk("11:45", "11:55", True)  # שיעור חדש, בלי שינוי בשלט: BR-03 שוב פועל
        self.assertIn((f"{ROOM}-A", "on"), self.sent)

    def test_remote_on_in_lesson_stays_on_while_present(self):
        self.walk("10:00", "11:25", True, a_on=True)  # הודלק בשלט בתחילת השיעור
        self.assertTrue(self.is_on())
        self.assertNotIn((f"{ROOM}-A", "off"), self.sent)


class TestOutsideLessons(RemoteTestCase):
    lesson = None  # אין שיעורים בחדר היום

    def test_br17_remote_on_stays_while_present_then_off_15_min_after_empty(self):
        self.walk("16:00", "17:30", True, a_on=True)  # בנות לומדות אחר הצהריים והדליקו בשלט
        self.assertTrue(self.is_on())
        self.assertEqual(self.sent, [])
        results = self.walk("17:35", "17:50", False)  # יצאו ב-17:35
        self.assertEqual(results["17:45"]["remote_rules"], [])
        self.assertEqual(results["17:50"]["remote_rules"], [[f"{ROOM}-A", "off", "BR-17"]])
        self.assertEqual(self.sent, [(f"{ROOM}-A", "off")])
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE type = 'remote_on_empty_room'"), [])

    def test_br17_works_for_heating_too(self):
        # במצב חימום המזגן מזוהה לפי הזרם בדיוק כמו בקירור
        self.walk("16:00", "16:30", True, a_on=True)
        results = self.walk("16:35", "16:50", False)
        self.assertEqual(results["16:50"]["remote_rules"], [[f"{ROOM}-A", "off", "BR-17"]])

    def test_br13_remote_on_in_empty_room_off_after_15_with_alert(self):
        results = self.walk("19:00", "19:20", False, a_on=True)  # הודלק בשלט בחדר ריק
        self.reading("19:25", False, a_on=False)  # המזגן ביצע את הכיבוי
        self.assertEqual(results["19:05"]["remote_changes"], [[f"{ROOM}-A", "on"]])
        self.assertEqual(results["19:15"]["remote_rules"], [])
        self.assertEqual(results["19:20"]["remote_rules"], [[f"{ROOM}-A", "off", "BR-13"]])
        self.assertEqual(self.sent, [(f"{ROOM}-A", "off")])
        alerts = self.rows("SELECT recipient_role, message FROM alerts WHERE type = 'remote_on_empty_room'")
        self.assertEqual([a["recipient_role"] for a in alerts], ["caretaker"])
        self.assertIn("AC-201-1", alerts[0]["message"])

    def test_off_sent_once(self):
        self.walk("19:00", "19:20", False, a_on=True)
        self.walk("19:25", "19:45", False, a_on=True)  # המזגן לא הגיב: המעקב של #17 מטפל, לא שולחים שוב מכאן
        offs = [s for s in self.sent if s == (f"{ROOM}-A", "off")]
        self.assertLessEqual(len(offs), 2)  # הפקודה + שליחה חוזרת אחת של אימות הביצוע
        self.assertEqual(len(self.rows("SELECT * FROM alerts WHERE type = 'remote_on_empty_room'")), 1)

    def test_presence_sensor_silent_does_not_turn_off(self):
        self.walk("19:00", "19:05", None, a_on=True)
        self.walk("19:10", "19:40", None)
        self.assertEqual(self.sent, [])

    def test_turned_on_in_lesson_then_empty_after_lesson_is_br17(self):
        """הודלק בשלט בזמן שיעור, והחדר התרוקן אחרי השיעור: BR-17 בלי התראה, לא BR-13."""
        with connect(self.path) as conn:
            conn.execute("INSERT INTO lessons (room_id, date, start_time, end_time, subject) "
                         "VALUES (?, ?, '12:00', '13:00', 'נביא')", (ROOM, DAY))
            record_decision(conn, f"{ROOM}-A", "on", "שינוי בשלט בכיתה", "remote", timestamp=f"{DAY}T12:30:00")
        results = self.walk("13:05", "13:20", False, a_on=True)
        self.assertEqual(results["13:20"]["remote_rules"], [[f"{ROOM}-A", "off", "BR-17"]])
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE type = 'remote_on_empty_room'"), [])

    def test_ac_turned_on_by_system_is_not_ours(self):
        with connect(self.path) as conn:
            record_decision(conn, f"{ROOM}-A", "on", "פקודה מהלוח", "dashboard", timestamp=f"{DAY}T18:55:00")
        self.walk("19:00", "19:40", False, a_on=True)
        self.assertEqual(self.sent, [])

    def test_rules_can_be_turned_off(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code IN ('BR-13', 'BR-17')")
        self.walk("19:00", "19:40", False, a_on=True)
        self.assertEqual(self.sent, [])

    def test_monitoring_only_writes_would_do_once(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.walk("19:00", "19:45", False, a_on=True)
        self.assertEqual(self.sent, [])
        would = self.rows("SELECT * FROM decisions WHERE rule_code = 'BR-13' AND would_do = 1")
        self.assertEqual(len(would), 1)
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE type = 'remote_on_empty_room'"), [])


if __name__ == "__main__":
    unittest.main()
