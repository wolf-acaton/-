"""Tests: an IR command reaches the simulator, and the AC really changes (issue #10).

Run from the repo root:  python -m unittest discover -s hardware/room-node/tools -v
"""

import os
import sys
import threading
import unittest
from datetime import datetime
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "simulator"))

from send_command import build_command, send_command  # noqa: E402
from model import Simulation  # noqa: E402
from simulator import make_handler  # noqa: E402

KEY = "test-key"  # commands must be signed (#115)


class TestBuildCommand(unittest.TestCase):
    def test_on(self):
        self.assertEqual(build_command("101-A", "on"), {"ac_id": "101-A", "action": "on", "channel": "ir"})

    def test_set_with_setpoint_and_mode(self):
        body = build_command("101-A", "set", setpoint=23, mode="cool")
        self.assertEqual(body["setpoint"], 23)
        self.assertEqual(body["mode"], "cool")

    def test_bad_action(self):
        with self.assertRaises(ValueError):
            build_command("101-A", "toggle")


class TestAgainstSimulator(unittest.TestCase):
    """The board answers like the simulator, so the same command must work on the simulator."""

    def setUp(self):
        self.sim = Simulation(datetime(2026, 6, 15, 9, 0), data="demo", seed=1)
        control = {"speed": 0, "paused": True, "quit": False}
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.sim, threading.Lock(), control, lambda room: KEY))
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()

    def ac(self, ac_id):
        return next(a for a in self.sim.acs if a.id == ac_id) if isinstance(self.sim.acs, list) \
            else self.sim.acs[ac_id]

    def test_on_then_off(self):
        code, answer = send_command(self.url, build_command("101-A", "on"), KEY)
        self.assertEqual(code, 200)
        self.assertEqual(answer, {"ac_id": "101-A", "sent": True, "channel": "ir"})
        self.assertTrue(self.ac("101-A").on)

        code, _ = send_command(self.url, build_command("101-A", "off"), KEY)
        self.assertEqual(code, 200)
        self.assertFalse(self.ac("101-A").on)

    def test_set_temperature(self):
        send_command(self.url, build_command("101-A", "on"), KEY)
        code, _ = send_command(self.url, build_command("101-A", "set", setpoint=22), KEY)
        self.assertEqual(code, 200)
        self.assertEqual(self.ac("101-A").setpoint, 22)

    def test_air_gets_cold_after_on(self):
        """What the server will check after a command (spec 6.6): the air next to the AC."""
        send_command(self.url, build_command("101-A", "on"), KEY)
        for _ in range(10):
            self.sim.step()
        msg = next(m for m in self.sim.readings() if m["room_id"] == "101")
        near = next(a for a in msg["acs"] if a["ac_id"] == "101-A")["temp_near_ac"]
        self.assertLess(near, msg["room_temp"] - 4)

    def test_unknown_ac_is_refused(self):
        code, answer = send_command(self.url, build_command("999-Z", "on"), KEY)
        self.assertEqual(code, 401)  # the simulator has all the rooms: an unknown AC has no room, so no key
        self.assertIn("error", answer)


if __name__ == "__main__":
    unittest.main()
