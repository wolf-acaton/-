"""Tests for the simulator. Run from this folder:  python -m unittest -v"""

import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

from model import SimError, Simulation
from simulator import Sender, run_command


def new_sim(hhmm="09:00"):
    h, m = map(int, hhmm.split(":"))
    return Simulation(datetime(2026, 6, 15, h, m), seed=1, data="demo")


def run_minutes(sim, minutes):
    for _ in range(minutes):
        sim.step()


def room_msg(sim, room_id):
    return next((m for m in sim.readings() if m["room_id"] == room_id), None)


class TestBuilding(unittest.TestCase):
    def test_38_rooms_76_acs(self):
        sim = new_sim()
        self.assertEqual(len(sim.rooms), 38)
        self.assertEqual(len(sim.acs), 76)

    def test_full_school_day_runs(self):
        sim = new_sim("07:00")
        readings = 0
        while sim.now_min() < 23 * 60:
            sim.step()
            if sim.now_min() % 5 == 0:
                readings += len(sim.readings())
        self.assertEqual(readings, 38 * 192)  # every room, every 5 minutes, 16 hours


class TestRealBuilding(unittest.TestCase):
    """The real building from the survey (data/acs.csv) - the same rooms and ACs as the server."""

    def test_real_rooms_and_acs(self):
        sim = Simulation(datetime(2026, 6, 15, 9, 0), seed=1)
        self.assertEqual(len(sim.rooms), 102)
        self.assertEqual(len(sim.acs), 183)
        self.assertIn("2C03", sim.rooms)          # a room with a name ("תפוח") and no number
        self.assertIn("120-D", sim.acs)           # AC-120-4 -> 120-D
        self.assertEqual(sim.rooms["4C05"].kind, "computer")
        self.assertEqual(sim.rooms["103"].kind, "other")   # the principal's room: no lessons

    def test_real_day_runs(self):
        sim = Simulation(datetime(2026, 6, 15, 7, 0), seed=1)
        while sim.now_min() < 16 * 60:
            sim.step()
        self.assertEqual(len(sim.readings()), 102)


class TestCommands(unittest.TestCase):
    def test_ac_cools_the_room(self):
        sim = new_sim("12:00")
        room = sim.rooms["101"]
        room.temp = 30
        sim.command("101-A", "on", setpoint=24)
        run_minutes(sim, 40)
        self.assertLess(room.temp, 25.5)

    def test_off_command(self):
        sim = new_sim()
        sim.command("101-A", "on")
        sim.command("101-A", "off")
        self.assertFalse(sim.acs["101-A"].on)

    def test_relay_cuts_power(self):
        sim = new_sim()
        sim.command("101-A", "on")
        sim.command("101-A", "off", channel="relay")
        run_minutes(sim, 5)
        msg = room_msg(sim, "101")
        self.assertEqual(msg["acs"][0]["current_amps"], 0.0)

    def test_relay_only_where_there_is_one(self):
        sim = new_sim()
        with self.assertRaises(SimError):
            sim.command("101-B", "off", channel="relay")


class TestFaults(unittest.TestCase):
    def test_not_cooling(self):
        sim = new_sim("12:00")
        room = sim.rooms["101"]
        room.temp = 28
        run_command(sim, "fault cooling 101-A", {})
        sim.command("101-A", "on", setpoint=24)
        sim.rooms["101"].acs[1].on = False
        run_minutes(sim, 20)
        msg = room_msg(sim, "101")
        self.assertGreater(room.temp, 27.5)                    # temperature did not drop
        self.assertGreater(msg["acs"][0]["current_amps"], 5)   # but the AC draws current

    def test_not_responding(self):
        sim = new_sim()
        run_command(sim, "fault noresponse 101-A", {})
        sim.command("101-A", "on")
        self.assertFalse(sim.acs["101-A"].on)
        sim.remote("101-A", "on")
        self.assertFalse(sim.acs["101-A"].on)

    def test_sensor_stops_sending(self):
        sim = new_sim()
        run_command(sim, "fault sensor 101 presence", {})
        run_command(sim, "fault sensor 102 temp:102-A", {})
        run_command(sim, "fault sensor 103", {})
        msgs = {m["room_id"]: m for m in sim.readings()}
        self.assertNotIn("presence", msgs["101"])
        self.assertIn("room_temp", msgs["101"])
        self.assertNotIn("temp_near_ac", msgs["102"]["acs"][0])
        self.assertNotIn("103", msgs)

    def test_clear(self):
        sim = new_sim()
        run_command(sim, "fault cooling 101-A", {})
        run_command(sim, "fault sensor 101", {})
        run_command(sim, "clear 101", {})
        self.assertEqual(sim.active_faults(), [])

    def test_bad_commands_give_a_message(self):
        sim = new_sim()
        self.assertIn("error", run_command(sim, "fault cooling 999-Z", {}))
        self.assertIn("error", run_command(sim, "fault sensor 101 banana", {}))
        self.assertIn("unknown command", run_command(sim, "dance", {}))


class TestLeaveAndBack(unittest.TestCase):
    """כל הבנות יוצאות באמצע שיעור וחוזרות (לדמו, #49)."""

    def sim_in_lesson(self):
        sim = Simulation(datetime(2026, 6, 15, 8, 5), seed=1, data="demo",
                         schedule={"101": [(8 * 60, 8 * 60 + 45, "lesson")]})
        sim.step()
        return sim

    def test_leave_empties_the_room_during_a_lesson(self):
        sim = self.sim_in_lesson()
        self.assertTrue(room_msg(sim, "101")["presence"])
        run_command(sim, "leave 101", {})
        run_minutes(sim, 5)
        self.assertFalse(room_msg(sim, "101")["presence"])

    def test_back_returns_while_the_lesson_continues(self):
        sim = self.sim_in_lesson()
        sim.leave("101")
        run_minutes(sim, 5)
        run_command(sim, "back 101", {})
        run_minutes(sim, 1)
        self.assertTrue(room_msg(sim, "101")["presence"])

    def test_back_after_the_lesson_stays_empty(self):
        sim = self.sim_in_lesson()
        sim.leave("101")
        run_minutes(sim, 50)
        sim.back("101")
        run_minutes(sim, 1)
        self.assertFalse(room_msg(sim, "101")["presence"])

    def test_leave_needs_a_room(self):
        self.assertIn("error", run_command(self.sim_in_lesson(), "leave", {}))


class TestDeviceKey(unittest.TestCase):
    """#114: every reading carries the key of its own room, derived from the server's secret."""

    def send(self, secret):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                received.append(self.headers.get("X-Aklima-Key"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        sender = Sender(f"http://127.0.0.1:{server.server_port}", device_secret=secret)
        sender._send([{"room_id": "101"}, {"room_id": "102"}])
        server.shutdown()
        return received

    def test_each_room_sends_its_own_key(self):
        from rooms import load_backend_module
        keys = load_backend_module("aklima_device_keys", "device_keys.py")
        self.assertEqual(self.send("demo-secret"),
                         [keys.device_key("101", "demo-secret"), keys.device_key("102", "demo-secret")])

    def test_no_secret_no_key(self):
        self.assertEqual(self.send(None), [None, None])


if __name__ == "__main__":
    unittest.main()
