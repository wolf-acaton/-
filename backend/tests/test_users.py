import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from db.database import connect
from db.seed import seed


class TestUsers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        from main import app
        self.client = TestClient(app)
        self.admin = self.login("caretaker", "1234")

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def login(self, username, password):
        res = self.client.post("/api/login", json={"username": username, "password": password})
        if res.status_code != 200:
            return None
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def grade_id(self, name):
        with connect(self.path) as conn:
            return conn.execute("SELECT id FROM grades WHERE name = ?", (name,)).fetchone()["id"]

    def my_id(self):
        return self.client.get("/api/me", headers=self.admin).json()["id"]

    def create(self, **fields):
        data = {"name": "דבורה שטרן", "username": "dvora", "password": "abcd",
                "role": "secretary", "grade_id": self.grade_id("ה׳")}
        data.update(fields)
        return self.client.post("/api/users", json=data, headers=self.admin)

    def test_list_has_no_passwords(self):
        res = self.client.get("/api/users", headers=self.admin)
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(len(body["users"]), 5)
        self.assertEqual(len(body["grades"]), 3)
        self.assertNotIn("password_hash", body["users"][0])

    def test_new_secretary_sees_only_her_grade(self):
        res = self.create()
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual(res.json()["grade_name"], "ה׳")
        headers = self.login("dvora", "abcd")
        self.assertIsNotNone(headers)
        rooms = self.client.get("/api/rooms", headers=headers).json()
        floors = {r["floor"] for r in rooms}
        self.assertEqual(floors, {2})
        self.assertEqual(self.client.get("/api/users", headers=headers).status_code, 403)

    def test_only_caretaker_manages_users(self):
        for username in ("secretary_d", "management"):
            headers = self.login(username, "1234")
            self.assertEqual(self.client.get("/api/users", headers=headers).status_code, 403)
            res = self.client.post("/api/users", headers=headers, json={
                "name": "x", "username": "xyz", "password": "abcd", "role": "caretaker"})
            self.assertEqual(res.status_code, 403)

    def test_username_must_be_free(self):
        self.assertEqual(self.create(username="secretary_d").status_code, 409)

    def test_secretary_needs_a_grade(self):
        self.assertEqual(self.create(grade_id=None).status_code, 400)
        self.assertEqual(self.create(grade_id=999).status_code, 400)

    def test_other_roles_get_no_grade(self):
        res = self.create(role="management", username="board2")
        self.assertEqual(res.status_code, 201, res.text)
        self.assertIsNone(res.json()["grade_id"])

    def test_bad_input_is_rejected(self):
        self.assertEqual(self.create(password="12").status_code, 400)
        self.assertEqual(self.create(username="דבורה").status_code, 400)
        self.assertEqual(self.create(name="  ").status_code, 400)
        self.assertEqual(self.create(role="admin").status_code, 400)

    def test_deactivated_user_cannot_log_in(self):
        user_id = self.create().json()["id"]
        res = self.client.put(f"/api/users/{user_id}", json={"is_active": False}, headers=self.admin)
        self.assertFalse(res.json()["is_active"])
        self.assertIsNone(self.login("dvora", "abcd"))

    def test_deactivation_ends_an_open_session(self):
        user_id = self.create().json()["id"]
        headers = self.login("dvora", "abcd")
        self.client.put(f"/api/users/{user_id}", json={"is_active": False}, headers=self.admin)
        self.assertEqual(self.client.get("/api/me", headers=headers).status_code, 401)

    def test_reactivate(self):
        user_id = self.create().json()["id"]
        self.client.put(f"/api/users/{user_id}", json={"is_active": False}, headers=self.admin)
        self.client.put(f"/api/users/{user_id}", json={"is_active": True}, headers=self.admin)
        self.assertIsNotNone(self.login("dvora", "abcd"))

    def test_change_grade_changes_what_she_sees(self):
        user_id = self.create().json()["id"]
        self.client.put(f"/api/users/{user_id}", json={"grade_id": self.grade_id("ו׳")},
                        headers=self.admin)
        headers = self.login("dvora", "abcd")
        floors = {r["floor"] for r in self.client.get("/api/rooms", headers=headers).json()}
        self.assertEqual(floors, {3})

    def test_reset_password(self):
        user_id = self.create().json()["id"]
        self.client.put(f"/api/users/{user_id}", json={"password": "new-pass"}, headers=self.admin)
        self.assertIsNone(self.login("dvora", "abcd"))
        self.assertIsNotNone(self.login("dvora", "new-pass"))

    def test_caretaker_cannot_lock_herself_out(self):
        me = self.my_id()
        res = self.client.put(f"/api/users/{me}", json={"is_active": False}, headers=self.admin)
        self.assertEqual(res.status_code, 400)
        res = self.client.put(f"/api/users/{me}", json={"role": "management"}, headers=self.admin)
        self.assertEqual(res.status_code, 400)
        res = self.client.put(f"/api/users/{me}", json={"name": "יהודה שרטר החדש"}, headers=self.admin)
        self.assertEqual(res.status_code, 200)

    def test_email_for_urgent_alerts(self):
        # מייל לא חובה; אפשר להוסיף, לשנות ולמחוק (#121)
        res = self.create(email="  dvora@school.test ")
        self.assertEqual(res.status_code, 201, res.text)
        user_id = res.json()["id"]
        self.assertEqual(res.json()["email"], "dvora@school.test")
        res = self.client.put(f"/api/users/{user_id}", json={"name": "דבורה"}, headers=self.admin)
        self.assertEqual(res.json()["email"], "dvora@school.test")  # שינוי אחר לא מוחק את המייל
        res = self.client.put(f"/api/users/{user_id}", json={"email": ""}, headers=self.admin)
        self.assertIsNone(res.json()["email"])
        self.assertIsNone(self.create(username="no_mail").json()["email"])

    def test_bad_email_is_rejected(self):
        for email in ("not-an-email", "a@b", "a b@c.org", "x" * 120 + "@c.org"):
            self.assertEqual(self.create(email=email).status_code, 400, email)
        user_id = self.create().json()["id"]
        res = self.client.put(f"/api/users/{user_id}", json={"email": "bad"}, headers=self.admin)
        self.assertEqual(res.status_code, 400)

    def test_unknown_user(self):
        res = self.client.put("/api/users/9999", json={"name": "x"}, headers=self.admin)
        self.assertEqual(res.status_code, 404)


if __name__ == "__main__":
    unittest.main()
