import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from computer_room_protection import in_active_hours
from db.database import connect
from db.seed import seed

ON_AMPS = 9.8
OFF_AMPS = 0.05
DAY = "2026-12-17"
NO_LESSONS_DAY = "2026-12-19"
VIEWERS = ("secretary_d", "secretary_h", "secretary_v", "management")
# בדמו: 401–408 חדרי מחשבים, 401-A הראשי ו-401-B המשני. 101 כיתה רגילה.


def reading(room_id, timestamp, room_temp, presence=False, a_amps=OFF_AMPS, b_amps=OFF_AMPS):
    return {
        "room_id": room_id,
        "timestamp": timestamp,
        "presence": presence,
        "room_temp": room_temp,
        "acs": [
            {"ac_id": f"{room_id}-A", "temp_near_ac": room_temp, "current_amps": a_amps},
            {"ac_id": f"{room_id}-B", "temp_near_ac": room_temp, "current_amps": b_amps},
        ],
    }


class TestComputerRoomProtection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- עזרים ----------

    def post(self, room_id, when, room_temp, **values):
        """when: "23:00" ביום הראשון, או זמן מלא. מחזירה את כל התשובה."""
        timestamp = when if "T" in when else f"{DAY}T{when}:00"
        res = self.client.post("/api/sensors/readings", json=reading(room_id, timestamp, room_temp, **values))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def send(self, room_id, when, room_temp, **values):
        """הפקודות של BR-10 בקריאה הזאת."""
        return [tuple(a) for a in self.post(room_id, when, room_temp, **values)["computer_room_protection"]]

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def sql(self, sql, *params):
        with connect(self.path) as conn:
            conn.execute(sql, params)

    def set_rule(self, code, is_active=None, **params):
        with connect(self.path) as conn:
            rule = conn.execute("SELECT params, is_active FROM rules WHERE code = ?", (code,)).fetchone()
            new_params = {**json.loads(rule["params"]), **params}
            active = rule["is_active"] if is_active is None else int(is_active)
            conn.execute("UPDATE rules SET params = ?, is_active = ? WHERE code = ?",
                         (json.dumps(new_params), active, code))

    def rule_log(self):
        return self.rows("SELECT ac_id, action, source, reason, would_do FROM decisions "
                         "WHERE rule_code = 'BR-10' ORDER BY id")

    def rule_commands(self):
        """הפקודות ש-BR-10 שלח באמת (בלילה נשלחות באותה קריאה גם הפקודות של כיבוי הלילה)."""
        return self.rows("SELECT c.ac_id, c.action, c.status FROM commands c "
                         "JOIN decisions d ON d.id = c.decision_id WHERE d.rule_code = 'BR-10' ORDER BY c.id")

    def turn_on_401(self, when="23:00"):
        self.assertEqual(self.send("401", when, 30.0), [("401-A", "on")])

    # ---------- תנאי הסיום של האישיו ----------

    def test_empty_hot_room_at_23_turns_on_one_ac_and_off_at_28(self):
        self.turn_on_401("23:00")
        self.assertEqual(self.send("401", "23:05", 29.0, a_amps=ON_AMPS), [])
        self.assertEqual(self.send("401", "23:10", 28.0, a_amps=ON_AMPS), [("401-A", "off")])

        log = self.rule_log()
        self.assertEqual([(r["ac_id"], r["action"], r["source"], r["would_do"]) for r in log],
                         [("401-A", "on", "auto", 0), ("401-A", "off", "auto", 0)])
        self.assertIn("30°", log[0]["reason"])
        self.assertIn("28°", log[1]["reason"])
        self.assertEqual([(c["ac_id"], c["action"], c["status"]) for c in self.rule_commands()],
                         [("401-A", "on", "verified"), ("401-A", "off", "pending")])
        self.assertIn({"ac_id": "401-A", "action": "on"}, self.sent)
        self.assertEqual(self.rows("SELECT is_on FROM acs WHERE id = '401-A'"), [{"is_on": 0}])

    # ---------- מתי מדליקים ----------

    def test_below_on_at_nothing_happens(self):
        self.assertEqual(self.send("401", "23:00", 29.9), [])
        self.assertEqual(self.rule_log(), [])
        self.assertEqual(self.rule_commands(), [])

    def test_on_is_sent_once(self):
        self.turn_on_401()
        self.assertEqual(self.send("401", "23:05", 31.0), [])  # עוד לא אומת: לא שולחים שוב
        self.assertEqual(self.send("401", "23:10", 31.5, a_amps=ON_AMPS), [])
        self.assertEqual(len(self.rule_log()), 1)

    def test_room_with_girls_is_not_turned_on(self):
        self.assertEqual(self.send("401", "23:00", 32.0, presence=True), [])

    def test_no_presence_data_counts_as_empty(self):
        self.assertEqual(self.send("401", "23:00", 30.0, presence=None), [("401-A", "on")])

    def test_no_room_temperature_nothing_happens(self):
        self.assertEqual(self.send("401", "23:00", None), [])

    def test_classroom_is_not_protected(self):
        self.assertEqual(self.send("101", "23:00", 32.0), [])

    def test_rule_turned_off_does_nothing(self):
        self.set_rule("BR-10", is_active=False)
        self.assertEqual(self.send("401", "23:00", 32.0), [])

    def test_values_come_from_the_rules_table(self):
        self.set_rule("BR-10", on_at=26, off_at=25)
        self.assertEqual(self.send("401", "23:00", 26.0), [("401-A", "on")])
        self.assertEqual(self.send("401", "23:05", 25.5, a_amps=ON_AMPS), [])
        self.assertEqual(self.send("401", "23:10", 25.0, a_amps=ON_AMPS), [("401-A", "off")])

    def test_faulty_main_ac_turns_on_the_second(self):
        self.sql("UPDATE acs SET status = 'faulty' WHERE id = '401-A'")
        self.assertEqual(self.send("401", "23:00", 30.0), [("401-B", "on")])

    def test_both_acs_faulty_nothing_happens(self):
        self.sql("UPDATE acs SET status = 'faulty' WHERE room_id = '401'")
        self.assertEqual(self.send("401", "23:00", 31.0), [])

    def test_no_second_ac_when_one_is_already_running(self):
        self.assertEqual(self.send("401", "23:00", 31.0, b_amps=ON_AMPS), [])

    def test_works_on_a_day_without_lessons(self):
        self.assertEqual(self.rows("SELECT id FROM lessons WHERE date = ?", NO_LESSONS_DAY), [])
        self.assertEqual(self.send("401", f"{NO_LESSONS_DAY}T14:00:00", 30.0), [("401-A", "on")])

    def test_turns_on_again_after_someone_turned_it_off(self):
        self.turn_on_401()
        self.send("401", "23:05", 31.0, a_amps=ON_AMPS)
        self.send("401", "23:10", 31.0)  # כובה בשלט: צריך 2 קריאות כדי לזהות
        self.assertEqual(self.send("401", "23:15", 31.0), [("401-A", "on")])

    # ---------- מתי מכבים ----------

    def board_off(self, *ac_ids):
        with connect(self.path) as conn:
            for ac_id in ac_ids:
                commands.send_command(conn, ac_id, "off", "כיבוי מהלוח", "dashboard")

    def test_board_off_blocks_only_its_own_ac(self):
        """אישיו #40: כיבוי מהלוח של 401-A בתוקף 60 דקות, ו-BR-10 מדליק את 401-B."""
        self.send("401", "22:55", 25.0)
        self.board_off("401-A")
        self.assertEqual(self.send("401", "23:00", 30.0), [("401-B", "on")])
        self.assertEqual(self.send("401", "23:05", 31.0, b_amps=ON_AMPS), [])
        self.assertEqual(self.send("401", "23:55", 31.0, b_amps=ON_AMPS), [])  # כבר יש מזגן דולק

    def test_board_off_on_both_acs_wins_until_it_expires(self):
        self.send("401", "22:55", 25.0)
        self.board_off("401-A", "401-B")
        self.assertEqual(self.send("401", "23:00", 30.0), [])
        self.assertEqual(self.send("401", "23:50", 31.0), [])
        self.assertEqual(self.send("401", "23:55", 31.0), [("401-A", "on")])

    def test_board_on_is_not_turned_off_when_the_room_cools(self):
        self.send("401", "22:55", 25.0)
        with connect(self.path) as conn:
            commands.send_command(conn, "401-A", "on", "הדלקה מהלוח", "dashboard")
        self.assertEqual(self.send("401", "23:00", 31.0, a_amps=ON_AMPS), [])  # כבר דולק: לא מדליקים את B
        self.assertEqual(self.send("401", "23:30", 27.0, a_amps=ON_AMPS), [])
        self.assertEqual(self.sent[-1]["action"], "on")

    def test_girls_came_in_the_ac_stays_on(self):
        self.turn_on_401()
        self.assertEqual(self.send("401", "23:05", 27.0, presence=True, a_amps=ON_AMPS), [])
        self.assertEqual(len(self.rule_log()), 1)

    def test_ac_turned_on_by_remote_is_not_turned_off(self):
        self.send("401", "23:00", 29.0, a_amps=ON_AMPS)
        self.send("401", "23:05", 29.0, a_amps=ON_AMPS)  # שינוי בשלט נרשם ביומן
        self.assertEqual(self.send("401", "23:10", 27.0, a_amps=ON_AMPS), [])
        self.assertEqual(self.rule_log(), [])

    # ---------- "מעקב בלבד" ----------

    def test_monitoring_only_logs_would_do_once_and_sends_nothing(self):
        self.sql("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.turn_on_401()
        self.assertEqual(self.send("401", "23:05", 31.0), [])
        self.assertEqual(self.send("401", "23:10", 28.0), [("401-A", "off")])
        self.assertEqual([(r["action"], r["would_do"]) for r in self.rule_log()], [("on", 1), ("off", 1)])
        self.assertEqual(self.rule_commands(), [])
        self.assertNotIn({"ac_id": "401-A", "action": "on"}, self.sent)

    # ---------- שעות הפעילות ----------

    def test_active_hours(self):
        def at(hhmm):
            return datetime.fromisoformat(f"{DAY}T{hhmm}:00")
        cases = [
            ("08:00", "20:00", "08:00", True), ("08:00", "20:00", "19:59", True),
            ("08:00", "20:00", "20:00", False), ("08:00", "20:00", "07:59", False),
            ("06:00", "01:00", "23:30", True), ("06:00", "01:00", "00:59", True),
            ("06:00", "01:00", "01:00", False), ("06:00", "01:00", "05:59", False),
            ("06:00", "01:00", "06:00", True),
            ("00:00", "00:00", "03:00", True), ("14:00", "14:00", "13:59", True),
        ]
        for active_from, active_until, now, expected in cases:
            self.assertIs(in_active_hours(at(now), active_from, active_until), expected,
                          (active_from, active_until, now))

    def test_default_is_all_day(self):
        for room_id, when in (("401", "00:00"), ("402", "03:30"), ("403", "12:00"), ("404", "23:59")):
            self.assertEqual(self.send(room_id, when, 30.0), [(f"{room_id}-A", "on")], when)

    def test_inside_and_outside_hours(self):
        self.set_rule("BR-10", active_from="08:00", active_until="20:00")
        self.assertEqual(self.send("401", "07:55", 31.0), [])
        self.assertEqual(self.send("401", "08:00", 31.0), [("401-A", "on")])
        self.assertEqual(self.send("402", "20:00", 31.0), [])
        self.assertEqual(self.send("403", "23:00", 31.0), [])

    def test_hours_that_cross_midnight(self):
        self.set_rule("BR-10", active_from="06:00", active_until="01:00")
        self.assertEqual(self.send("401", "00:30", 31.0), [("401-A", "on")])
        self.assertEqual(self.send("402", "01:00", 31.0), [])
        self.assertEqual(self.send("403", "05:59", 31.0), [])
        self.assertEqual(self.send("404", "23:00", 31.0), [("404-A", "on")])

    def test_ac_is_turned_off_when_the_hours_end(self):
        self.set_rule("BR-10", active_from="08:00", active_until="20:00")
        self.assertEqual(self.send("401", "19:55", 31.0), [("401-A", "on")])
        self.assertEqual(self.send("401", "20:00", 31.0, a_amps=ON_AMPS), [("401-A", "off")])
        self.assertIn("שעות הפעילות", self.rule_log()[-1]["reason"])
        self.assertEqual(self.send("401", "20:05", 32.0), [])  # מחוץ לשעות: לא מדליקים שוב

    def test_ac_turned_off_when_hours_that_cross_midnight_end(self):
        self.set_rule("BR-10", active_from="06:00", active_until="01:00")
        self.assertEqual(self.send("401", "00:55", 31.0), [("401-A", "on")])
        self.assertEqual(self.send("401", "01:00", 31.0, a_amps=ON_AMPS), [("401-A", "off")])

    def test_hours_end_with_girls_in_the_room_the_ac_stays_on(self):
        self.set_rule("BR-10", active_from="08:00", active_until="20:00")
        self.send("401", "19:55", 31.0)
        self.assertEqual(self.send("401", "20:00", 31.0, presence=True, a_amps=ON_AMPS), [])

    # ---------- עם כיבוי הלילה (BR-12) ----------

    def turn_on_401_before_closing(self):
        self.turn_on_401("21:50")
        self.send("401", "21:55", 31.0, a_amps=ON_AMPS)

    def test_night_shutdown_skips_the_ac_br_10_turned_on(self):
        self.turn_on_401_before_closing()
        night = [tuple(a) for a in self.post("401", "22:00", 30.5, a_amps=ON_AMPS)["night_shutdown"]]
        self.assertNotIn(("401-A", "off"), night)
        self.assertIn(("401-B", "off"), night)
        self.assertIn(("101-A", "off"), night)
        self.assertEqual(len(night), 75)
        # ב-28° BR-10 מכבה אותו, והקונטקטור לא מנותק (חדר מחשבים)
        self.assertEqual(self.send("401", "22:30", 28.0, a_amps=ON_AMPS), [("401-A", "off")])
        self.assertEqual(self.post("401", "22:35", 28.0)["night_shutdown"], [])

    def test_night_shutdown_turns_it_off_when_br_10_is_off(self):
        self.turn_on_401_before_closing()
        self.set_rule("BR-10", is_active=False)
        night = [tuple(a) for a in self.post("401", "22:00", 30.5, a_amps=ON_AMPS)["night_shutdown"]]
        self.assertIn(("401-A", "off"), night)

    def test_would_do_in_monitoring_only_does_not_stop_night_shutdown(self):
        self.sql("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.turn_on_401("21:50")
        night = [tuple(a) for a in self.post("401", "22:00", 30.5)["night_shutdown"]]
        self.assertIn(("401-A", "off"), night)

    def test_br_10_turns_on_after_closing_time(self):
        self.post("401", "22:00", 27.0)
        self.send("401", "22:05", 27.0)
        self.assertEqual(self.send("401", "23:00", 30.0), [("401-A", "on")])


class TestActiveHoursSetting(unittest.TestCase):
    """שעות הפעילות של BR-10 במסך הכללים (#14): רק אב הבית משנה."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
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
        if username not in self.logged_in:
            res = self.client.post("/api/login", json={"username": username, "password": "1234"})
            self.logged_in[username] = {"Authorization": f"Bearer {res.json()['token']}"}
        return self.logged_in[username]

    def patch_hours(self, active_from, active_until, username="caretaker"):
        body = {"params": {"active_from": active_from, "active_until": active_until}}
        return self.client.patch("/api/rules/BR-10", json=body, headers=self.login(username))

    def hours_in_db(self):
        with connect(self.path) as conn:
            params = json.loads(conn.execute("SELECT params FROM rules WHERE code = 'BR-10'").fetchone()["params"])
        return params["active_from"], params["active_until"]

    def test_default_hours_and_note(self):
        rules = {r["code"]: r for r in self.client.get("/api/rules", headers=self.login("caretaker")).json()}
        self.assertEqual(rules["BR-10"]["params"],
                         {"on_at": 30, "off_at": 28, "active_from": "00:00", "active_until": "00:00"})
        self.assertIn("כל היום", rules["BR-10"]["note"])
        self.assertNotIn("active_from", rules["BR-10"]["read_only"])

    def test_caretaker_changes_hours_and_they_are_saved(self):
        res = self.patch_hours("06:00", "01:00")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["params"]["active_from"], "06:00")
        self.assertEqual(self.hours_in_db(), ("06:00", "01:00"))

    def test_only_caretaker_can_change_hours(self):
        for username in VIEWERS:
            res = self.patch_hours("08:00", "20:00", username)
            self.assertEqual(res.status_code, 403, username)
            self.assertRegex(res.json()["detail"], "[א-ת]")
        self.assertEqual(self.client.patch("/api/rules/BR-10", json={"params": {"active_from": "08:00"}})
                         .status_code, 401)
        self.assertEqual(self.hours_in_db(), ("00:00", "00:00"))

    def test_bad_hours_are_rejected_and_nothing_is_saved(self):
        for value in ("24:00", "22:60", "9:00", "22", "22:00:00", "22:00\n", "", None, 2200, True):
            for res in (self.patch_hours(value, "20:00"), self.patch_hours("08:00", value)):
                self.assertEqual(res.status_code, 400, value)
                self.assertRegex(res.json()["detail"], "[א-ת]")
        self.assertEqual(self.hours_in_db(), ("00:00", "00:00"))


if __name__ == "__main__":
    unittest.main()
