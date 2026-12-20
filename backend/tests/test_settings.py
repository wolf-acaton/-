import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from db.database import connect
from db.seed import seed

ALL_USERS = ("caretaker", "secretary_d", "secretary_h", "secretary_v", "management")
VIEWERS = ("secretary_d", "secretary_h", "secretary_v", "management")


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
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
        """מתחברת פעם אחת לכל משתמשת בבדיקה (ההתחברות איטית בגלל בדיקת הסיסמה)."""
        if username not in self.logged_in:
            res = self.client.post("/api/login", json={"username": username, "password": "1234"})
            self.logged_in[username] = {"Authorization": f"Bearer {res.json()['token']}"}
        return self.logged_in[username]

    def patch_rule(self, code, body, username="caretaker"):
        return self.client.patch(f"/api/rules/{code}", json=body, headers=self.login(username))

    def put_setting(self, key, value, username="caretaker"):
        return self.client.put(f"/api/settings/{key}", json={"value": value}, headers=self.login(username))

    def put_end_time(self, grade_id, value, username="caretaker"):
        return self.client.put(f"/api/grades/{grade_id}/day-end-time", json={"day_end_time": value},
                               headers=self.login(username))

    def db_row(self, sql, key):
        with connect(self.path) as conn:
            return conn.execute(sql, (key,)).fetchone()

    def rule_in_db(self, code):
        row = self.db_row("SELECT params, is_active FROM rules WHERE code = ?", code)
        return json.loads(row["params"]), bool(row["is_active"])

    def setting_in_db(self, key):
        return self.db_row("SELECT value FROM settings WHERE key = ?", key)["value"]

    def end_time_in_db(self, grade_id):
        return self.db_row("SELECT day_end_time FROM grades WHERE id = ?", grade_id)["day_end_time"]

    def assert_rejected(self, res, status=400):
        self.assertEqual(res.status_code, status, res.text)
        self.assertRegex(res.json()["detail"], "[א-ת]")  # הודעה בעברית

    # ---------- קריאה ----------

    def test_every_role_can_read_rules(self):
        for username in ALL_USERS:
            res = self.client.get("/api/rules", headers=self.login(username))
            self.assertEqual(res.status_code, 200, username)
            rules = {r["code"]: r for r in res.json()}
            self.assertEqual(len(rules), 24, username)
            self.assertEqual(rules["BR-02"]["params"]["minutes_before"], 10)
            self.assertTrue(rules["BR-02"]["is_active"])
            self.assertTrue(rules["BR-04"]["is_cancelled"])
            self.assertEqual(rules["BR-14"]["part"], "B")
            self.assertEqual(rules["BR-12"]["read_only"], ["reconnect_at", "setting"])
            self.assertEqual(rules["BR-02"]["read_only"], [])

    def test_every_role_can_read_settings_and_grades(self):
        for username in ALL_USERS:
            res = self.client.get("/api/settings", headers=self.login(username))
            self.assertEqual(res.status_code, 200, username)
            settings = {s["key"]: s["value"] for s in res.json()["settings"]}
            self.assertEqual(settings["closing_time"], "22:00")
            self.assertEqual(settings["kwh_price"], 0.64)
            self.assertIs(settings["monitoring_only"], False)
            self.assertEqual([g["day_end_time"] for g in res.json()["grades"]], ["13:30", "14:15", "15:00"])

    def test_reading_needs_login(self):
        self.assertEqual(self.client.get("/api/rules").status_code, 401)
        self.assertEqual(self.client.get("/api/settings").status_code, 401)

    # ---------- הרשאות ----------

    def test_only_caretaker_can_change(self):
        for username in VIEWERS:
            responses = (
                self.patch_rule("BR-02", {"params": {"minutes_before": 20}}, username),
                self.patch_rule("BR-02", {"is_active": False}, username),
                self.put_setting("closing_time", "21:00", username),
                self.put_end_time(1, "14:00", username),
            )
            for res in responses:
                self.assert_rejected(res, 403)
        self.assertEqual(self.rule_in_db("BR-02"), ({"outside_min": 26, "outside_max": 30,
                                                     "minutes_before": 10, "acs": 1}, True))
        self.assertEqual(self.setting_in_db("closing_time"), "22:00")
        self.assertEqual(self.end_time_in_db(1), "13:30")

    def test_viewer_gets_403_even_with_bad_input(self):
        res = self.patch_rule("BR-02", {"params": {"minutes_before": "abc"}}, "management")
        self.assert_rejected(res, 403)

    def test_changing_needs_login(self):
        responses = (
            self.client.patch("/api/rules/BR-02", json={"is_active": False}),
            self.client.put("/api/settings/closing_time", json={"value": "21:00"}),
            self.client.put("/api/grades/1/day-end-time", json={"day_end_time": "14:00"}),
        )
        for res in responses:
            self.assert_rejected(res, 401)

    # ---------- שינוי שנשמר (תנאי הסיום של האישיו) ----------

    def test_caretaker_changes_pre_cooling_time(self):
        res = self.patch_rule("BR-01", {"params": {"minutes_before": 20}})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["params"]["minutes_before"], 20)
        params, active = self.rule_in_db("BR-01")
        self.assertEqual(params, {"outside_min": 30, "minutes_before": 20, "acs": 2})
        self.assertTrue(active)

    def test_caretaker_turns_rule_off_and_on(self):
        self.assertFalse(self.patch_rule("BR-06", {"is_active": False}).json()["is_active"])
        self.assertFalse(self.rule_in_db("BR-06")[1])
        self.assertTrue(self.patch_rule("BR-06", {"is_active": True}).json()["is_active"])
        self.assertTrue(self.rule_in_db("BR-06")[1])

    def test_caretaker_changes_values_and_active_together(self):
        res = self.patch_rule("BR-10", {"params": {"on_at": 31, "off_at": 28.5}, "is_active": False})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.rule_in_db("BR-10"), ({"on_at": 31, "off_at": 28.5, "active_from": "00:00",
                                                     "active_until": "00:00"}, False))

    def test_caretaker_changes_boolean_and_time_params(self):
        self.assertEqual(self.patch_rule("BR-07", {"params": {"only_after_system_off": False}}).status_code, 200)
        self.assertIs(self.rule_in_db("BR-07")[0]["only_after_system_off"], False)

    def test_new_ac_price_can_be_set_and_cleared(self):
        self.assertEqual(self.patch_rule("BR-16", {"params": {"new_ac_price": 3500}}).status_code, 200)
        self.assertEqual(self.rule_in_db("BR-16")[0]["new_ac_price"], 3500)
        self.assertEqual(self.patch_rule("BR-16", {"params": {"new_ac_price": None}}).status_code, 200)
        self.assertIsNone(self.rule_in_db("BR-16")[0]["new_ac_price"])

    def test_unchanged_read_only_param_can_be_sent_back(self):
        res = self.patch_rule("BR-12", {"params": {"setting": "closing_time", "reconnect_at": "night_reconnect_time"}})
        self.assertEqual(res.status_code, 200, res.text)

    def test_caretaker_changes_closing_time(self):
        res = self.put_setting("closing_time", "21:30")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["value"], "21:30")
        self.assertEqual(self.setting_in_db("closing_time"), "21:30")

    def test_caretaker_changes_reconnect_time(self):
        res = self.put_setting("night_reconnect_time", "05:30")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.setting_in_db("night_reconnect_time"), "05:30")

    def test_caretaker_changes_kwh_price(self):
        res = self.put_setting("kwh_price", 0.7)
        self.assertEqual(res.json()["value"], 0.7)
        self.assertEqual(self.setting_in_db("kwh_price"), "0.7")

    def test_caretaker_turns_monitoring_only_on_and_off(self):
        self.assertIs(self.put_setting("monitoring_only", True).json()["value"], True)
        self.assertEqual(self.setting_in_db("monitoring_only"), "1")
        self.assertIs(self.put_setting("monitoring_only", False).json()["value"], False)
        self.assertEqual(self.setting_in_db("monitoring_only"), "0")

    def test_caretaker_changes_grade_end_time(self):
        res = self.put_end_time(2, "14:45")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["day_end_time"], "14:45")
        self.assertEqual(self.end_time_in_db(2), "14:45")
        self.assertEqual(self.end_time_in_db(1), "13:30")

    def test_change_shows_in_the_next_read(self):
        self.patch_rule("BR-02", {"params": {"minutes_before": 12}})
        self.put_setting("closing_time", "21:00")
        headers = self.login("secretary_h")
        rules = {r["code"]: r for r in self.client.get("/api/rules", headers=headers).json()}
        settings = {s["key"]: s["value"] for s in self.client.get("/api/settings", headers=headers).json()["settings"]}
        self.assertEqual(rules["BR-02"]["params"]["minutes_before"], 12)
        self.assertEqual(settings["closing_time"], "21:00")

    # ---------- קלט שגוי ----------

    def test_bad_rule_values_are_rejected_and_nothing_is_saved(self):
        before = self.rule_in_db("BR-01")
        bad_bodies = [
            {"params": {"minutes_before": "abc"}},          # טקסט במקום מספר
            {"params": {"minutes_before": -5}},             # מספר שלילי
            {"params": {"minutes_before": True}},           # true במקום מספר
            {"params": {"minutes_before": None}},           # ריק
            {"params": {"no_such_value": 3}},               # ערך שאין בכלל
            {"params": {"minutes_before": 20, "acs": "x"}},  # אחד טוב ואחד לא: שום דבר לא נשמר
            {"params": [1, 2]},                             # params לא אובייקט
            {"is_active": "yes"},                           # הפעלה לא true/false
            {"is_active": 1},
            {"name": "שם חדש"},                             # שדה שאי אפשר לשנות
            {},                                             # בלי שינוי
        ]
        for body in bad_bodies:
            self.assert_rejected(self.patch_rule("BR-01", body))
        self.assertEqual(self.rule_in_db("BR-01"), before)

    def test_body_that_is_not_an_object_is_rejected(self):
        res = self.client.patch("/api/rules/BR-01", json=[1, 2], headers=self.login("caretaker"))
        self.assert_rejected(res)
        res = self.client.put("/api/settings/kwh_price", json="0.7", headers=self.login("caretaker"))
        self.assert_rejected(res)

    def test_bad_param_types_by_kind(self):
        self.assert_rejected(self.patch_rule("BR-07", {"params": {"only_after_system_off": 1}}))
        self.assert_rejected(self.patch_rule("BR-16", {"params": {"new_ac_price": 0}}))
        self.assert_rejected(self.patch_rule("BR-16", {"params": {"new_ac_price": "3500"}}))

    def test_read_only_params_cannot_change(self):
        self.assert_rejected(self.patch_rule("BR-12", {"params": {"setting": "kwh_price"}}))
        self.assert_rejected(self.patch_rule("BR-12", {"params": {"reconnect_at": "05:30"}}))
        self.assert_rejected(self.patch_rule("BR-20a", {"params": {"from": "14:00"}}))
        self.assert_rejected(self.patch_rule("BR-21", {"params": {"valid_until": "end_of_day"}}))
        self.assertEqual(self.rule_in_db("BR-12")[0]["setting"], "closing_time")
        self.assertEqual(self.rule_in_db("BR-12")[0]["reconnect_at"], "night_reconnect_time")

    def test_cancelled_rule_cannot_be_turned_on(self):
        res = self.patch_rule("BR-04", {"is_active": True})
        self.assert_rejected(res)
        self.assertIn("בוטל", res.json()["detail"])
        self.assertFalse(self.rule_in_db("BR-04")[1])
        self.assertEqual(self.patch_rule("BR-04", {"is_active": False}).status_code, 200)

    def test_bad_times_are_rejected(self):
        for value in ("24:00", "22:60", "9:00", "22", "22:00:00", "22:00\n", "", None, 2200):
            self.assert_rejected(self.put_setting("closing_time", value))
            self.assert_rejected(self.put_end_time(1, value))
        self.assertEqual(self.setting_in_db("closing_time"), "22:00")
        self.assertEqual(self.end_time_in_db(1), "13:30")

    def test_edge_times_are_accepted(self):
        self.assertEqual(self.put_setting("closing_time", "00:00").status_code, 200)
        self.assertEqual(self.put_setting("closing_time", "23:59").status_code, 200)

    def test_bad_kwh_price_is_rejected(self):
        for value in (0, -1, "0.7", None, True):
            self.assert_rejected(self.put_setting("kwh_price", value))
        self.assertEqual(self.setting_in_db("kwh_price"), "0.64")

    def test_nan_and_infinity_are_rejected(self):
        headers = {**self.login("caretaker"), "Content-Type": "application/json"}
        for text in ("NaN", "Infinity", "-Infinity", "1" + "0" * 400):
            res = self.client.put("/api/settings/kwh_price", content=f'{{"value": {text}}}', headers=headers)
            self.assert_rejected(res)
            res = self.client.patch("/api/rules/BR-01", content=f'{{"params": {{"acs": {text}}}}}', headers=headers)
            self.assert_rejected(res)
        self.assertEqual(self.setting_in_db("kwh_price"), "0.64")
        self.assertEqual(self.rule_in_db("BR-01")[0]["acs"], 2)
        self.assertEqual(self.client.get("/api/settings", headers=headers).status_code, 200)
        self.assertEqual(self.client.get("/api/rules", headers=headers).status_code, 200)

    def test_bad_monitoring_only_is_rejected(self):
        for value in (1, "1", "true", None):
            self.assert_rejected(self.put_setting("monitoring_only", value))
        self.assertEqual(self.setting_in_db("monitoring_only"), "0")

    def test_missing_body_is_rejected(self):
        res = self.client.put("/api/settings/closing_time", headers=self.login("caretaker"))
        self.assert_rejected(res)

    # ---------- לא קיים ----------

    def test_unknown_rule_setting_or_grade(self):
        self.assert_rejected(self.patch_rule("BR-99", {"is_active": False}), 404)
        self.assert_rejected(self.put_setting("no_such_setting", "1"), 404)
        self.assert_rejected(self.put_end_time(999, "14:00"), 404)


if __name__ == "__main__":
    unittest.main()
