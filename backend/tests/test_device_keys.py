import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import device_keys
from db.database import connect
from db.seed import seed
from device_keys import KEY_HEADER, SECRET_ENV, device_key
from tests.test_sensors import message

URL = "/api/sensors/readings"


class TestDeviceKey(unittest.TestCase):
    def test_same_room_same_key_other_room_other_key(self):
        self.assertEqual(device_key("101", "s"), device_key("101", "s"))
        self.assertNotEqual(device_key("101", "s"), device_key("102", "s"))
        self.assertNotEqual(device_key("101", "s"), device_key("101", "other secret"))

    def test_no_secret_no_key(self):
        with mock.patch.dict(os.environ, clear=False):
            os.environ.pop(SECRET_ENV, None)
            with self.assertRaises(device_keys.MissingSecret):
                device_key("101")
            self.assertFalse(device_keys.key_matches("101", "anything"))


class TestReadingsNeedKey(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        env = mock.patch.dict(os.environ, {"AKLIMA_DB": str(path), SECRET_ENV: "test-secret"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        from main import app
        self.client = TestClient(app)  # הלקוח הרגיל: לא מוסיף מפתח לבד

    def post(self, key=None, room="101"):
        headers = {KEY_HEADER: key} if key else {}
        return self.client.post(URL, json=message(room, "2026-12-17T12:00:00"), headers=headers)

    def saved_rows(self):
        with connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM sensor_readings").fetchone()[0]

    def test_right_key_is_saved(self):
        before = self.saved_rows()
        self.assertEqual(self.post(device_key("101")).status_code, 200)
        self.assertGreater(self.saved_rows(), before)

    def test_no_key_is_rejected_and_not_saved(self):
        before = self.saved_rows()
        self.assertEqual(self.post().status_code, 401)
        self.assertEqual(self.saved_rows(), before)

    def test_key_of_another_room_is_rejected_and_not_saved(self):
        before = self.saved_rows()
        self.assertEqual(self.post(device_key("102")).status_code, 401)
        self.assertEqual(self.saved_rows(), before)

    def test_non_ascii_key_is_rejected_not_an_error(self):
        self.assertEqual(self.post("מפתח-שגוי".encode("utf-8")).status_code, 401)

    def test_server_without_secret_rejects_everything(self):
        key = device_key("101")
        with mock.patch.dict(os.environ):
            os.environ.pop(SECRET_ENV)
            self.assertEqual(self.post(key).status_code, 401)


if __name__ == "__main__":
    unittest.main()
