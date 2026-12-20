"""זיהוי תקלות (#32) מול הסימולטור (hardware/simulator), בלולאה סגורה. מתיקיית backend:
    python -m unittest tests.test_fault_detection_simulation -v

כל 5 דקות של הסימולטור כל 38 החדרים שולחים קריאות לכתובת האמיתית /api/sensors/readings,
והפקודות שהשרת שולח מגיעות לסימולטור. כך בודקים את כל השרשרת, עם כל הכללים של חלק א' פועלים,
ובודקים גם שביום רגיל וחם, עם שלט ובנות שבאות והולכות, לא נפתח אף חשד שווא.
(כל טסט כאן לוקח כמה שניות.)
"""

import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from commands import send_command
from db.database import connect
from db.seed import seed

SIMULATOR = Path(__file__).resolve().parents[2] / "hardware" / "simulator"
sys.path.insert(0, str(SIMULATOR))
from model import READING_EVERY_MIN, Simulation  # noqa: E402

DAY = datetime(2026, 7, 15)


class SimulatedDay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY.date().isoformat())
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.old_transmit = commands.transmit
        commands.transmit = self.transmit
        from main import app
        self.client = TestClient(app)
        self.sim = None

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def transmit(self, payload, url):
        self.sim.command(payload["ac_id"], payload["action"], payload.get("setpoint"), payload.get("mode"),
                         payload.get("channel", "ir"))
        return True

    def run_day(self, seed_value, start, end, outside=(30, 38), events=()):
        """events: [(HH:MM, פונקציה שמקבלת את הסימולטור)]. מחזירה את החשדות שנפתחו: [(HH:MM, מזגן, סוג)]."""
        hh, mm = map(int, start.split(":"))
        self.sim = Simulation(DAY.replace(hour=hh, minute=mm), data="demo", seed=seed_value,
                              outside_min=outside[0], outside_max=outside[1])
        end_min = int(end[:2]) * 60 + int(end[3:])
        events = sorted(((int(t[:2]) * 60 + int(t[3:]), fn) for t, fn in events), key=lambda e: e[0])
        opened = []
        while self.sim.now_min() < end_min:
            self.sim.step()
            while events and events[0][0] <= self.sim.now_min():
                events.pop(0)[1](self.sim)
            if self.sim.now_min() % READING_EVERY_MIN:
                continue
            for message in self.sim.readings():
                res = self.client.post("/api/sensors/readings", json=message)
                self.assertEqual(res.status_code, 200, res.text)
                opened += [(self.sim.time_text(), f["ac_id"], f["kind"]) for f in res.json()["fault_suspects"]]
        return opened

    def ac_faults(self):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT ac_id, source, status, opened_at, description FROM faults WHERE kind = 'ac' ORDER BY id")]

    def system_command(self, ac_id):
        """המערכת שולחת פקודה: הדלקה אם המזגן כבוי בסימולטור, כיבוי אם הוא דולק.

        מקור "system" ולא "dashboard": פקודה מהלוח חוסמת את הכללים 60 דקות (BR-11, #40), וזה לא נבדק כאן.
        """
        def run(sim):
            action = "off" if sim.get_ac(ac_id).running else "on"
            with connect(self.path) as conn:
                send_command(conn, ac_id, action, "בדיקה מהסימולטור", "system")
        return run

    # ---------- טסטים ----------

    def test_broken_acs_are_found_and_nothing_else(self):
        events = [
            ("08:00", self.system_command("101-A")),
            ("08:00", lambda sim: sim.set_fault("not_cooling", "101-A")),
            ("08:00", lambda sim: sim.set_fault("not_responding", "103-A")),
            ("08:01", self.system_command("103-A")),
            ("08:00", lambda sim: sim.set_fault("sensor", "105")),  # כל החיישנים בחדר שותקים
        ]
        opened = self.run_day(1, "07:00", "11:00", events=events)
        faults = {f["ac_id"]: f for f in self.ac_faults()}
        self.assertEqual(sorted(faults), ["101-A", "103-A"], faults)
        self.assertEqual(opened[0][1:], ("101-A", "no_cooling"))
        self.assertTrue("08:20" <= opened[0][0] <= "08:30", opened)  # 20 דקות, ועד קריאה אחת אחרי
        # 103-A: שתי פקודות בלי תגובה (נבדק באימות הפקודה, לכן לא ברשימה של הזיהוי הרציף)
        self.assertIn("פקודות", faults["103-A"]["description"])
        self.assertLessEqual(faults["103-A"]["opened_at"], f"{DAY.date()}T08:15:00")
        self.assertEqual({f["status"] for f in faults.values()}, {"suspect"})
        self.assertEqual({f["source"] for f in faults.values()}, {"auto"})

    def test_normal_hot_day_has_no_false_suspects(self):
        self.run_day(2, "06:30", "17:00", outside=(30, 38))
        self.assertEqual(self.ac_faults(), [])

    def test_normal_mild_day_has_no_false_suspects(self):
        self.run_day(3, "06:30", "17:00", outside=(18, 26))
        self.assertEqual(self.ac_faults(), [])


if __name__ == "__main__":
    unittest.main()
