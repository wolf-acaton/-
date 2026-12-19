import os
import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import commands
import faults
from db.database import connect
from db.seed import seed

DAY = "2026-12-17"


class TestSensorHealth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", lessons_date=DAY)
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: True
        # התזכורות על תקלות (#42) רצות לפי שעון השרת. כאן השעון הוא של הקריאות המדומות,
        # אחרת תקלה מ-DAY נראית ישנה ומקבלת תזכורת שהבדיקות לא מצפות לה.
        self.clock = f"{DAY}T00:00:00"
        self.old_now = faults._now
        faults._now = lambda: self.clock
        with connect(self.path) as conn:
            conn.execute("DELETE FROM lessons")
            # בלי שיעורים, נוכחות בחדר מפעילה את BR-08 (#43) ושולחת התראת "נוכחות בלי שיעור".
            # הבדיקות כאן על תקינות החיישנים, ולכן הכלל כבוי.
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-08'")
            conn.execute("UPDATE acs SET has_current_sensor = 1 WHERE id = '101-A'")
            conn.execute("UPDATE acs SET has_current_sensor = 0 WHERE id = '101-B'")
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        commands.transmit = self.old_transmit
        faults._now = self.old_now
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def send(self, hhmm, room="101", presence=True, room_temp=25.0, a_temp=25.0, a_amps=0.05,
             b_temp=25.0, skip=()):
        self.clock = f"{DAY}T{hhmm}:00"
        message = {"room_id": room, "timestamp": self.clock, "presence": presence,
                   "room_temp": room_temp, "acs": []}
        if room == "101":
            message["acs"] = [
                {"ac_id": "101-A", "temp_near_ac": a_temp, "current_amps": a_amps},
                {"ac_id": "101-B", "temp_near_ac": b_temp},
            ]
        else:
            message["acs"] = [{"ac_id": f"{room}-A", "temp_near_ac": 25.0},
                              {"ac_id": f"{room}-B", "temp_near_ac": 25.0}]
        for key in skip:
            if key in message:
                message[key] = None
        res = self.client.post("/api/sensors/readings", json=message)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["sensor_faults"]

    def faults(self):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT kind, room_id, sensor, ac_id, status FROM faults ORDER BY id")]

    def ac_status(self, ac_id):
        with connect(self.path) as conn:
            return conn.execute("SELECT status FROM acs WHERE id = ?", (ac_id,)).fetchone()["status"]

    def times(self, start, end):
        h, m = map(int, start.split(":"))
        eh, em = map(int, end.split(":"))
        while (h, m) <= (eh, em):
            yield f"{h:02d}:{m:02d}"
            m += 5
            h, m = h + m // 60, m % 60

    def test_done_criteria(self):
        self.send("10:00")
        results = {t: self.send(t, b_temp=None) for t in self.times("10:05", "10:20")}
        self.assertEqual(results["10:10"], [])
        self.assertEqual(results["10:15"], [["sensor_fault", "101", "temp:101-B"]])
        self.assertEqual(self.faults(), [{"kind": "sensor", "room_id": "101", "sensor": "temp:101-B",
                                          "ac_id": None, "status": "suspect"}])
        self.assertEqual(self.ac_status("101-B"), "ok")

    def test_caretaker_gets_an_alert(self):
        self.send("10:00")
        for t in self.times("10:05", "10:15"):
            self.send(t, presence=None)
        with connect(self.path) as conn:
            # רק התראות תקלת חיישן: תזכורות (#42, לפי שעון השרת) ו"נוכחות בלי שיעור" (#43, אין שיעורים) הן נושא אחר
            alerts = [dict(r) for r in conn.execute(
                "SELECT type, recipient_role FROM alerts WHERE type = 'sensor_fault'")]
        self.assertEqual(alerts, [{"type": "sensor_fault", "recipient_role": "caretaker"}])

    def test_no_double_fault(self):
        self.send("10:00")
        for t in self.times("10:05", "10:45"):
            self.send(t, room_temp=None)
        self.assertEqual(len(self.faults()), 1)

    def test_sensor_that_never_sent(self):
        for t in self.times("10:00", "10:15"):
            self.send(t, a_amps=None)
        self.assertEqual([f["sensor"] for f in self.faults()], ["current:101-A"])
        self.assertEqual(self.ac_status("101-A"), "ok")

    def test_current_only_where_there_is_a_current_sensor(self):
        for t in self.times("10:00", "10:30"):
            self.send(t)
        self.assertEqual(self.faults(), [])

    def test_silent_controller_is_found_from_another_room(self):
        self.send("10:00", room="102")
        for t in self.times("10:00", "10:15"):
            self.send(t)
        self.assertEqual([(f["room_id"], f["sensor"]) for f in self.faults()], [("102", "controller")])

    def test_room_that_never_sent_is_ignored(self):
        for t in self.times("10:00", "10:30"):
            self.send(t)
        self.assertEqual([f for f in self.faults() if f["room_id"] != "101"], [])

    def test_current_says_off_but_air_is_cold(self):
        results = {t: self.send(t, a_temp=16.0, a_amps=0.05) for t in self.times("10:00", "10:15")}
        self.assertEqual(results["10:10"], [])
        self.assertEqual(results["10:15"], [["sensor_fault", "101", "current:101-A"]])
        self.assertEqual(self.ac_status("101-A"), "ok")

    def test_current_says_on_without_cold_air_is_not_a_sensor_fault(self):
        for t in self.times("10:00", "10:30"):
            self.send(t, a_temp=25.0, a_amps=9.5)
        self.assertEqual([f for f in self.faults() if f["kind"] == "sensor"], [])
        # זה חשד לתקלת מזגן (#32): המדחס עובד 30 דקות והאוויר לא קר
        self.assertEqual([f for f in self.faults() if f["kind"] == "ac"],
                         [{"kind": "ac", "room_id": "101", "sensor": None, "ac_id": "101-A", "status": "suspect"}])

    def test_rule_turned_off(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-18b'")
        self.send("10:00")
        for t in self.times("10:05", "10:30"):
            self.send(t, b_temp=None)
        self.assertEqual(self.faults(), [])


if __name__ == "__main__":
    unittest.main()
