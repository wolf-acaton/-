"""Tests: a relay command reaches the simulator, and the AC's power and current really change (issue #11).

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

from relay_command import build_relay_command, send  # noqa: E402
from model import Simulation  # noqa: E402
from simulator import make_handler  # noqa: E402

KEY = "test-key"  # commands must be signed (#115)


class TestBuild(unittest.TestCase):
    def test_off(self):
        self.assertEqual(build_relay_command("101-A", "off"),
                         {"ac_id": "101-A", "action": "off", "channel": "relay"})

    def test_only_on_or_off(self):
        with self.assertRaises(ValueError):
            build_relay_command("101-A", "set")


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

    def amps(self, ac_id="101-A"):
        msg = next(m for m in self.sim.readings() if m["room_id"] == ac_id.split("-")[0])
        return next(a for a in msg["acs"] if a["ac_id"] == ac_id)["current_amps"]

    def run_minutes(self, n=5):
        for _ in range(n):
            self.sim.step()

    def test_relay_cuts_and_restores_power(self):
        self.sim.command("101-A", "on")
        self.run_minutes()
        self.assertGreater(self.amps(), 1)

        code, answer = send(self.url, build_relay_command("101-A", "off"), KEY)
        self.assertEqual(code, 200)
        self.assertEqual(answer, {"ac_id": "101-A", "sent": True, "channel": "relay"})
        self.run_minutes()
        self.assertEqual(self.amps(), 0.0)

        code, _ = send(self.url, build_relay_command("101-A", "on"), KEY)
        self.assertEqual(code, 200)
        self.sim.command("101-A", "on")  # power is back; turn the AC on
        self.run_minutes()
        self.assertGreater(self.amps(), 1)

    def test_refused_where_there_is_no_relay(self):
        code, answer = send(self.url, build_relay_command("101-B", "off"), KEY)
        self.assertEqual(code, 400)
        self.assertIn("relay", answer["error"])


if __name__ == "__main__":
    unittest.main()
