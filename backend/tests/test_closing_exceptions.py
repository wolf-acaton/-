import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from api.settings import closing_time_for
from db.database import connect
from db.seed import seed

VIEWERS = ("secretary_d", "secretary_h", "secretary_v", "management")
TODAY = "2026-12-17"     # השעון של המערכת בבדיקות: הקריאה האחרונה של החיישנים
TOMORROW = "2026-12-18"
YESTERDAY = "2026-12-16"


class TestClosingExceptions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=TODAY)
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        with connect(self.path) as conn:
            conn.execute("INSERT INTO sensor_readings (timestamp, room_id) VALUES (?, '101')",
                         (f"{TODAY}T09:00:00",))
        from main import app
        self.client = TestClient(app)
        self.logged_in = {}

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def login(self, username):
        if username not in self.logged_in:
            res = self.client.post("/api/login", json={"username": username, "password": "1234"})
            self.logged_in[username] = {"Authorization": f"Bearer {res.json()['token']}"}
        return self.logged_in[username]

    def add(self, body, username="caretaker"):
        return self.client.post("/api/closing-exceptions", json=body, headers=self.login(username))

    def edit(self, day, body, username="caretaker"):
        return self.client.put(f"/api/closing-exceptions/{day}", json=body, headers=self.login(username))

    def remove(self, day, username="caretaker"):
        return self.client.delete(f"/api/closing-exceptions/{day}", headers=self.login(username))

    def listed(self, username="caretaker"):
        res = self.client.get("/api/closing-exceptions", headers=self.login(username))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def in_db(self):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM closing_exceptions ORDER BY date")]

    def insert_old(self, day, closing_time="20:00"):
        with connect(self.path) as conn:
            conn.execute("INSERT INTO closing_exceptions (date, closing_time) VALUES (?, ?)", (day, closing_time))

    def closing_time(self, day):
        with connect(self.path) as conn:
            return closing_time_for(conn, date.fromisoformat(day))

    def assert_rejected(self, res, status=400):
        self.assertEqual(res.status_code, status, res.text)
        self.assertRegex(res.json()["detail"], "[א-ת]")  # הודעה בעברית

    # ---------- הפונקציה האחת לשעת הסגירה ----------

    def test_day_without_exception_uses_the_setting(self):
        self.assertEqual(self.closing_time(TOMORROW), "22:00")

    def test_exception_applies_only_to_its_day(self):
        self.add({"date": TOMORROW, "closing_time": "23:30", "note": "מסיבה"})
        self.assertEqual(self.closing_time(TOMORROW), "23:30")
        self.assertEqual(self.closing_time(TODAY), "22:00")
        self.assertEqual(self.closing_time("2026-12-19"), "22:00")

    def test_changed_setting_is_the_new_default(self):
        self.client.put("/api/settings/closing_time", json={"value": "21:00"}, headers=self.login("caretaker"))
        self.add({"date": TOMORROW, "closing_time": "23:30"})
        self.assertEqual(self.closing_time(TODAY), "21:00")
        self.assertEqual(self.closing_time(TOMORROW), "23:30")

    def test_deleted_exception_goes_back_to_the_setting(self):
        self.add({"date": TOMORROW, "closing_time": "23:30"})
        self.assertEqual(self.remove(TOMORROW).status_code, 200)
        self.assertEqual(self.closing_time(TOMORROW), "22:00")

    # ---------- קריאה ----------

    def test_every_role_sees_exceptions_from_today_on(self):
        self.insert_old(YESTERDAY)
        self.add({"date": "2026-12-20", "closing_time": "21:00"})
        self.add({"date": TODAY, "closing_time": "23:00", "note": "מסיבה"})
        for username in ("caretaker", *VIEWERS):
            self.assertEqual(self.listed(username), [
                {"date": TODAY, "closing_time": "23:00", "note": "מסיבה"},
                {"date": "2026-12-20", "closing_time": "21:00", "note": None},
            ], username)
        self.assertEqual(len(self.in_db()), 3)  # החריג הישן לא נמחק

    def test_reading_needs_login(self):
        self.assert_rejected(self.client.get("/api/closing-exceptions"), 401)

    # ---------- הוספה, עריכה ומחיקה ----------

    def test_caretaker_adds_exception(self):
        res = self.add({"date": TOMORROW, "closing_time": "23:30", "note": "  מסיבה  "})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"date": TOMORROW, "closing_time": "23:30", "note": "מסיבה"})
        self.assertEqual(self.in_db(), [{"date": TOMORROW, "closing_time": "23:30", "note": "מסיבה"}])

    def test_note_is_optional(self):
        self.assertEqual(self.add({"date": TOMORROW, "closing_time": "21:00"}).json()["note"], None)
        self.assertEqual(self.add({"date": "2026-12-19", "closing_time": "21:00", "note": "  "}).json()["note"], None)
        self.assertEqual(self.add({"date": "2026-12-20", "closing_time": "21:00", "note": None}).json()["note"], None)

    def test_note_up_to_100_characters(self):
        self.assertEqual(self.add({"date": TOMORROW, "closing_time": "21:00", "note": "א" * 100}).status_code, 200)
        self.assert_rejected(self.add({"date": "2026-12-19", "closing_time": "21:00", "note": "א" * 101}))
        self.assert_rejected(self.add({"date": "2026-12-19", "closing_time": "21:00", "note": 5}))

    def test_after_midnight_and_today_are_accepted(self):
        self.assertEqual(self.add({"date": TOMORROW, "closing_time": "00:30"}).status_code, 200)
        self.assertEqual(self.add({"date": TODAY, "closing_time": "23:59"}).status_code, 200)

    def test_second_exception_for_the_same_date_is_rejected(self):
        self.add({"date": TOMORROW, "closing_time": "23:30", "note": "מסיבה"})
        res = self.add({"date": TOMORROW, "closing_time": "20:00"})
        self.assert_rejected(res, 409)
        self.assertIn("אפשר לערוך", res.json()["detail"])
        self.assertEqual(self.in_db(), [{"date": TOMORROW, "closing_time": "23:30", "note": "מסיבה"}])

    def test_caretaker_edits_exception(self):
        self.add({"date": TOMORROW, "closing_time": "23:30", "note": "מסיבה"})
        res = self.edit(TOMORROW, {"closing_time": "23:45", "note": "מסיבת סיום"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.in_db(), [{"date": TOMORROW, "closing_time": "23:45", "note": "מסיבת סיום"}])
        self.edit(TOMORROW, {"closing_time": "23:45"})
        self.assertIsNone(self.in_db()[0]["note"])

    def test_caretaker_deletes_exception(self):
        self.add({"date": TOMORROW, "closing_time": "23:30"})
        res = self.remove(TOMORROW)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["date"], TOMORROW)
        self.assertEqual(self.in_db(), [])

    # ---------- הרשאות ----------

    def test_only_caretaker_can_change(self):
        self.add({"date": TOMORROW, "closing_time": "23:30"})
        for username in VIEWERS:
            self.assert_rejected(self.add({"date": "2026-12-19", "closing_time": "21:00"}, username), 403)
            self.assert_rejected(self.edit(TOMORROW, {"closing_time": "21:00"}, username), 403)
            self.assert_rejected(self.remove(TOMORROW, username), 403)
        self.assertEqual(self.in_db(), [{"date": TOMORROW, "closing_time": "23:30", "note": None}])

    def test_changing_needs_login(self):
        self.assert_rejected(self.client.post("/api/closing-exceptions",
                                              json={"date": TOMORROW, "closing_time": "21:00"}), 401)
        self.assert_rejected(self.client.put(f"/api/closing-exceptions/{TOMORROW}",
                                             json={"closing_time": "21:00"}), 401)
        self.assert_rejected(self.client.delete(f"/api/closing-exceptions/{TOMORROW}"), 401)

    # ---------- קלט שגוי ----------

    def test_bad_dates_are_rejected(self):
        for value in ("2026-02-30", "2026-13-01", "18-12-2026", "2026-12-1", "20261218",
                      "2026-12-18T00:00", "2026-12-18\n", "", None, 20261218):
            self.assert_rejected(self.add({"date": value, "closing_time": "21:00"}))
        self.assert_rejected(self.edit("2026-02-30", {"closing_time": "21:00"}))
        self.assert_rejected(self.remove("not-a-date"))
        self.assertEqual(self.in_db(), [])

    def test_bad_times_are_rejected(self):
        self.add({"date": TOMORROW, "closing_time": "23:30"})
        for value in ("24:00", "22:60", "9:00", "22", "22:00:00", "22:00\n", "", None, 2200):
            self.assert_rejected(self.add({"date": "2026-12-19", "closing_time": value}))
            self.assert_rejected(self.edit(TOMORROW, {"closing_time": value}))
        self.assertEqual(self.in_db(), [{"date": TOMORROW, "closing_time": "23:30", "note": None}])

    def test_bad_bodies_are_rejected(self):
        self.add({"date": TOMORROW, "closing_time": "23:30"})
        self.assert_rejected(self.add({"date": "2026-12-19", "closing_time": "21:00", "repeat": True}))
        self.assert_rejected(self.edit(TOMORROW, {"closing_time": "21:00", "date": "2026-12-19"}))
        self.assert_rejected(self.client.post("/api/closing-exceptions", json=[1],
                                              headers=self.login("caretaker")))
        self.assert_rejected(self.client.post("/api/closing-exceptions", headers=self.login("caretaker")))
        self.assert_rejected(self.client.put(f"/api/closing-exceptions/{TOMORROW}",
                                             headers=self.login("caretaker")))
        self.assertEqual(self.in_db(), [{"date": TOMORROW, "closing_time": "23:30", "note": None}])

    def test_past_dates_cannot_change(self):
        self.insert_old(YESTERDAY)
        self.assert_rejected(self.add({"date": "2026-12-10", "closing_time": "21:00"}))
        self.assert_rejected(self.edit(YESTERDAY, {"closing_time": "21:00"}))
        self.assert_rejected(self.remove(YESTERDAY))
        self.assertEqual(self.in_db(), [{"date": YESTERDAY, "closing_time": "20:00", "note": None}])

    # ---------- לא קיים ----------

    def test_missing_exception(self):
        self.assert_rejected(self.edit(TOMORROW, {"closing_time": "21:00"}), 404)
        self.assert_rejected(self.remove(TOMORROW), 404)


if __name__ == "__main__":
    unittest.main()
