"""השרת חותם על כל פקודה שהוא שולח ללוח (#115). כאן נשלחות פקודות אמיתיות ללוח מדומה."""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import commands
from command_signature import SIGNATURE_HEADER, TIME_HEADER, signature
from db.database import connect
from db.seed import seed
from device_keys import SECRET_ENV, command_key, device_key


class TestCommandSigning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.received, self.answer = [], 200
        test = self

        class Board(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                test.received.append((body, self.headers.get(TIME_HEADER), self.headers.get(SIGNATURE_HEADER)))
                self.send_response(test.answer)
                self.end_headers()

            def log_message(self, *args):
                pass

        board = ThreadingHTTPServer(("127.0.0.1", 0), Board)
        threading.Thread(target=board.serve_forever, daemon=True).start()
        self.addCleanup(board.server_close)
        self.addCleanup(board.shutdown)
        env = mock.patch.dict(os.environ, {"AKLIMA_DB": str(path), SECRET_ENV: "test-secret",
                                           "AKLIMA_HARDWARE_URL": f"http://127.0.0.1:{board.server_port}"})
        env.start()
        self.addCleanup(env.stop)

    def send(self, ac_id, action):
        with connect() as conn:
            return commands.send_command(conn, ac_id, action, "בדיקה", "dashboard")

    def assert_signed(self, message, room_id):
        body, stamp, given = message
        self.assertEqual(given, signature(command_key(room_id), stamp, body))
        self.assertLess(abs(time.time() - int(stamp)), 10)

    def test_every_command_is_signed_with_the_key_of_its_room(self):
        for ac_id, action in (("101-A", "on"), ("101-A", "relay_off"), ("202-B", "off")):
            self.assertTrue(self.send(ac_id, action)["delivered"])
            self.assert_signed(self.received[-1], ac_id.split("-")[0])

    def test_commands_sent_after_the_database_is_saved(self):
        with commands.deferred_send(), connect() as conn:
            for ac_id in ("101-A", "202-B"):
                commands.send_command(conn, ac_id, "off", "בדיקה", "system")
            self.assertEqual(self.received, [])
        self.assertEqual(len(self.received), 2)
        for message in self.received:
            self.assert_signed(message, "101" if b"101-A" in message[0] else "202")

    def test_command_sent_again_gets_a_new_signature(self):
        self.send("101-A", "on")
        with connect() as conn:
            conn.execute("UPDATE commands SET sent_at = '2026-12-17T09:00:00'")
            conn.execute("DELETE FROM sensor_readings")
            stamp = "2026-12-17T09:05:00"
            conn.execute("INSERT INTO sensor_readings (room_id, timestamp, temperature) VALUES ('101', ?, 29)", (stamp,))
            conn.execute("INSERT INTO sensor_readings (room_id, ac_id, timestamp, temperature, current_amps) "
                         "VALUES ('101', '101-A', ?, 29, 0)", (stamp,))
            with mock.patch("time.time", return_value=time.time() + 300):
                self.assertEqual([r for _, r in commands.verify_commands(conn, "101", stamp)], ["resent"])
        (first, t1, _), (second, t2, given) = self.received
        first, resent = json.loads(first), json.loads(second)
        self.assertNotEqual(first.pop("nonce"), resent.pop("nonce"))
        self.assertEqual(first, resent)
        self.assertGreaterEqual(int(t2) - int(t1), 300)
        self.assertEqual(given, signature(command_key("101"), t2, second))

    def test_two_equal_commands_in_the_same_second_are_not_a_recording(self):
        """למשל שליחה חוזרת של כיבוי וגם כיבוי הלילה, באותה קריאה. הלוח דוחה חתימה שכבר ראה."""
        with mock.patch("time.time", return_value=time.time()):
            self.send("101-A", "off")
            self.send("101-A", "off")
        (_, t1, signature1), (_, t2, signature2) = self.received
        self.assertEqual(t1, t2)
        self.assertNotEqual(signature1, signature2)

    def test_command_key_is_not_the_key_sent_with_the_readings(self):
        self.assertNotEqual(command_key("101"), device_key("101"))
        self.assertNotEqual(command_key("101"), command_key("102"))

    def test_board_that_refuses(self):
        self.answer = 401
        with self.assertLogs("uvicorn.error", "WARNING"):
            self.assertFalse(self.send("101-A", "on")["delivered"])

    def test_without_a_secret_nothing_is_sent(self):
        with mock.patch.dict(os.environ), self.assertLogs("uvicorn.error", "WARNING"):
            os.environ.pop(SECRET_ENV)
            self.assertFalse(self.send("101-A", "on")["delivered"])
        self.assertEqual(self.received, [])


if __name__ == "__main__":
    unittest.main()
