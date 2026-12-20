import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from auth.permissions import can_control_room, can_see_room
from db.database import connect
from db.seed import seed


class TestAuthAndPermissions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.path, _ = seed(Path(cls.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        cls.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(cls.path)
        from main import app
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        if cls.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = cls.old_db
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def login(self, username, password="1234"):
        res = self.client.post("/api/login", json={"username": username, "password": password})
        self.assertEqual(res.status_code, 200, res.text)
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def user_row(self, username):
        with connect(self.path) as conn:
            return dict(conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone())

    def room_row(self, room_id):
        with connect(self.path) as conn:
            return dict(conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone())

    def test_login_with_wrong_password_fails(self):
        res = self.client.post("/api/login", json={"username": "caretaker", "password": "wrong"})
        self.assertEqual(res.status_code, 401)

    def test_me_returns_the_role(self):
        res = self.client.get("/api/me", headers=self.login("secretary_h"))
        self.assertEqual(res.json()["role"], "secretary")

    def test_no_token_is_rejected(self):
        self.assertEqual(self.client.get("/api/rooms").status_code, 401)
        self.assertEqual(self.client.get("/api/rooms", headers={"Authorization": "Bearer fake.token"}).status_code, 401)

    def test_secretary_h_gets_only_floor_2(self):
        rooms = self.client.get("/api/rooms", headers=self.login("secretary_h")).json()
        grade_id = self.user_row("secretary_h")["grade_id"]
        with connect(self.path) as conn:
            expected = conn.execute("SELECT COUNT(*) n FROM rooms WHERE grade_id = ?", (grade_id,)).fetchone()["n"]
        self.assertGreater(len(rooms), 0)
        self.assertEqual(len(rooms), expected)
        self.assertEqual({r["floor"] for r in rooms}, {2})

    def test_secretary_h_blocked_from_floor_1_even_directly(self):
        res = self.client.get("/api/rooms/101", headers=self.login("secretary_h"))
        self.assertEqual(res.status_code, 403)

    def test_secretary_h_blocked_from_computer_rooms(self):
        res = self.client.get("/api/rooms/401", headers=self.login("secretary_h"))
        self.assertEqual(res.status_code, 403)

    def test_caretaker_and_management_see_everything(self):
        for username in ("caretaker", "management"):
            rooms = self.client.get("/api/rooms", headers=self.login(username)).json()
            with connect(self.path) as conn:
                total = conn.execute("SELECT COUNT(*) n FROM rooms").fetchone()["n"]
            self.assertEqual(len(rooms), total, username)

    def test_management_cannot_send_commands(self):
        management = self.user_row("management")
        for room_id in ("101", "205", "401"):
            self.assertTrue(can_see_room(management, self.room_row(room_id)))
            self.assertFalse(can_control_room(management, self.room_row(room_id)))
        rooms = self.client.get("/api/rooms", headers=self.login("management")).json()
        self.assertFalse(any(r["can_control"] for r in rooms))

    def test_secretary_controls_only_her_rooms(self):
        secretary = self.user_row("secretary_h")
        self.assertTrue(can_control_room(secretary, self.room_row("205")))
        self.assertFalse(can_control_room(secretary, self.room_row("101")))

    def test_caretaker_controls_everything(self):
        caretaker = self.user_row("caretaker")
        self.assertTrue(can_control_room(caretaker, self.room_row("101")))
        self.assertTrue(can_control_room(caretaker, self.room_row("401")))

    # ---------- החלפת סיסמה אישית (#126) ----------

    def test_change_own_password_and_login_with_new_one(self):
        headers = self.login("secretary_h")
        res = self.client.put("/api/me/password", json={
            "current_password": "1234", "new_password": "newpass1",
        }, headers=headers)
        self.assertEqual(res.status_code, 200, res.text)
        # הסיסמה הישנה כבר לא עובדת
        self.assertEqual(
            self.client.post("/api/login", json={"username": "secretary_h", "password": "1234"}).status_code, 401)
        # החדשה כן
        self.login("secretary_h", password="newpass1")
        # מחזירים למצב המקורי כדי לא להשפיע על בדיקות אחרות
        headers = self.login("secretary_h", password="newpass1")
        self.client.put("/api/me/password", json={
            "current_password": "newpass1", "new_password": "1234",
        }, headers=headers)

    def test_change_password_wrong_current_password_rejected(self):
        headers = self.login("caretaker")
        res = self.client.put("/api/me/password", json={
            "current_password": "wrong", "new_password": "newpass1",
        }, headers=headers)
        self.assertEqual(res.status_code, 401)
        # הסיסמה לא השתנתה
        self.login("caretaker", password="1234")

    def test_change_password_too_short_rejected(self):
        headers = self.login("caretaker")
        res = self.client.put("/api/me/password", json={
            "current_password": "1234", "new_password": "abc",
        }, headers=headers)
        self.assertEqual(res.status_code, 400)
        self.login("caretaker", password="1234")

    def test_change_password_requires_login(self):
        res = self.client.put("/api/me/password", json={
            "current_password": "1234", "new_password": "newpass1",
        })
        self.assertEqual(res.status_code, 401)


if __name__ == "__main__":
    unittest.main()
