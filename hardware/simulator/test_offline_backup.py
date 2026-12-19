"""Tests for the backup without a server (issue #16). Run from this folder:  python -m unittest -v"""

import unittest
from datetime import datetime, timedelta

from model import Simulation
from room_backup import OFFLINE_AFTER_MIN, current_night
from simulator import run_command

DAY = datetime(2026, 6, 15)
# Demo building: 101-A has a relay + current sensor, 101-B has neither. 401 is a computer room.


def settings(room_id, computer_room=False, **changes):
    """A "backup" answer like the server sends (backend/offline_backup.py)."""
    night = {"active": True, "closing_time": "22:00", "closing_exceptions": {}, "reconnect_time": "06:00",
             "except_computer_rooms": True, "auto_restart_check_min": 15, "done_for_night": None,
             "disconnected": []}
    night.update(changes.pop("night", {}))
    protection = {"active": True, "on_at": 30, "off_at": 28, "active_from": "00:00", "active_until": "00:00",
                  "turned_on": []}
    protection.update(changes.pop("protection", {}))
    return {"server_time": "", "computer_room": computer_room, "monitoring_only": False,
            "night_shutdown": night, "protection": protection,
            "acs": [{"ac_id": f"{room_id}-A", "main": True, "faulty": False},
                    {"ac_id": f"{room_id}-B", "main": False, "faulty": False}],
            **changes}


class BackupTest(unittest.TestCase):
    def start(self, hhmm, room_id="101", answered_min_before=OFFLINE_AFTER_MIN, **changes):
        """A simulation at hhmm. The server last answered room_id `answered_min_before` minutes ago."""
        h, m = map(int, hhmm.split(":"))
        self.sim = Simulation(DAY.replace(hour=h, minute=m), data="demo", seed=1)
        self.backup = self.sim.backups[room_id]
        answer = {"backup": settings(room_id, computer_room=room_id.startswith("4"), **changes)}
        sent_at = self.sim.clock - timedelta(minutes=answered_min_before)
        self.sim.server_answered({"room_id": room_id, "timestamp": sent_at.isoformat()}, answer)
        return self.sim

    def run_until(self, hhmm, day=0):
        h, m = map(int, hhmm.split(":"))
        end = DAY.replace(hour=h, minute=m) + timedelta(days=day)
        while self.sim.clock < end:
            self.sim.step()

    def reported(self):
        return [(r["ac_id"], r["why"], r["timestamp"][11:16]) for r in self.backup.report]


class TestNightShutdown(BackupTest):
    def test_offline_at_closing_turns_off_then_disconnects(self):
        sim = self.start("21:50")
        for ac in sim.rooms["101"].acs:
            ac.on = True
        self.run_until("22:05")
        self.assertFalse(any(ac.on for ac in sim.rooms["101"].acs))
        self.assertFalse(sim.acs["101-A"].relay_closed)  # verified by its current sensor
        self.assertTrue(sim.acs["101-B"].relay_closed)   # no relay
        self.assertEqual(self.reported(), [("101-A", "closing", "22:00"), ("101-B", "closing", "22:00"),
                                           ("101-A", "disconnect", "22:03")])

    def test_nothing_while_the_server_answers(self):
        sim = self.start("21:50", answered_min_before=0)
        sim.acs["101-A"].on = True
        for minute in range(15):  # the server answers every 5 minutes
            sim.step()
            if minute % 5 == 0:
                sim.server_answered({"room_id": "101", "timestamp": sim.clock.isoformat()},
                                    {"backup": settings("101")})
        self.assertTrue(sim.acs["101-A"].on)
        self.assertEqual(self.backup.report, [])

    def test_server_stops_right_before_closing(self):
        """The server answered at 21:58: the controller waits OFFLINE_AFTER_MIN, then catches up."""
        sim = self.start("21:58", answered_min_before=0)
        sim.acs["101-A"].on = True
        self.run_until("22:07")
        self.assertTrue(sim.acs["101-A"].on)
        self.run_until("22:09")
        self.assertFalse(sim.acs["101-A"].on)

    def test_not_twice_in_one_night(self):
        self.start("22:30", night={"done_for_night": "2026-06-15T22:00:00"})
        self.sim.acs["101-A"].on = True  # someone turned it on after the server's closing
        self.run_until("22:40")
        self.assertTrue(self.sim.acs["101-A"].on)
        self.assertEqual(self.backup.report, [])

    def test_still_running_is_tried_again_then_reported(self):
        sim = self.start("21:59")
        sim.acs["101-A"].on = True
        sim.acs["101-A"].not_responding = True  # ignores the IR "off"
        self.run_until("22:10")
        self.assertTrue(sim.acs["101-A"].relay_closed)  # not disconnected
        self.assertEqual([(ac, why, t) for ac, why, t in self.reported() if ac == "101-A"],
                         [("101-A", "closing", "22:00"), ("101-A", "closing_failed", "22:06")])

    def test_second_try_works(self):
        sim = self.start("21:59")
        sim.acs["101-A"].on = True
        sim.acs["101-A"].not_responding = True
        self.run_until("22:02")
        sim.acs["101-A"].not_responding = False  # the second "off" at 22:03 works
        self.run_until("22:10")
        self.assertIn(("101-A", "disconnect", "22:06"), self.reported())

    def test_computer_room_is_turned_off_but_not_disconnected(self):
        sim = self.start("21:59", room_id="401")
        sim.acs["401-A"].on = True
        self.run_until("22:10")
        self.assertFalse(sim.acs["401-A"].on)
        self.assertTrue(sim.acs["401-A"].relay_closed)

    def test_closing_exception(self):
        self.start("21:59", night={"closing_exceptions": {"2026-06-15": "23:30"}})
        self.sim.acs["101-A"].on = True
        self.run_until("22:10")
        self.assertTrue(self.sim.acs["101-A"].on)

    def test_rule_off(self):
        self.start("21:59", night={"active": False})
        self.sim.acs["101-A"].on = True
        self.run_until("22:10")
        self.assertTrue(self.sim.acs["101-A"].on)

    def test_morning_reconnect_and_auto_restart(self):
        """The server disconnected 101-A at night and then stopped. At 06:00 the controller reconnects it."""
        sim = self.start("05:55", night={"disconnected": ["101-A"], "done_for_night": "2026-06-14T22:00:00"})
        ac = sim.acs["101-A"]
        ac.relay_closed = False
        self.run_until("06:00")
        self.assertTrue(ac.relay_closed)
        ac.on = True  # Auto Restart when the power came back
        sim.step()
        self.assertFalse(ac.on)
        self.assertEqual(self.reported(), [("101-A", "reconnect", "06:00"), ("101-A", "auto_restart", "06:01")])

    def test_no_clock_no_night_shutdown(self):
        self.start("21:59")
        self.sim.acs["101-A"].on = True
        for _ in range(10):
            self.sim.clock += timedelta(minutes=1)
            self.backup.step(self.sim.clock, clock_ok=False)
        self.assertTrue(self.sim.acs["101-A"].on)

    def test_night_after_midnight(self):
        night = settings("101", night={"closing_time": "01:00"})["night_shutdown"]
        self.assertIsNone(current_night(night, datetime(2026, 6, 15, 23, 0)))
        self.assertEqual(current_night(night, datetime(2026, 6, 16, 1, 30))[0], datetime(2026, 6, 16, 1, 0))


class TestComputerRoomProtection(BackupTest):
    def hot_empty_room(self, temp=30.5, **changes):
        self.start("12:00", room_id="401", **changes)
        room = self.sim.rooms["401"]
        room.temp, room.presence = temp, False
        self.sim.schedule["401"] = []  # nobody comes in
        return room

    def test_hot_empty_room_turns_on_the_main_ac(self):
        self.hot_empty_room()
        self.sim.step()
        self.assertTrue(self.sim.acs["401-A"].on)
        self.assertFalse(self.sim.acs["401-B"].on)
        self.assertEqual(self.reported()[0][:2], ("401-A", "hot"))

    def test_faulty_main_ac(self):
        changes = settings("401", computer_room=True)
        changes["acs"][0]["faulty"] = True
        self.hot_empty_room(acs=changes["acs"])
        self.sim.step()
        self.assertTrue(self.sim.acs["401-B"].on)

    def test_turned_off_when_it_cools(self):
        room = self.hot_empty_room()
        self.sim.step()
        room.temp = 27.9
        self.sim.step()
        self.assertFalse(self.sim.acs["401-A"].on)
        self.assertEqual([why for _, why, _ in self.reported()], ["hot", "cooled"])

    def test_girls_in_the_room(self):
        room = self.hot_empty_room()
        self.sim.schedule["401"] = [(0, 24 * 60, "study")]
        self.sim.step()
        self.assertTrue(room.presence)
        self.assertFalse(self.sim.acs["401-A"].on)

    def test_would_do_does_not_protect_from_the_night_shutdown(self):
        self.start("21:58", room_id="401", monitoring_only=True, protection={"turned_on": ["401-A"]})
        self.sim.schedule["401"] = []
        self.run_until("22:01")
        self.assertIn(("401-A", "closing", "22:00"), self.reported())

    def test_monitoring_only_reports_but_does_nothing(self):
        self.hot_empty_room(monitoring_only=True)
        self.sim.step()
        self.assertFalse(self.sim.acs["401-A"].on)
        self.assertTrue(self.backup.report[0]["would_do"])

    def test_night_shutdown_skips_the_protected_ac(self):
        self.start("21:58", room_id="401", protection={"turned_on": ["401-A"]})
        self.sim.acs["401-A"].on = True
        self.sim.rooms["401"].temp = 29.5
        self.sim.schedule["401"] = []
        self.run_until("22:05")
        # The night shutdown skipped 401-A and turned off only 401-B. BR-10 turns 401-A off at 28°.
        self.assertEqual([(ac, why) for ac, why, _ in self.reported()][:1], [("401-B", "closing")])
        self.assertNotIn(("401-A", "closing"), [(ac, why) for ac, why, _ in self.reported()])


class TestReport(BackupTest):
    def test_report_goes_with_the_next_message_and_is_cleared(self):
        sim = self.start("21:59")
        self.run_until("22:01")
        msg = next(m for m in sim.readings() if m["room_id"] == "101")
        self.assertEqual(len(msg["offline_actions"]), 2)
        sim.server_answered(msg, {"backup": settings("101")})
        self.assertEqual(self.backup.report, [])
        self.assertNotIn("offline_actions", next(m for m in sim.readings() if m["room_id"] == "101"))

    def test_console_command(self):
        self.start("21:59")
        self.assertIn("OFFLINE", run_command(self.sim, "backup 101", {}))
        self.assertIn("no settings", run_command(self.sim, "backup 201", {}))


if __name__ == "__main__":
    unittest.main()
