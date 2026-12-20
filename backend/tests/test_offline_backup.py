"""בדיקות לגיבוי בלי שרת (אישיו #16): ההגדרות שהשרת שולח לרכיב, והדיווח של הרכיב."""

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from db.database import connect
from db.seed import seed
from decision_log import record_decision

DAY = "2026-12-17"
ON_AMPS, OFF_AMPS = 9.8, 0.05
# בדמו: 101 כיתה (101-A עם ממסר, ראשי), 401 חדר מחשבים (401-A ראשי, 401-B משני)


def reading(room_id, timestamp, amps=OFF_AMPS, room_temp=25.0, presence=False, offline_actions=None):
    msg = {
        "room_id": room_id, "timestamp": timestamp, "presence": presence, "room_temp": room_temp,
        "acs": [{"ac_id": f"{room_id}-{x}", "temp_near_ac": room_temp, "current_amps": amps} for x in "AB"],
    }
    if offline_actions is not None:
        msg["offline_actions"] = offline_actions
    return msg


class TestOfflineBackup(unittest.TestCase):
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

    def post(self, room_id, when, **values):
        timestamp = when if "T" in when else f"{DAY}T{when}:00"
        res = self.client.post("/api/sensors/readings", json=reading(room_id, timestamp, **values))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def decisions(self, ac_id):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT timestamp, action, source, rule_code, reason, would_do FROM decisions "
                "WHERE ac_id = ? ORDER BY id", (ac_id,))]

    def sql(self, sql, *params):
        with connect(self.path) as conn:
            conn.execute(sql, params)

    # ---------- ההגדרות לרכיב ----------

    def test_settings_for_a_classroom(self):
        self.sql("INSERT INTO closing_exceptions (date, closing_time) VALUES ('2026-12-18', '23:30')")
        self.sql("INSERT INTO closing_exceptions (date, closing_time) VALUES ('2027-01-30', '20:00')")
        self.sql("UPDATE acs SET status = 'faulty' WHERE id = '101-B'")
        backup = self.post("101", "12:00")["backup"]
        night = backup["night_shutdown"]
        self.assertFalse(backup["computer_room"])
        self.assertFalse(backup["monitoring_only"])
        self.assertLess(abs(backup["server_epoch"] - time.time()), 60)
        self.assertEqual((night["active"], night["closing_time"], night["reconnect_time"]), (True, "22:00", "06:00"))
        self.assertEqual(night["closing_exceptions"], {"2026-12-18": "23:30"})  # רק השבוע הקרוב
        self.assertEqual((night["except_computer_rooms"], night["auto_restart_check_min"]), (True, 15))
        self.assertEqual((night["done_for_night"], night["disconnected"]), (None, []))
        self.assertEqual(backup["acs"], [{"ac_id": "101-A", "main": True, "faulty": False},
                                         {"ac_id": "101-B", "main": False, "faulty": True}])

    def test_settings_for_a_computer_room(self):
        backup = self.post("401", "12:00")["backup"]
        self.assertTrue(backup["computer_room"])
        self.assertEqual(backup["protection"], {"active": True, "on_at": 30, "off_at": 28, "active_from": "00:00",
                                                "active_until": "00:00", "turned_on": []})
        # BR-10 של השרת הדליק: הרכיב צריך לדעת, כדי לא לכבות אותו בכיבוי הלילה
        backup = self.post("401", "12:05", room_temp=31.0)["backup"]
        self.assertEqual(backup["protection"]["turned_on"], ["401-A"])

    def test_settings_after_the_server_closed_for_the_night(self):
        self.post("101", "22:00")
        backup = self.post("101", "22:05")["backup"]
        self.assertEqual(backup["night_shutdown"]["done_for_night"], f"{DAY}T22:00:00")
        self.assertEqual(backup["night_shutdown"]["disconnected"], ["101-A"])  # רק ל-101-A יש ממסר
        backup = self.post("101", "2026-12-18T06:00:00")["backup"]
        self.assertEqual(backup["night_shutdown"]["disconnected"], [])  # השרת חיבר בבוקר

    # ---------- הדיווח מהרכיב ----------

    def test_offline_actions_are_logged(self):
        actions = [
            {"ac_id": "101-A", "rule": "BR-12", "why": "closing", "timestamp": f"{DAY}T22:00:00"},
            {"ac_id": "101-B", "rule": "BR-12", "why": "closing", "timestamp": f"{DAY}T22:00:00"},
            {"ac_id": "101-A", "rule": "BR-12", "why": "disconnect", "timestamp": f"{DAY}T22:03:00"},
        ]
        res = self.post("101", "22:30", offline_actions=actions)
        self.assertEqual(res["offline_actions"], 3)
        self.assertEqual(res["night_shutdown"], [])
        self.assertEqual(self.sent, [])  # השרת לא מכבה שוב את 101: כבר כובה ברכיב
        # חדר אחר שלא דיווח על כיבוי: כשמגיעה ממנו הודעה, השרת סוגר אותו
        backup = self.post("201", "22:35")["backup"]
        self.assertEqual({p["ac_id"] for p in self.sent}, {"201-A", "201-B"})
        self.assertEqual(backup["night_shutdown"]["done_for_night"], f"{DAY}T22:00:00")
        logged = self.decisions("101-A")
        self.assertEqual([(d["timestamp"], d["action"], d["source"], d["rule_code"]) for d in logged],
                         [(f"{DAY}T22:00:00", "off", "system", "BR-12"), (f"{DAY}T22:03:00", "relay_off", "system", "BR-12")])
        self.assertIn("בוצע ברכיב בלי שרת", logged[0]["reason"])
        # בבוקר השרת מחבר את מה שהרכיב ניתק (וגם את 201-A, שהשרת עצמו ניתק)
        self.assertIn(["101-A", "relay_on"], self.post("101", "2026-12-18T06:00:00")["night_shutdown"])

    def test_offline_off_is_not_a_remote_change(self):
        with connect(self.path) as conn:
            record_decision(conn, "101-A", "on", "בדיקה", "dashboard", timestamp=f"{DAY}T21:00:00")
        off = [{"ac_id": "101-A", "rule": "BR-12", "why": "closing", "timestamp": f"{DAY}T22:00:00"}]
        self.post("101", "22:10", offline_actions=off)
        self.post("101", "22:15")
        self.post("101", "22:20")
        self.assertNotIn("remote", [d["source"] for d in self.decisions("101-A")])

    def test_protection_turned_on_by_the_controller_is_turned_off_by_the_server(self):
        on = [{"ac_id": "401-A", "rule": "BR-10", "why": "hot", "timestamp": f"{DAY}T12:00:00"}]
        self.post("401", "12:10", room_temp=30.5, amps=ON_AMPS, offline_actions=on)
        self.assertEqual(self.post("401", "12:15", room_temp=28.0, amps=ON_AMPS)["computer_room_protection"],
                         [["401-A", "off"]])

    def test_same_report_twice_is_logged_once(self):
        off = [{"ac_id": "101-A", "rule": "BR-12", "why": "closing", "timestamp": f"{DAY}T22:00:00"}]
        self.post("101", "21:45")
        self.assertEqual(self.post("101", "22:10", offline_actions=off)["offline_actions"], 1)
        # הרכיב לא קיבל את התשובה ושלח שוב באותה הודעה
        self.client.post("/api/sensors/readings", json=reading("101", f"{DAY}T22:10:00", offline_actions=off))
        self.assertEqual(len([d for d in self.decisions("101-A") if d["action"] == "off"]), 1)

    def test_only_inside_a_real_gap(self):
        """הרכיב פועל לבד רק אחרי 10 דקות שהשרת לא שמע ממנו. דיווח בלי פער כזה, או מהעתיד, לא נרשם."""
        self.post("101", "21:55")
        off = [{"ac_id": "101-A", "rule": "BR-12", "why": "closing", "timestamp": f"{DAY}T22:00:00"}]
        self.assertEqual(self.post("101", "22:00", offline_actions=off)["offline_actions"], 0)
        future = [{"ac_id": "101-A", "rule": "BR-12", "why": "closing", "timestamp": "2099-01-01T00:00:00"}]
        self.assertEqual(self.post("101", "22:30", offline_actions=future)["offline_actions"], 0)
        self.assertEqual(self.decisions("101-A")[0]["source"], "system")  # רק הכיבוי של השרת עצמו
        self.assertNotIn("בלי שרת", self.decisions("101-A")[0]["reason"])

    def test_protection_only_from_a_computer_room(self):
        on = [{"ac_id": "101-A", "rule": "BR-10", "why": "hot", "timestamp": f"{DAY}T12:00:00"}]
        self.assertEqual(self.post("101", "12:10", offline_actions=on)["offline_actions"], 0)

    def test_closing_failed_alerts_the_caretaker(self):
        failed = [{"ac_id": "101-A", "rule": "BR-12", "why": "closing", "timestamp": f"{DAY}T22:00:00"},
                  {"ac_id": "101-A", "rule": "BR-12", "why": "closing_failed", "timestamp": f"{DAY}T22:06:00"}]
        self.post("101", "22:30", amps=ON_AMPS, offline_actions=failed)
        with connect(self.path) as conn:
            alerts = [dict(r) for r in conn.execute("SELECT type, ac_id, message FROM alerts")]
            is_on = conn.execute("SELECT is_on FROM acs WHERE id = '101-A'").fetchone()[0]
        self.assertEqual([(a["type"], a["ac_id"]) for a in alerts], [("command_failed", "101-A")])
        self.assertEqual(is_on, 1)  # היומן חוזר למצב האמיתי

    def test_bad_items_are_skipped(self):
        bad = [
            "text",
            {"ac_id": ["101-A"], "rule": "BR-12", "why": "closing"},  # לא טקסט
            {"ac_id": "101-A", "rule": {"a": 1}, "why": "closing"},
            {"ac_id": "201-A", "rule": "BR-12", "why": "closing"},     # לא בחדר הזה
            {"ac_id": "101-A", "rule": "BR-06", "why": "closing"},     # כלל אחר
            {"ac_id": "101-A", "rule": "BR-12", "why": "hot"},         # סיבה של כלל אחר
            {"ac_id": "101-A", "rule": "BR-12", "why": "closing", "timestamp": "אתמול"},
        ]
        good = {"ac_id": "101-B", "rule": "BR-12", "why": "closing"}  # בלי שעון: זמן ההודעה
        self.assertEqual(self.post("101", "22:10", offline_actions=[*bad, good])["offline_actions"], 1)
        # 101-A נסגר רק על ידי השרת (סוגר את מה שעוד לא נסגר), לא מהדיווח המזויף
        self.assertFalse(any("בלי שרת" in d["reason"] for d in self.decisions("101-A")))
        self.assertEqual(self.decisions("101-B")[0]["timestamp"], f"{DAY}T22:10:00")

    def test_would_do_in_monitoring_mode(self):
        on = [{"ac_id": "401-A", "rule": "BR-10", "why": "hot", "timestamp": f"{DAY}T12:00:00", "would_do": True}]
        self.post("401", "12:10", room_temp=30.5, offline_actions=on)
        self.assertEqual(self.decisions("401-A")[0]["would_do"], 1)


if __name__ == "__main__":
    unittest.main()
