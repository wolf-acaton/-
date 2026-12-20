"""Tests: a room obeys only commands signed by the server (issue #115).

Run from the repo root:  python -m unittest discover -s hardware/room-node/tools -v
"""

import importlib.util
import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "simulator"))

import command_auth  # noqa: E402
from model import Simulation  # noqa: E402
from relay_command import build_relay_command, send  # noqa: E402
from send_command import build_command, send_command  # noqa: E402
from simulator import make_handler  # noqa: E402

# The server's own code, loaded by its path so that the two folders do not mix
_spec = importlib.util.spec_from_file_location(
    "command_signature", os.path.join(HERE, "..", "..", "..", "backend", "command_signature.py"))
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)

KEYS = {"101": "test-key-101", "102": "test-key-102"}
BODY = b'{"ac_id": "101-A", "action": "off"}'
NOW = 1766221200
# Calculated with openssl, not with our code:
#   printf '1766221200\n{"ac_id": "101-A", "action": "off"}' | openssl dgst -sha256 -hmac test-key-101
EXPECTED = "6d3a88f38c95d46a87955420ea3d959acc82dabaf98c7c0d68284b3993b6b333"


class TestSignature(unittest.TestCase):
    def test_server_and_simulator_calculate_the_same_command_key(self):
        # printf 'command:101' | openssl dgst -sha256 -hmac test-secret
        expected = "2b0e89f3028d77b856c6a90d7a72e902353d80ee62589286dec203a655cb3adb"
        self.assertEqual(server.command_key("101", "test-secret"), expected)
        self.assertEqual(command_auth.command_key("101", "test-secret"), expected)
        self.assertNotEqual(server.command_key("102", "test-secret"), expected)
        for secret in (None, ""):
            with self.assertRaises(ValueError):
                server.command_key("101", secret)

    def test_server_and_simulator_calculate_the_same(self):
        expected = {"X-Aklima-Time": str(NOW), "X-Aklima-Signature": EXPECTED}
        self.assertEqual(server.signed_headers("test-key-101", BODY, now=NOW), expected)
        self.assertEqual(command_auth.signed_headers("test-key-101", BODY, now=NOW), expected)

    def test_server_does_not_sign_without_a_key(self):
        for key in (None, ""):
            with self.assertRaises(ValueError):
                server.signed_headers(key, BODY)

    def test_valid_for_one_minute(self):
        headers = server.signed_headers("test-key-101", BODY, now=NOW)
        for now in (NOW, NOW + 60, NOW - 60):
            self.assertIsNone(command_auth.command_error("test-key-101", headers, BODY, now=now))
        for now in (NOW + 61, NOW - 61):
            self.assertIn("too old", command_auth.command_error("test-key-101", headers, BODY, now=now))

    def test_strange_headers_are_refused(self):
        good = server.signed_headers("test-key-101", BODY, now=NOW)
        for change in ({"X-Aklima-Time": ""}, {"X-Aklima-Time": "abc"}, {"X-Aklima-Time": "-5"},
                       {"X-Aklima-Time": "\u0661\u0662"}, {"X-Aklima-Time": "9" * 5000},
                       {"X-Aklima-Signature": ""}, {"X-Aklima-Signature": "\u05d0"}):
            self.assertIsNotNone(command_auth.command_error("test-key-101", {**good, **change}, BODY, now=NOW))


class TestSimulatorObeysOnlyTheServer(unittest.TestCase):
    def setUp(self):
        self.sim = Simulation(datetime(2026, 6, 15, 9, 0), data="demo", seed=1)
        control = {"speed": 0, "paused": True, "quit": False}
        handler = make_handler(self.sim, threading.Lock(), control, room_key=KEYS.get)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.ac = self.sim.get_ac("101-A")

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()

    def post(self, command, headers=None):
        data = command if isinstance(command, bytes) else json.dumps(command).encode("utf-8")
        req = urllib.request.Request(self.url + "/command", data=data, method="POST", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            with e:
                return e.code

    def test_command_from_the_server_is_done(self):
        data = json.dumps({"ac_id": "101-A", "action": "on"}).encode("utf-8")
        self.assertEqual(self.post(data, server.signed_headers("test-key-101", data)), 200)
        self.assertTrue(self.ac.on)

    def test_not_signed(self):
        self.assertEqual(self.post({"ac_id": "101-A", "action": "on"}), 401)
        self.assertFalse(self.ac.on)

    def test_wrong_key_and_key_of_another_room(self):
        data = json.dumps({"ac_id": "101-A", "action": "on"}).encode("utf-8")
        for key in ("guess", "test-key-102"):
            self.assertEqual(self.post(data, server.signed_headers(key, data)), 401)
        self.assertFalse(self.ac.on)

    def test_changed_command(self):
        """Somebody takes a real "off" and changes it to "on"."""
        real = json.dumps({"ac_id": "101-A", "action": "off"}).encode("utf-8")
        changed = json.dumps({"ac_id": "101-A", "action": "on"}).encode("utf-8")
        self.assertEqual(self.post(changed, server.signed_headers("test-key-101", real)), 401)
        self.assertFalse(self.ac.on)

    def test_recorded_command_sent_again_later(self):
        data = json.dumps({"ac_id": "101-A", "action": "on"}).encode("utf-8")
        old = server.signed_headers("test-key-101", data, now=time.time() - 90)
        self.assertEqual(self.post(data, old), 401)
        renewed = {**old, "X-Aklima-Time": str(int(time.time()))}  # only the time was changed
        self.assertEqual(self.post(data, renewed), 401)
        self.assertFalse(self.ac.on)

    def test_relay_needs_a_signature_too(self):
        self.assertEqual(self.post({"ac_id": "101-A", "action": "off", "channel": "relay"}), 401)
        self.assertTrue(self.ac.relay_closed)

    def test_room_without_a_key_and_unknown_ac(self):
        for ac_id in ("103-A", "999-Z", None, ["101-A"]):
            data = json.dumps({"ac_id": ac_id, "action": "on"}).encode("utf-8")
            self.assertEqual(self.post(data, server.signed_headers("test-key-101", data)), 401)
        self.assertEqual(self.post(b'["not", "a", "command"]'), 401)
        self.assertFalse(self.sim.get_ac("103-A").on)

    def test_the_tools_sign_with_key(self):
        code, _ = send_command(self.url, build_command("101-A", "on"), key="test-key-101")
        self.assertEqual(code, 200)
        self.assertTrue(self.ac.on)
        code, _ = send(self.url, build_relay_command("101-A", "off"), key="test-key-101")
        self.assertEqual(code, 200)
        self.assertFalse(self.ac.relay_closed)
        code, answer = send_command(self.url, build_command("101-A", "on"))
        self.assertEqual((code, answer["error"]), (401, "the command is not signed"))


if __name__ == "__main__":
    unittest.main()
