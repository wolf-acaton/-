"""Tests: the real controller and the simulator speak the same language.

Run from the repo root:  python -m unittest discover -s hardware/room-node/tools -v
"""

import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "simulator"))

from check_server import PATH, Handler, describe, validate  # noqa: E402
from model import Simulation  # noqa: E402

# Exactly what main.cpp sends for room 101 (see the comment at the top of main.cpp).
CONTROLLER_MESSAGE = {
    "controller_id": "esp32-101",
    "room_id": "101",
    "timestamp": "2026-12-17T09:30:00",
    "command_url": "http://192.168.1.31:8100",
    "presence": True,
    "room_temp": 25.4,
    "acs": [{"ac_id": "101-A", "temp_near_ac": 14.2}, {"ac_id": "101-B", "temp_near_ac": 26.0}],
}


class TestSameFormatAsSimulator(unittest.TestCase):
    def test_every_simulator_message_is_valid(self):
        sim = Simulation(datetime(2026, 6, 15, 9, 0), data="demo", seed=1)
        for _ in range(30):
            sim.step()
        messages = sim.readings()
        self.assertEqual(len(messages), 38)
        for msg in messages:
            self.assertEqual(validate(msg), [], msg)

    def test_controller_uses_the_simulator_keys(self):
        sim = Simulation(datetime(2026, 6, 15, 9, 0), data="demo", seed=1)
        sim_msg = next(m for m in sim.readings() if m["room_id"] == "101")
        # The board adds "command_url" (where to send IR commands, issue #10); the backend ignores
        # unknown fields, so everything else must be exactly the simulator's keys.
        self.assertEqual(set(CONTROLLER_MESSAGE) - {"command_url"}, set(sim_msg))
        self.assertEqual([a["ac_id"] for a in CONTROLLER_MESSAGE["acs"]],
                         [a["ac_id"] for a in sim_msg["acs"]])
        self.assertEqual(validate(CONTROLLER_MESSAGE), [])


class TestValidate(unittest.TestCase):
    def test_missing_sensors_are_allowed(self):
        msg = {"controller_id": "esp32-101", "room_id": "101", "acs": [{"ac_id": "101-A"}]}
        self.assertEqual(validate(msg), [])
        self.assertIn("presence sensor MISSING", describe(msg))
        self.assertIn("101-A: sensor MISSING", describe(msg))

    def test_wrong_types_are_reported(self):
        msg = dict(CONTROLLER_MESSAGE, presence="yes", room_id=101)
        problems = validate(msg)
        self.assertTrue(any("presence" in p for p in problems))
        self.assertTrue(any("room_id" in p for p in problems))

    def test_cold_air_means_cooling(self):
        line = describe(CONTROLLER_MESSAGE)
        self.assertIn("101-A: 14.2C (cold air, cooling)", line)
        self.assertIn("101-B: 26.0C (off)", line)


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}{PATH}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def post(self, body):
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_good_message_200(self):
        self.assertEqual(self.post(CONTROLLER_MESSAGE), 200)

    def test_bad_message_400(self):
        self.assertEqual(self.post({"room_id": "101"}), 400)


if __name__ == "__main__":
    unittest.main()
