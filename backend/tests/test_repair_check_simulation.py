"""בדיקה אחרי תיקון (#45) מול הסימולטור (hardware/simulator), בלולאה סגורה. מתיקיית backend:
    python -m unittest tests.test_repair_check_simulation -v

101-A לא מקרר מ-08:00. בשעה 09:30 אב הבית מאשר את התקלה ורושם תיקון.
תיקון מוצלח: מנקים את התקלה בסימולטור, והמזגן מקרר שוב. תיקון כושל: התקלה נשארת בסימולטור.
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
from faults import apply_action, record_repair

SIMULATOR = Path(__file__).resolve().parents[2] / "hardware" / "simulator"
sys.path.insert(0, str(SIMULATOR))
from model import READING_EVERY_MIN, Simulation  # noqa: E402

DAY = datetime(2026, 7, 15)


class SimulatedRepair(unittest.TestCase):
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

    def repair_at_930(self, fixed):
        def run(sim):
            with connect(self.path) as conn:
                fault = conn.execute("SELECT id FROM faults WHERE ac_id = '101-A'").fetchone()
                caretaker = conn.execute("SELECT * FROM users WHERE role = 'caretaker' LIMIT 1").fetchone()
                apply_action(conn, fault["id"], "confirm", user=dict(caretaker))
                record_repair(conn, fault["id"], dict(caretaker), "הוחלף קבל", cost=450, technician="יוסי")
            if fixed:
                sim.clear_faults("101-A")
        return run

    def run_with_repair(self, fixed):
        events = [
            ("08:00", self.system_command("101-A")),
            ("08:00", lambda sim: sim.set_fault("not_cooling", "101-A")),
            ("09:30", self.repair_at_930(fixed)),
        ]
        self.run_day(1, "07:00", "11:00", events=events)
        with connect(self.path) as conn:
            fault = dict(conn.execute("SELECT * FROM faults WHERE ac_id = '101-A'").fetchone())
            last = conn.execute("SELECT action, note FROM fault_status_history WHERE fault_id = ? "
                                "ORDER BY id DESC LIMIT 1", (fault["id"],)).fetchone()
        return fault, dict(last)

    def test_successful_repair_closes_the_fault(self):
        fault, last = self.run_with_repair(fixed=True)
        self.assertEqual((fault["status"], fault["close_reason"]), ("closed", "fixed"))
        self.assertEqual(last["action"], "fix_verified")

    def test_failed_repair_reopens_the_fault(self):
        fault, last = self.run_with_repair(fixed=False)
        self.assertEqual((fault["status"], fault["reopened"]), ("open", 1))
        self.assertTrue(last["note"].startswith("התיקון לא הצליח"), last)


if __name__ == "__main__":
    unittest.main()
