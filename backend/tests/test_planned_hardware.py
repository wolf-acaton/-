"""החדרים האמיתיים עם החומרה המתוכננת (אישיו #49): python -m db.seed --planned-hardware."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from db.database import connect
from db.real_data import load_acs, load_rooms, planned_relays
from db.seed import seed

SIMULATOR = Path(__file__).resolve().parents[2] / "hardware" / "simulator"
sys.path.insert(0, str(SIMULATOR))
from rooms import build_rooms  # noqa: E402


class PlannedRelaysTest(unittest.TestCase):
    def ac(self, ac_id, room_id, is_main=None, control=None):
        return {"id": ac_id, "room_id": room_id, "is_main": is_main, "control_method": control}

    def test_main_ac_of_every_room(self):
        acs = [self.ac("1-A", "1"), self.ac("1-B", "1", is_main=1), self.ac("2-A", "2"), self.ac("2-B", "2")]
        rooms = [{"id": "1", "is_computer": False}, {"id": "2", "is_computer": False}]
        # חדר 1: הראשי לפי הסקר. חדר 2: אין ראשי, אז הראשון
        self.assertEqual(planned_relays(acs, rooms), {"1-B", "2-A"})

    def test_computer_room_gets_all(self):
        acs = [self.ac("4-A", "4"), self.ac("4-B", "4")]
        self.assertEqual(planned_relays(acs, [{"id": "4", "is_computer": True}]), {"4-A", "4-B"})

    def test_relay_from_the_survey_stays(self):
        acs = [self.ac("1-A", "1"), self.ac("1-B", "1", control="ir_relay")]
        self.assertEqual(planned_relays(acs, [{"id": "1", "is_computer": False}]), {"1-A", "1-B"})


class PlannedSeedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def acs(self, data):
        path, _ = seed(Path(self.tmp) / f"{data}.db", data=data, lessons_date="2026-07-15")
        with connect(path) as conn:
            return {r["id"]: dict(r) for r in conn.execute(
                "SELECT id, control_method, can_remote_power, has_current_sensor FROM acs")}

    def test_server_and_simulator_agree(self):
        server = {ac_id for ac_id, ac in self.acs("real_planned").items() if ac["has_current_sensor"]}
        sim = {a["id"] for r in build_rooms("real_planned") for a in r["acs"] if a["has_relay"]}
        self.assertEqual(server, sim)
        acs = load_acs()
        self.assertEqual(server, planned_relays(acs, load_rooms(acs)))

    def test_planned_acs_have_relay_and_current(self):
        for ac in self.acs("real_planned").values():
            if ac["has_current_sensor"]:
                self.assertEqual((ac["control_method"], ac["can_remote_power"]), ("ir_relay", 1))
            else:
                self.assertEqual(ac["can_remote_power"], 0)

    def test_every_room_has_one(self):
        acs = self.acs("real_planned")
        path = Path(self.tmp) / "real_planned.db"
        with connect(path) as conn:
            rooms = {r["room_id"] for r in conn.execute("SELECT room_id FROM acs WHERE has_current_sensor = 1")}
            all_rooms = {r["id"] for r in conn.execute("SELECT id FROM rooms")}
        self.assertEqual(rooms, all_rooms)
        self.assertTrue(acs)

    def test_plain_real_is_unchanged(self):
        acs = self.acs("real")
        self.assertFalse(any(ac["has_current_sensor"] for ac in acs.values()))
        self.assertEqual({a["has_relay"] for r in build_rooms("real") for a in r["acs"]}, {False})


if __name__ == "__main__":
    unittest.main()
