"""בדיקות ל"חיישן נוכחות לא שולח נתונים" (אישיו #30, BR-18a)."""

import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
import weather
from db.database import connect
from db.seed import seed
from decision_log import record_decision

DAY = "2026-12-17"
ROOM = "201"
ON_AMPS = 9.5
OFF_AMPS = 0.05
AUTO_OFF_RULES = ("BR-06", "BR-08", "BR-13", "BR-17")
SIMULATOR_DIR = Path(__file__).resolve().parents[2] / "hardware" / "simulator"


def times(start, end, step=5):
    h, m = map(int, start.split(":"))
    eh, em = map(int, end.split(":"))
    while (h, m) <= (eh, em):
        yield f"{h:02d}:{m:02d}"
        m += step
        h, m = h + m // 60, m % 60


class PresenceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.old_env = {k: os.environ.get(k) for k in ("AKLIMA_DB", "AKLIMA_WEATHER_FETCH")}
        os.environ["AKLIMA_DB"] = str(self.path)
        os.environ["AKLIMA_WEATHER_FETCH"] = "off"
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append((payload["ac_id"], payload["action"])) or True
        with connect(self.path) as conn:
            conn.execute("DELETE FROM lessons WHERE room_id = ?", (ROOM,))
            conn.execute("INSERT INTO lessons (room_id, date, start_time, end_time, subject) "
                         "VALUES (?, ?, '10:00', '11:30', 'הלכה')", (ROOM, DAY))
            weather.set_manual(conn, date.fromisoformat(DAY), 28)  # לא מפעיל את BR-03 בשיעור
            record_decision(conn, f"{ROOM}-A", "on", "קירור מראש", "auto", timestamp=f"{DAY}T09:50:00")
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        commands.transmit = self.old_transmit
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def reading(self, hhmm, presence):
        """presence=None: החיישן לא שלח (השדה חסר בהודעה, כמו בסימולטור)."""
        msg = {"room_id": ROOM, "timestamp": f"{DAY}T{hhmm}:00", "room_temp": 25.0, "acs": [
            {"ac_id": f"{ROOM}-A", "temp_near_ac": 17.0, "current_amps": ON_AMPS},
            {"ac_id": f"{ROOM}-B", "temp_near_ac": 25.2},
        ]}
        if presence is not None:
            msg["presence"] = presence
        res = self.client.post("/api/sensors/readings", json=msg)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def walk(self, start, end, presence):
        return {hhmm: self.reading(hhmm, presence) for hhmm in times(start, end)}

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def auto_offs(self):
        marks = ",".join("?" * len(AUTO_OFF_RULES))
        return self.rows(f"SELECT timestamp, rule_code FROM decisions WHERE ac_id = ? AND action = 'off' "
                         f"AND rule_code IN ({marks})", f"{ROOM}-A", *AUTO_OFF_RULES)

    def caretaker_alerts(self):
        """ההתראות לאב הבית על חיישן הנוכחות: מ"תקלת חיישן" (#41) או מ-BR-18a.
        (בלי תזכורות ניקוי של #36 ותזכורות על תקלות פתוחות של #42.)"""
        return self.rows("SELECT type, message, timestamp FROM alerts WHERE room_id = ? AND recipient_role = 'caretaker' "
                         "AND (type = 'presence_sensor_silent' OR (type = 'sensor_fault' AND message LIKE '%presence%')) "
                         "ORDER BY id", ROOM)


class TestSilentPresenceSensor(PresenceTestCase):
    def test_done_criteria_acs_stay_on_and_caretaker_is_alerted(self):
        """חיישן מנותק: המזגנים בחדר לא נכבים, ואב הבית מקבל התראה."""
        self.walk("10:00", "10:15", True)
        self.walk("10:20", "11:25", None)  # החיישן התנתק באמצע השיעור, שעה שלמה
        self.assertEqual(self.auto_offs(), [])
        self.assertNotIn((f"{ROOM}-A", "off"), self.sent)
        alerts = self.caretaker_alerts()
        self.assertEqual(len(alerts), 1, alerts)  # התראה אחת, לא אחת בכל קריאה
        self.assertIn("לא מכבה מזגנים", alerts[0]["message"])
        self.assertEqual(alerts[0]["timestamp"][11:16], "10:30")  # 15 דקות אחרי הנתון האחרון (10:15), כמו ב-#41

    def test_no_alert_before_15_minutes(self):
        self.walk("10:00", "10:15", True)
        self.walk("10:20", "10:25", None)  # 10 דקות אחרי הנתון האחרון
        self.assertEqual(self.caretaker_alerts(), [])

    def test_silent_from_the_start_of_the_day(self):
        self.walk("10:00", "11:25", None)
        self.assertEqual(self.auto_offs(), [])
        self.assertEqual(len(self.caretaker_alerts()), 1)

    def test_after_the_lesson_still_not_turned_off(self):
        """גם אחרי סוף השיעור (BR-08) לא מכבים בלי נתון."""
        self.walk("10:00", "11:00", True)
        self.walk("11:05", "12:30", None)
        self.assertEqual(self.auto_offs(), [])

    def test_sensor_back_then_empty_room_works_again(self):
        self.walk("10:00", "10:15", True)
        self.walk("10:20", "10:40", None)
        results = self.walk("10:45", "11:05", False)  # החיישן חזר: החדר באמת ריק
        self.assertEqual(results["10:50"]["empty_room"], [["alert", ROOM]])
        self.assertEqual(results["11:00"]["empty_room"], [["off", f"{ROOM}-A"]])

    def test_sensor_fault_rule_off_alert_still_sent(self):
        """BR-18b (תקלת חיישן) כבוי במסך הכללים: ההתראה נשלחת מ-BR-18a."""
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-18b'")
        self.walk("10:00", "10:15", True)
        results = self.walk("10:20", "11:25", None)
        self.assertEqual(results["10:30"]["presence_sensor"], [["presence_sensor_silent", ROOM]])
        alerts = self.caretaker_alerts()
        self.assertEqual([a["type"] for a in alerts], ["presence_sensor_silent"])
        self.assertIn("לא מכבה מזגנים", alerts[0]["message"])
        self.assertEqual(self.auto_offs(), [])

    def test_new_alert_each_time_it_goes_silent(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-18b'")
        self.walk("10:00", "10:05", True)
        self.walk("10:10", "10:30", None)
        self.walk("10:35", "10:40", True)
        self.walk("10:45", "11:05", None)
        self.assertEqual(len(self.caretaker_alerts()), 2)

    def test_rule_off_no_alert_but_still_no_auto_off(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code IN ('BR-18a', 'BR-18b')")
        self.walk("10:00", "10:15", True)
        self.walk("10:20", "11:25", None)
        self.assertEqual(self.caretaker_alerts(), [])
        self.assertEqual(self.auto_offs(), [])


class TestWithSimulator(PresenceTestCase):
    """תנאי הסיום עם הסימולטור עצמו: `fault sensor 201 presence`."""

    def test_disconnected_sensor_in_simulator(self):
        sys.path.insert(0, str(SIMULATOR_DIR))
        try:
            from model import Simulation
        finally:
            sys.path.remove(str(SIMULATOR_DIR))
        sim = Simulation(datetime(2026, 12, 17, 9, 55), data="demo", seed=1)
        sim.command(f"{ROOM}-A", "on", setpoint=24)
        sim.set_fault("sensor", ROOM, "presence")  # החיישן מנותק
        for _ in range(95):  # 09:55 עד 11:30
            sim.step()
            if sim.now_min() % 5 == 0:
                msg = next(m for m in sim.readings() if m["room_id"] == ROOM)
                self.assertNotIn("presence", msg)
                res = self.client.post("/api/sensors/readings", json=msg)
                self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.auto_offs(), [])
        self.assertNotIn((f"{ROOM}-A", "off"), self.sent)
        self.assertTrue(any("לא מכבה מזגנים" in a["message"] for a in self.caretaker_alerts()))


if __name__ == "__main__":
    unittest.main()
