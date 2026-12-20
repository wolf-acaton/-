import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from db.database import connect
from db.seed import seed

ON_AMPS = 9.8
OFF_AMPS = 0.05
DAY = "2026-12-17"
NEXT_DAY = "2026-12-18"
ALL_ACS = 76  # 38 חדרים, 2 מזגנים בכל חדר
# בדמו: 101-A עם קונטקטור, 101-B ו-102-A בלי. בחדר מחשבים 401 לשני המזגנים יש קונטקטור.


def reading(room_id, timestamp, a_amps=OFF_AMPS, b_amps=OFF_AMPS):
    return {
        "room_id": room_id,
        "timestamp": timestamp,
        "presence": False,
        "room_temp": 25.0,
        "acs": [
            {"ac_id": f"{room_id}-A", "temp_near_ac": 25.0, "current_amps": a_amps},
            {"ac_id": f"{room_id}-B", "temp_near_ac": 25.0, "current_amps": b_amps},
        ],
    }


class TestNightShutdown(unittest.TestCase):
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

    def send(self, room_id, when, **amps):
        """when: "22:00" ביום הראשון, או זמן מלא."""
        timestamp = when if "T" in when else f"{DAY}T{when}:00"
        res = self.client.post("/api/sensors/readings", json=reading(room_id, timestamp, **amps))
        self.assertEqual(res.status_code, 200, res.text)
        return [tuple(a) for a in res.json()["night_shutdown"]]

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def sql(self, sql, *params):
        with connect(self.path) as conn:
            conn.execute(sql, params)

    def set_setting(self, key, value):
        self.sql("UPDATE settings SET value = ? WHERE key = ?", value, key)

    def set_rule(self, code, is_active=None, **params):
        with connect(self.path) as conn:
            rule = conn.execute("SELECT params, is_active FROM rules WHERE code = ?", (code,)).fetchone()
            new_params = {**json.loads(rule["params"]), **params}
            active = rule["is_active"] if is_active is None else int(is_active)
            conn.execute("UPDATE rules SET params = ?, is_active = ? WHERE code = ?",
                         (json.dumps(new_params), active, code))

    def night_log(self, ac_id=None, action=None):
        sql = "SELECT ac_id, action, source FROM decisions WHERE rule_code = 'BR-12'"
        params = []
        for column, value in (("ac_id", ac_id), ("action", action)):
            if value is not None:
                sql += f" AND {column} = ?"
                params.append(value)
        return self.rows(sql + " ORDER BY id", *params)

    def relay_payloads(self):
        return [p for p in self.sent if p.get("channel") == "relay"]

    def shut_down_and_disconnect_101(self):
        """22:00 כיבוי לכולם, 22:05 החיישנים בחדר 101 מראים שכבו: 101-A מנותק."""
        self.send("101", "22:00")
        self.assertEqual(self.send("101", "22:05"), [("101-A", "relay_off")])

    # ---------- שעת הסגירה ----------

    def test_nothing_happens_before_closing_time(self):
        self.assertEqual(self.send("101", "21:59"), [])
        self.assertEqual(self.night_log(), [])
        self.assertEqual(self.sent, [])

    def test_at_closing_time_every_ac_gets_off(self):
        actions = self.send("101", "22:00")
        self.assertEqual(len(actions), ALL_ACS)
        self.assertEqual({action for _, action in actions}, {"off"})
        self.assertIn(("401-A", "off"), actions)  # גם חדרי המחשבים מכובים ב-IR
        log = self.night_log(action="off")
        self.assertEqual(len(log), ALL_ACS)
        self.assertEqual({entry["source"] for entry in log}, {"system"})
        self.assertEqual(len(self.sent), ALL_ACS)
        self.assertEqual(self.relay_payloads(), [])  # עוד לא מנתקים: קודם בודקים שכבו

    def test_off_is_sent_once_a_night(self):
        self.send("101", "22:00")
        self.assertEqual(self.send("102", "22:00"), [])
        self.assertNotIn("off", [action for _, action in self.send("103", "22:05")])
        self.assertEqual(len(self.night_log(action="off")), ALL_ACS)

    def test_ac_is_disconnected_only_after_it_is_verified_off(self):
        self.send("101", "22:00")
        self.assertEqual(self.night_log(action="relay_off"), [])
        self.assertEqual(self.send("101", "22:05"), [("101-A", "relay_off")])  # ל-101-B אין קונטקטור
        self.assertEqual(self.relay_payloads(), [{"ac_id": "101-A", "action": "off", "channel": "relay"}])
        self.assertEqual(self.send("101", "22:10"), [])  # לא מנתקים פעמיים
        status = self.rows("SELECT status FROM commands WHERE ac_id = '101-A' AND action = 'off'")
        self.assertEqual(status, [{"status": "verified"}])

    def test_computer_rooms_are_turned_off_but_not_disconnected(self):
        self.send("401", "22:00")
        self.assertEqual(self.send("401", "22:05"), [])
        verified = self.rows("SELECT ac_id FROM commands WHERE ac_id LIKE '401-%' AND status = 'verified'")
        self.assertEqual(len(verified), 2)
        self.assertEqual(self.night_log(ac_id="401-A", action="relay_off"), [])

    def test_computer_rooms_are_disconnected_when_the_rule_says_so(self):
        self.set_rule("BR-12", except_computer_rooms=False)
        self.send("401", "22:00")
        self.assertEqual(self.send("401", "22:05"), [("401-A", "relay_off"), ("401-B", "relay_off")])

    def test_failed_off_is_not_disconnected(self):
        self.send("101", "22:00", a_amps=ON_AMPS)
        self.assertEqual(self.send("101", "22:05", a_amps=ON_AMPS), [])  # נשלח שוב (#17)
        self.assertEqual(self.send("101", "22:10", a_amps=ON_AMPS), [])  # נכשל
        self.assertEqual(self.night_log(ac_id="101-A", action="relay_off"), [])
        alerts = self.rows("SELECT type FROM alerts WHERE ac_id = '101-A'")
        self.assertEqual(alerts, [{"type": "command_failed"}])  # ההתראה של #17

    def test_ac_without_sensor_data_is_not_disconnected_and_alerts_after_15_minutes(self):
        self.send("101", "22:00")
        self.send("101", "22:14")
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE ac_id = '103-A'"), [])
        self.send("101", "22:15")
        alerts = self.rows("SELECT type, recipient_role, message FROM alerts WHERE ac_id = '103-A'")
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["type"], "night_off_unverified")
        self.assertEqual(alerts[0]["recipient_role"], "caretaker")
        self.assertIn("103-A", alerts[0]["message"])
        self.send("101", "22:20")
        self.assertEqual(len(self.rows("SELECT * FROM alerts WHERE ac_id = '103-A'")), 1)  # פעם אחת
        self.assertEqual(self.night_log(ac_id="103-A", action="relay_off"), [])
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE ac_id = '101-A'"), [])  # אומת, אין התראה

    def test_alert_wait_follows_br_18b(self):
        self.set_rule("BR-18b", sensor_fault_after_min=30)
        self.send("101", "22:00")
        self.send("101", "22:15")
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE ac_id = '103-A'"), [])
        self.send("101", "22:30")
        self.assertEqual(len(self.rows("SELECT * FROM alerts WHERE ac_id = '103-A'")), 1)

    def test_late_data_still_disconnects(self):
        self.send("101", "22:00")
        self.send("101", "22:20")
        self.assertEqual(self.send("103", "22:25"), [("103-A", "relay_off")])

    # ---------- שינוי השעה ----------

    def test_closing_time_from_the_settings_screen(self):
        res = self.client.post("/api/login", json={"username": "caretaker", "password": "1234"})
        headers = {"Authorization": f"Bearer {res.json()['token']}"}
        res = self.client.put("/api/settings/closing_time", json={"value": "21:00"}, headers=headers)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.send("101", "20:59"), [])
        self.assertEqual(len(self.send("101", "21:00")), ALL_ACS)

    def test_closing_time_that_already_passed_shuts_down_at_the_next_reading(self):
        self.send("101", "21:30")
        self.set_setting("closing_time", "21:00")
        self.assertEqual(len(self.send("101", "21:35")), ALL_ACS)

    def test_exception_moves_the_closing_time_of_its_day(self):
        self.sql("INSERT INTO closing_exceptions (date, closing_time, note) VALUES (?, '23:30', 'מסיבה')", DAY)
        self.assertEqual(self.send("101", "22:00"), [])
        self.assertEqual(self.send("101", "23:29"), [])
        self.assertEqual(len(self.send("101", "23:30")), ALL_ACS)

    def test_exception_after_midnight_belongs_to_that_evening(self):
        self.sql("INSERT INTO closing_exceptions (date, closing_time) VALUES (?, '00:30')", DAY)
        self.assertEqual(self.send("101", "23:00"), [])
        self.assertEqual(self.send("101", f"{NEXT_DAY}T00:29:00"), [])
        self.assertEqual(len(self.send("101", f"{NEXT_DAY}T00:30:00")), ALL_ACS)
        self.assertEqual(self.send("101", f"{NEXT_DAY}T00:35:00"), [("101-A", "relay_off")])
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:00:00"), [("101-A", "relay_on")])

    def test_exception_of_another_day_does_not_matter(self):
        self.sql("INSERT INTO closing_exceptions (date, closing_time) VALUES (?, '23:30')", NEXT_DAY)
        self.assertEqual(len(self.send("101", "22:00")), ALL_ACS)

    # ---------- מעקב בלבד וכלל כבוי ----------

    def test_works_in_monitoring_only_mode(self):
        self.set_setting("monitoring_only", "1")
        self.assertEqual(len(self.send("101", "22:00")), ALL_ACS)
        self.assertEqual(self.send("101", "22:05"), [("101-A", "relay_off")])

    def test_relay_buttons_in_monitoring_mode_do_not_stop_the_morning_reconnect(self):
        self.shut_down_and_disconnect_101()
        self.set_setting("monitoring_only", "1")
        with connect(self.path) as conn:   # "חיבור חשמל" מהמסך: במצב מעקב רק נרשם "הייתי עושה"
            commands.send_command(conn, "101-A", "relay_on", "חיבור חשמל", "dashboard")
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:00:00"), [("101-A", "relay_on")])

    def test_database_is_not_locked_while_commands_go_out(self):
        """הפקודות נשלחות אחרי שהמסד נשמר, ובמקביל: לוח איטי לא נועל את המערכת."""
        import sqlite3
        import threading
        import time as clock
        locked, lock = [], threading.Lock()

        def slow_board(payload, url):
            clock.sleep(0.2)
            with lock:   # בזמן השליחה אפשר לכתוב למסד. בדיקה אחת בכל פעם, כדי שלא יחסמו זו את זו
                probe = sqlite3.connect(self.path, timeout=0)
                try:
                    probe.execute("BEGIN IMMEDIATE")
                    probe.rollback()
                except sqlite3.OperationalError:
                    locked.append(payload["ac_id"])
                finally:
                    probe.close()
            return True

        commands.transmit = slow_board
        started = clock.monotonic()
        self.assertEqual(len(self.send("101", "22:00")), ALL_ACS)
        elapsed = clock.monotonic() - started
        self.assertEqual(locked, [])
        self.assertLess(elapsed, 0.2 * ALL_ACS / 4)   # לא אחת אחרי השנייה (15 שניות)

    def test_no_shutdown_when_br_12_is_off(self):
        self.set_rule("BR-12", is_active=False)
        self.assertEqual(self.send("101", "22:00"), [])
        self.assertEqual(self.send("101", "22:05"), [])
        self.assertEqual(self.night_log(), [])

    def test_disconnected_acs_are_reconnected_even_if_br_12_was_turned_off(self):
        self.shut_down_and_disconnect_101()
        self.set_rule("BR-12", is_active=False)
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:00:00"), [("101-A", "relay_on")])

    def test_no_auto_restart_check_when_br_12_is_off(self):
        self.shut_down_and_disconnect_101()
        self.set_rule("BR-12", is_active=False)
        self.send("101", f"{NEXT_DAY}T06:00:00")
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:05:00", a_amps=ON_AMPS), [])

    # ---------- בוקר ----------

    def test_contactors_are_reconnected_at_reconnect_time(self):
        self.shut_down_and_disconnect_101()
        self.assertEqual(self.send("101", f"{NEXT_DAY}T05:55:00"), [])
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:00:00"), [("101-A", "relay_on")])
        self.assertEqual(self.relay_payloads()[-1], {"ac_id": "101-A", "action": "on", "channel": "relay"})
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:05:00"), [])  # לא מחברים פעמיים

    def test_reconnect_time_from_the_settings(self):
        self.set_setting("night_reconnect_time", "05:30")
        self.shut_down_and_disconnect_101()
        self.assertEqual(self.send("101", f"{NEXT_DAY}T05:30:00"), [("101-A", "relay_on")])

    def test_auto_restart_is_turned_off(self):
        self.shut_down_and_disconnect_101()
        self.send("101", f"{NEXT_DAY}T06:00:00")
        actions = self.send("101", f"{NEXT_DAY}T06:05:00", a_amps=ON_AMPS)
        self.assertEqual(actions, [("101-A", "off")])
        reason = self.rows("SELECT reason FROM decisions WHERE ac_id = '101-A' ORDER BY id DESC LIMIT 1")
        self.assertIn("Auto Restart", reason[0]["reason"])
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:10:00", a_amps=ON_AMPS), [])  # לא שולחים שוב
        remote = self.rows("SELECT * FROM decisions WHERE ac_id = '101-A' AND source = 'remote'")
        self.assertEqual(remote, [])  # לא נרשם בטעות כ"שינוי בשלט"

    def test_ac_that_stayed_off_in_the_morning_is_left_alone(self):
        self.shut_down_and_disconnect_101()
        self.send("101", f"{NEXT_DAY}T06:00:00")
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:05:00"), [])
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:10:00"), [])

    def test_auto_restart_check_lasts_15_minutes(self):
        self.shut_down_and_disconnect_101()
        self.send("101", f"{NEXT_DAY}T06:00:00")
        self.send("101", f"{NEXT_DAY}T06:10:00")
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:15:00", a_amps=ON_AMPS), [("101-A", "off")])

    def test_after_15_minutes_a_running_ac_is_not_auto_restart(self):
        self.shut_down_and_disconnect_101()
        self.send("101", f"{NEXT_DAY}T06:00:00")
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:16:00", a_amps=ON_AMPS), [])

    def test_ac_that_was_not_disconnected_is_not_checked_in_the_morning(self):
        self.shut_down_and_disconnect_101()
        self.send("101", f"{NEXT_DAY}T06:00:00")
        self.assertEqual(self.send("102", f"{NEXT_DAY}T06:05:00", a_amps=ON_AMPS), [])

    def test_ac_turned_on_on_purpose_after_reconnect_is_not_auto_restart(self):
        self.shut_down_and_disconnect_101()
        self.send("101", f"{NEXT_DAY}T06:00:00")
        with connect(self.path) as conn:
            commands.send_command(conn, "101-A", "on", "הדלקה מהלוח", "dashboard")
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:05:00", a_amps=ON_AMPS), [])

    def test_ac_that_lost_its_contactor_is_not_reconnected(self):
        self.shut_down_and_disconnect_101()
        self.sql("UPDATE acs SET can_remote_power = 0 WHERE id = '101-A'")
        self.assertEqual(self.send("101", f"{NEXT_DAY}T06:00:00"), [])  # ולא שגיאה שמפילה את הקריאה

    def test_timestamp_with_time_zone_is_accepted(self):
        actions = self.send("101", f"{DAY}T22:00:00+02:00")
        self.assertEqual(len(actions), ALL_ACS)

    def test_next_night_starts_again(self):
        self.shut_down_and_disconnect_101()
        self.send("101", f"{NEXT_DAY}T06:00:00")
        self.assertEqual(self.send("101", f"{NEXT_DAY}T21:59:00"), [])
        self.assertEqual(len(self.send("101", f"{NEXT_DAY}T22:00:00")), ALL_ACS)
        self.assertEqual(self.send("101", f"{NEXT_DAY}T22:05:00"), [("101-A", "relay_off")])


if __name__ == "__main__":
    unittest.main()
