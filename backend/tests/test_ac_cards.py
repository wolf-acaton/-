"""בדיקות לעריכת כרטיס מזגן ולהוספת מזגן (אישיו #35)."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from db.database import connect
from db.seed import seed


class CardTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def headers(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        self.assertEqual(res.status_code, 200, res.text)
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def ac(self, ac_id):
        with connect(self.path) as conn:
            return dict(conn.execute("SELECT * FROM acs WHERE id = ?", (ac_id,)).fetchone())


class TestEdit(CardTestCase):
    def test_caretaker_edits(self):
        res = self.client.put("/api/acs/AC-101-1", headers=self.headers("caretaker"),
                              json={"model": "Platinum 24", "year": 2023, "power_kw": 3.5,
                                    "position_in_room": "ליד הלוח", "control_method": "ir_relay"})
        self.assertEqual(res.status_code, 200, res.text)
        card = res.json()
        self.assertEqual((card["model"], card["year"], card["power_kw"]), ("Platinum 24", 2023, 3.5))
        self.assertTrue(card["can_remote_power"])
        self.assertTrue(card["can_edit"])

    def test_only_changed_fields_change(self):
        before = self.ac("101-A")
        self.client.put("/api/acs/AC-101-1", headers=self.headers("caretaker"), json={"model": "X"})
        after = self.ac("101-A")
        self.assertEqual(after["model"], "X")
        self.assertEqual(after["manufacturer"], before["manufacturer"])
        self.assertEqual(after["work_hours"], before["work_hours"])

    def test_others_cannot_edit(self):
        for user in ("management", "secretary_d"):
            res = self.client.put("/api/acs/AC-101-1", headers=self.headers(user), json={"model": "X"})
            self.assertEqual(res.status_code, 403)
        self.assertNotEqual(self.ac("101-A")["model"], "X")

    def test_card_says_who_can_edit(self):
        self.assertFalse(self.client.get("/api/acs/AC-101-1", headers=self.headers("management")).json()["can_edit"])
        self.assertFalse(self.client.get("/api/acs/AC-101-1", headers=self.headers("secretary_d")).json()["can_edit"])

    def test_bad_values(self):
        h = self.headers("caretaker")
        for body in ({"year": 1900}, {"power_kw": -1}, {"power_kw": "a lot"}, {"control_method": "wifi"},
                     {"is_main": "yes"}, {"color": "red"}, {"tag": "AC-101-9"}, {"room_id": "102"},
                     {"model": "x" * 101}):
            res = self.client.put("/api/acs/AC-101-1", headers=h, json=body)
            self.assertEqual(res.status_code, 400, body)

    def test_year_not_a_real_number(self):
        """NaN ו-Infinity עוברים ב-JSON של Python. צריך 400, לא שגיאת שרת."""
        h = {**self.headers("caretaker"), "Content-Type": "application/json"}
        for body in ('{"year": NaN}', '{"year": Infinity}'):
            res = self.client.put("/api/acs/AC-101-1", headers=h, content=body)
            self.assertEqual(res.status_code, 400, body)
        res = self.client.post("/api/acs", headers=h, content='{"room_id": "101", "year": NaN}')
        self.assertEqual(res.status_code, 400)

    def test_unknown_ac(self):
        res = self.client.put("/api/acs/AC-999-1", headers=self.headers("caretaker"), json={"model": "X"})
        self.assertEqual(res.status_code, 404)

    def test_empty_value_clears_it(self):
        self.client.put("/api/acs/AC-101-1", headers=self.headers("caretaker"), json={"year": None, "model": ""})
        ac = self.ac("101-A")
        self.assertIsNone(ac["year"])
        self.assertIsNone(ac["model"])

    def test_choose_main(self):
        res = self.client.put("/api/acs/AC-101-2", headers=self.headers("caretaker"), json={"is_main": True})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((self.ac("101-A")["is_main"], self.ac("101-B")["is_main"]), (0, 1))

    def test_room_keeps_a_main(self):
        res = self.client.put("/api/acs/AC-101-1", headers=self.headers("caretaker"), json={"is_main": False})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.ac("101-A")["is_main"], 1)


class TestAdd(CardTestCase):
    def test_add_with_next_tag(self):
        res = self.client.post("/api/acs", headers=self.headers("caretaker"),
                               json={"room_id": "101", "manufacturer": "Tadiran", "year": 2025, "is_new": True})
        self.assertEqual(res.status_code, 201, res.text)
        card = res.json()
        self.assertEqual((card["tag"], card["id"]), ("AC-101-3", "101-C"))
        self.assertEqual(card["manufacturer"], "Tadiran")
        self.assertFalse(card["is_main"])
        self.assertEqual(card["work_hours"], 0)
        self.assertEqual(card["faults"], [])

    def test_add_with_tag_and_as_main(self):
        res = self.client.post("/api/acs", headers=self.headers("caretaker"),
                               json={"room_id": "102", "tag": "ac-102-5", "is_main": True})
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual(res.json()["tag"], "AC-102-5")
        self.assertEqual(self.ac("102-E")["is_main"], 1)
        self.assertEqual(self.ac("102-A")["is_main"], 0)

    def test_first_ac_in_room_is_main(self):
        with connect(self.path) as conn:
            conn.execute("DELETE FROM sensor_readings")
            conn.execute("DELETE FROM decisions WHERE ac_id IN ('103-A', '103-B')")
            conn.execute("DELETE FROM acs WHERE room_id = '103'")
        res = self.client.post("/api/acs", headers=self.headers("caretaker"), json={"room_id": "103"})
        self.assertEqual(res.status_code, 201, res.text)
        self.assertTrue(res.json()["is_main"])

    def test_bad_new_ac(self):
        h = self.headers("caretaker")
        for body in ({}, {"room_id": "999"}, {"room_id": "101", "tag": "AC-102-3"},
                     {"room_id": "101", "tag": "AC-101-1"}, {"room_id": "101", "tag": "hello"},
                     {"room_id": "101", "year": 3000}):
            res = self.client.post("/api/acs", headers=h, json=body)
            self.assertEqual(res.status_code, 400, body)

    def test_only_caretaker_adds(self):
        res = self.client.post("/api/acs", headers=self.headers("management"), json={"room_id": "101"})
        self.assertEqual(res.status_code, 403)

    def test_new_ac_appears_in_list(self):
        h = self.headers("caretaker")
        self.client.post("/api/acs", headers=h, json={"room_id": "101"})
        tags = [a["tag"] for a in self.client.get("/api/acs", headers=h).json()]
        self.assertIn("AC-101-3", tags)


class TestHistoryLabels(CardTestCase):
    def test_fault_history_has_labels(self):
        from faults import create_fault
        with connect(self.path) as conn:
            create_fault(conn, kind="ac", ac_id="101-A", room_id="101", source="auto",
                         description="הטמפרטורה לא ירדה")
        card = self.client.get("/api/acs/AC-101-1", headers=self.headers("caretaker")).json()
        self.assertEqual(len(card["faults"]), 1)
        for entry in card["faults"][0]["history"]:
            self.assertIn("to_label", entry)


if __name__ == "__main__":
    unittest.main()
