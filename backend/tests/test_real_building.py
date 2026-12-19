"""The whole system on the real building (data/acs.csv), edge cases included.

A full simulated day goes through the server's own code: the simulator's readings are saved
like the API saves them, commands go back to the simulator, the night shutdown runs,
and then every screen's data (room state, faults, savings, permissions, alerts) is built.
No FastAPI needed, so it runs everywhere.
"""

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

SIMULATOR = Path(__file__).resolve().parents[2] / "hardware" / "simulator"
sys.path.insert(0, str(SIMULATOR))

import commands  # noqa: E402
from computer_room_protection import run_computer_room_protection  # noqa: E402
from alerts import CARETAKER, GRADE_SECRETARY, MANAGEMENT, create_alert, is_evening_for_room  # noqa: E402
from auth.permissions import can_control_room, can_see_room, visible_rooms_sql  # noqa: E402
from db.database import connect  # noqa: E402
from db.real_data import load_acs  # noqa: E402
from db.seed import seed  # noqa: E402
from decision_log import get_decisions, get_work_hours  # noqa: E402
from faults import apply_action, create_fault, get_fault, list_faults  # noqa: E402
from model import Simulation  # noqa: E402
from night_shutdown import run_night_shutdown  # noqa: E402
from room_state import rooms_state  # noqa: E402
from savings import savings_report  # noqa: E402
from sensor_readings import save_message  # noqa: E402

DAY = "2026-12-17"


def user(conn, username):
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


class TestRealBuildingDay(unittest.TestCase):
    """One school day, 07:00-23:30, on the real building."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.path, _ = seed(Path(cls.tmp) / "test.db", data="demo", lessons_date=DAY)
        cls.sim = Simulation(datetime.fromisoformat(f"{DAY}T07:00:00"), seed=3)
        cls.sent = []
        cls.night_actions = []
        cls.protection = []
        cls.rejected = []

        def to_simulator(payload, url):
            cls.sent.append(payload)
            cls.sim.command(payload["ac_id"], payload["action"], payload.get("setpoint"),
                            payload.get("mode"), payload.get("channel", "ir"))
            return True

        with mock.patch.object(commands, "transmit", to_simulator), \
                mock.patch.dict("os.environ", {"AKLIMA_DB": str(cls.path)}):
            with connect(cls.path) as conn:
                while cls.sim.now_min() < 23 * 60 + 30:
                    cls.sim.step()
                    if cls.sim.now_min() % 5:
                        continue
                    stamp = cls.sim.clock.isoformat(timespec="seconds")
                    # exactly what POST /api/sensors/readings does with every message
                    for msg in cls.sim.readings():
                        save_message(conn, msg)
                        commands.process_reading(conn, msg["room_id"], msg["timestamp"])
                        cls.night_actions += run_night_shutdown(conn, msg["timestamp"])
                        cls.protection += run_computer_room_protection(conn, msg["room_id"], msg["timestamp"])
                    # the caretaker turns an AC off from the dashboard, in rooms of every shape
                    if stamp.endswith("T12:00:00"):
                        for ac_id in ("2C03-A", "3C01-F", "120-D", "412-B"):
                            commands.send_command(conn, ac_id, "off", "בדיקה", "dashboard",
                                                  user_id=user(conn, "caretaker")["id"])
                    if stamp.endswith("T12:05:00"):
                        for ac_id in ("101-A", "4C03-A"):
                            try:
                                commands.send_command(conn, ac_id, "relay_off", "בדיקה", "dashboard")
                            except commands.CommandError as e:
                                cls.rejected.append((ac_id, str(e)))

    def conn(self):
        return connect(self.path)

    # ----- readings -----

    def test_every_room_sent_all_day(self):
        with self.conn() as conn:
            rooms = conn.execute("SELECT COUNT(DISTINCT room_id) n FROM sensor_readings").fetchone()["n"]
            acs = conn.execute("SELECT COUNT(DISTINCT ac_id) n FROM sensor_readings "
                               "WHERE ac_id IS NOT NULL").fetchone()["n"]
        self.assertEqual((rooms, acs), (93, 168))

    def test_no_current_without_a_contactor(self):
        with self.conn() as conn:
            n = conn.execute("SELECT COUNT(*) n FROM sensor_readings WHERE current_amps IS NOT NULL").fetchone()["n"]
        self.assertEqual(n, 0)

    # ----- commands -----

    def test_dashboard_commands_reached_the_simulator(self):
        reached = {p["ac_id"] for p in self.sent if p["action"] == "off"}
        self.assertTrue({"2C03-A", "3C01-F", "120-D", "412-B"} <= reached)

    def test_relay_refused_with_no_contactor(self):
        self.assertEqual([a for a, _ in self.rejected], ["101-A", "4C03-A"])
        self.assertFalse(any(p.get("channel") == "relay" for p in self.sent))

    def test_night_shutdown_sends_ir_only(self):
        with self.conn() as conn:
            relays = conn.execute("SELECT COUNT(*) n FROM commands WHERE channel = 'relay'").fetchone()["n"]
        self.assertEqual(relays, 0)
        self.assertTrue(all(action in ("off", "on", "set") for _, action in self.night_actions))

    # ----- screens -----

    def test_every_room_state_builds(self):
        with self.conn() as conn:
            rooms = conn.execute("SELECT * FROM rooms ORDER BY id").fetchall()
            states = rooms_state(conn, rooms)
        self.assertEqual(len(states), 93)
        by_id = {s["id"]: s for s in states}
        self.assertEqual(by_id["2C03"]["name"], "תפוח")
        self.assertIsNone(by_id["101"]["name"])
        self.assertEqual(len(by_id["3C01"]["acs"]), 6)
        for s in states:
            self.assertGreater(len(s["acs"]), 0, s["id"])
            for ac in s["acs"]:
                self.assertIsNone(ac["is_main"])
                self.assertIsNone(ac["power_connected"])   # no relay, so not known
                self.assertIsInstance(ac["needs_check"], bool)
        self.assertEqual([a["status"] for a in by_id["412"]["acs"] if a["id"] == "412-A"], ["faulty"])

    def test_savings_report_without_power(self):
        with self.conn() as conn:
            report = savings_report(conn)
        self.assertEqual(report["acs_total"], 168)

    def test_work_hours_and_log(self):
        with self.conn() as conn:
            hours = get_work_hours(conn, now=f"{DAY}T23:30:00")
            log = get_decisions(conn, ac_id="2C03-A", limit=10)
        self.assertEqual(len(hours), 168)
        self.assertTrue(all(h["work_hours"] >= 0 for h in hours))
        self.assertTrue(any(d["source"] == "dashboard" for d in log))


class TestRealBuildingRules(unittest.TestCase):
    """Permissions, faults and alerts on the real rooms (no day needed)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)

    def visible(self, conn, username):
        sql, params = visible_rooms_sql(user(conn, username))
        return {r["id"] for r in conn.execute(sql, params)}

    def test_who_sees_which_room(self):
        with connect(self.path) as conn:
            everything = self.visible(conn, "caretaker")
            d = self.visible(conn, "secretary_d")
            v = self.visible(conn, "secretary_v")
            self.assertEqual(len(everything), 93)
            self.assertEqual(self.visible(conn, "management"), everything)
            self.assertIn("101", d)
            self.assertNotIn("103", d)      # the principal's room: no grade
            self.assertNotIn("201", d)
            self.assertIn("301", v)
            self.assertNotIn("3C01", v)     # the grade's office, not a classroom
            self.assertFalse(d & v)
            office = conn.execute("SELECT * FROM rooms WHERE id = '103'").fetchone()
            self.assertFalse(can_see_room(user(conn, "secretary_d"), office))
            self.assertTrue(can_control_room(user(conn, "caretaker"), office))

    def test_faults_in_rooms_without_a_grade_and_with_a_name(self):
        with connect(self.path) as conn:
            caretaker = user(conn, "caretaker")
            a = create_fault(conn, "ac", "auto", "לא מקרר", ac_id="2C08-B")
            b = create_fault(conn, "sensor", "auto", "לא שולח", room_id="103", sensor="presence")
            self.assertTrue(a["created"] and b["created"])
            ids = {f["id"] for f in list_faults(conn)}
            self.assertTrue({a["id"], b["id"]} <= ids)
            # a secretary sees no fault outside her grade's classrooms
            sec = user(conn, "secretary_h")
            self.assertNotIn(a["id"], {f["id"] for f in list_faults(conn, grade_id=sec["grade_id"])})
            # the survey's fault on 412-A goes through the whole flow
            fault = list_faults(conn, ac_id="412-A")[0]
            apply_action(conn, fault["id"], "start_work", user=caretaker)
            self.assertEqual(get_fault(conn, fault["id"])["status"], "in_progress")

    def test_server_room_is_protected_like_a_computer_room(self):
        with connect(self.path) as conn:
            room = conn.execute("SELECT * FROM rooms WHERE id = '104'").fetchone()
            self.assertEqual((room["is_computer_room"], room["grade_id"]), (1, None))

    def test_alerts_for_rooms_without_a_grade(self):
        with connect(self.path) as conn:
            office = conn.execute("SELECT * FROM rooms WHERE id = '2C11'").fetchone()
            self.assertIn(is_evening_for_room(conn, office, f"{DAY}T20:00:00"), (True, False))
            ids = create_alert(conn, "test", "בדיקה", {CARETAKER, GRADE_SECRETARY, MANAGEMENT},
                               room_id="2C11", timestamp=f"{DAY}T10:00:00")
            self.assertTrue(ids)
            roles = {r["recipient_role"] for r in conn.execute("SELECT recipient_role FROM alerts")}
            self.assertNotIn("secretary", roles)   # no grade, so no secretary

    def test_message_for_an_ac_of_another_room_is_refused(self):
        from sensor_readings import ReadingError
        with connect(self.path) as conn:
            with self.assertRaises(ReadingError):
                save_message(conn, {"room_id": "2C03", "timestamp": f"{DAY}T10:00:00",
                                    "acs": [{"ac_id": "101-A"}]})
            with self.assertRaises(ReadingError):
                save_message(conn, {"room_id": "999", "timestamp": f"{DAY}T10:00:00"})
            # lowercase room code from a board is not silently accepted as another room
            with self.assertRaises(ReadingError):
                save_message(conn, {"room_id": "2c03", "timestamp": f"{DAY}T10:00:00"})


class TestSurveyEdgeCases(unittest.TestCase):
    """The survey file itself."""

    def write(self, text):
        path = Path(tempfile.mkdtemp()) / "acs.csv"
        path.write_text(text, encoding="utf-8")
        return path

    HEADER = "תג,חדר,קומה,מיקום בחדר,יצרן,דגם,שנה,הספק (kW),חדש או ישן,ראשי או משני,שיטת שליטה,WiFi,בדיקה אחרונה,הערות\n"

    def test_blank_rows_spaces_and_bom(self):
        path = self.write("\ufeff" + self.HEADER
                          + " AC-101-1 , 101 , א׳ ,, Tadiran ,,2021.0,,,,,,,\n"
                          + ",,,,,,,,,,,,,\n\n")
        [ac] = load_acs(path)
        self.assertEqual((ac["id"], ac["floor"], ac["year"], ac["manufacturer"]), ("101-A", 1, 2021, "Tadiran"))

    def test_duplicate_tag(self):
        from db.real_data import RealDataError
        path = self.write(self.HEADER + "AC-101-1,101,א',,,,,,,,,,,\n" * 2)
        with self.assertRaises(RealDataError):
            load_acs(path)

    def test_room_on_two_floors(self):
        from db.real_data import RealDataError, load_rooms
        path = self.write(self.HEADER + "AC-101-1,101,א',,,,,,,,,,,\nAC-101-2,101,ב',,,,,,,,,,,\n")
        with self.assertRaises(RealDataError):
            load_rooms(load_acs(path))

    def test_unknown_values_are_refused(self):
        from db.real_data import RealDataError
        for column, value in ((8, "בינוני"), (9, "שלישי"), (6, "שנה שעברה")):
            cells = ["AC-101-1", "101", "א'"] + [""] * 11
            cells[column] = value
            path = self.write(self.HEADER + ",".join(cells) + "\n")
            with self.assertRaises(RealDataError, msg=value):
                load_acs(path)

    def test_csv_matches_the_excel(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl is not installed")
        from db.real_data import CSV_PATH, XLSX_PATH, xlsx_to_csv
        fresh = Path(tempfile.mkdtemp()) / "acs.csv"
        xlsx_to_csv(XLSX_PATH, fresh)
        self.assertEqual(load_acs(fresh), load_acs(CSV_PATH))


if __name__ == "__main__":
    unittest.main()
