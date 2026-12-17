"""הגנה על חדרי מחשבים (אישיו #39, BR-10) ושבתות וחגים.

כל קריאה עוברת את מה ש-POST /api/sensors/readings עושה:
שמירה, בדיקת פקודות, כיבוי לילה, והגנה על חדרי מחשבים.
"""

import shutil
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import commands
from api.settings import SettingsError, update_rule, update_setting
from computer_rooms import run_computer_room_protection
from db.database import connect
from db.seed import seed
from holidays import closed_day_name, closed_window, hebrew_to_date, holidays_in
from night_shutdown import run_night_shutdown
from sensor_readings import save_message

ON_AMPS = 9.8
OFF_AMPS = 0.05
THURSDAY = "2026-12-17"
FRIDAY = "2026-12-18"
SHABBAT = "2026-12-19"


class Base(unittest.TestCase):
    data = "demo"

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data=self.data, lessons_date=THURSDAY)
        self.sent = []
        patcher = mock.patch.object(commands, "transmit", lambda payload, url: self.sent.append(payload) or True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def post(self, message):
        """בדיוק מה שה-endpoint עושה. מחזיר את הפקודות של ההגנה."""
        with connect(self.path) as conn:
            save_message(conn, message)
            commands.process_reading(conn, message["room_id"], message["timestamp"])
            run_night_shutdown(conn, message["timestamp"])
            return run_computer_room_protection(conn, message["room_id"], message["timestamp"])

    def send(self, when, temp, a=OFF_AMPS, b=OFF_AMPS, presence=False, room="401"):
        """חדר מחשבים בדמו: שני מזגנים עם מד זרם."""
        return self.post({
            "room_id": room, "timestamp": when, "presence": presence, "room_temp": temp,
            "acs": [{"ac_id": f"{room}-A", "temp_near_ac": temp, "current_amps": a},
                    {"ac_id": f"{room}-B", "temp_near_ac": temp, "current_amps": b}],
        })

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [tuple(r) for r in conn.execute(sql, params)]

    def rule_log(self):
        return self.rows("SELECT ac_id, action FROM decisions WHERE rule_code = 'BR-10' ORDER BY id")


class TestProtection(Base):
    def test_hot_empty_room_turns_one_ac_on_then_off(self):
        self.assertEqual(self.send(f"{THURSDAY}T13:00:00", 30.4), [("401-A", "on")])
        self.assertEqual(self.sent[-1], {"ac_id": "401-A", "action": "on"})
        # still hot, the command is being checked: no second AC and no second command
        self.assertEqual(self.send(f"{THURSDAY}T13:05:00", 30.6, a=ON_AMPS), [])
        self.assertEqual(self.send(f"{THURSDAY}T13:30:00", 29.0, a=ON_AMPS), [])
        self.assertEqual(self.send(f"{THURSDAY}T13:45:00", 28.0, a=ON_AMPS), [("401-A", "off")])
        self.assertEqual(self.rule_log(), [("401-A", "on"), ("401-A", "off")])

    def test_below_on_temperature_does_nothing(self):
        self.assertEqual(self.send(f"{THURSDAY}T13:00:00", 29.9), [])
        self.assertEqual(self.sent, [])

    def test_does_not_turn_off_when_someone_is_in_the_room(self):
        self.send(f"{THURSDAY}T13:00:00", 31)
        self.send(f"{THURSDAY}T13:05:00", 30, a=ON_AMPS, presence=True)
        self.assertEqual(self.send(f"{THURSDAY}T13:40:00", 27.5, a=ON_AMPS, presence=True), [])

    def test_does_not_turn_off_an_ac_the_girls_turned_on(self):
        # turned on with the remote (two readings in a row) - not the rule's AC
        self.send(f"{THURSDAY}T10:00:00", 26, b=ON_AMPS)
        self.send(f"{THURSDAY}T10:05:00", 26, b=ON_AMPS)
        self.assertEqual(self.rows("SELECT ac_id, source FROM decisions"), [("401-B", "remote")])
        self.assertEqual(self.send(f"{THURSDAY}T10:10:00", 27, b=ON_AMPS), [])

    def test_already_running_ac_is_enough(self):
        self.assertEqual(self.send(f"{THURSDAY}T13:00:00", 31, b=ON_AMPS), [])

    def test_at_night_after_the_night_shutdown(self):
        self.send(f"{THURSDAY}T22:00:00", 27)      # closing time: every AC off
        self.assertEqual(self.send(f"{THURSDAY}T23:00:00", 30.0), [("401-A", "on")])
        self.assertEqual(self.send(f"{FRIDAY}T02:00:00", 27.9, a=ON_AMPS), [("401-A", "off")])

    def test_faulty_main_ac_uses_the_other_one(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET status = 'faulty' WHERE id = '401-A'")
        self.assertEqual(self.send(f"{THURSDAY}T13:00:00", 31), [("401-B", "on")])

    def test_no_usable_ac_alerts_the_caretaker_once(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET status = 'faulty' WHERE room_id = '401'")
        self.assertEqual(self.send(f"{THURSDAY}T13:00:00", 31), [])
        self.send(f"{THURSDAY}T13:05:00", 32)
        alerts = self.rows("SELECT type, recipient_role FROM alerts WHERE type = 'computer_room_hot'")
        self.assertEqual(alerts, [("computer_room_hot", "caretaker")])

    def test_ac_that_does_not_respond_then_the_next_one(self):
        self.send(f"{THURSDAY}T13:00:00", 31)          # 401-A on
        self.send(f"{THURSDAY}T13:05:00", 31)          # no response: resent
        self.send(f"{THURSDAY}T13:10:00", 31)          # no response again: failed
        self.assertEqual(self.rows("SELECT status FROM commands WHERE ac_id = '401-A'"), [("failed",)])
        self.assertEqual(self.send(f"{THURSDAY}T13:20:00", 31.5), [("401-B", "on")])

    def test_rule_turned_off_on_the_settings_screen(self):
        with connect(self.path) as conn:
            update_rule(conn, "BR-10", {"is_active": False})
        self.assertEqual(self.send(f"{THURSDAY}T13:00:00", 35), [])

    def test_new_values_from_the_settings_screen(self):
        with connect(self.path) as conn:
            update_rule(conn, "BR-10", {"params": {"on_at": 27, "off_at": 25}})
        self.assertEqual(self.send(f"{THURSDAY}T13:00:00", 27), [("401-A", "on")])

    def test_off_must_be_below_on(self):
        for params in ({"off_at": 30}, {"on_at": 27}, {"on_at": 26, "off_at": 28}):
            with self.assertRaises(SettingsError), connect(self.path) as conn:   # a new connection, like every API call
                update_rule(conn, "BR-10", {"params": params})
        self.assertEqual(self.rows("SELECT params FROM rules WHERE code = 'BR-10'"), [('{"on_at": 30, "off_at": 28}',)])

    def test_classroom_and_missing_temperature_are_ignored(self):
        self.assertEqual(self.send(f"{THURSDAY}T13:00:00", 33, room="101"), [])
        self.assertEqual(self.post({"room_id": "401", "timestamp": f"{THURSDAY}T13:05:00", "presence": False,
                                    "acs": [{"ac_id": "401-A"}, {"ac_id": "401-B"}]}), [])

    def test_monitoring_only_logs_once_and_sends_nothing(self):
        with connect(self.path) as conn:
            update_setting(conn, "monitoring_only", {"value": True})
        self.send(f"{THURSDAY}T13:00:00", 31)
        self.send(f"{THURSDAY}T13:05:00", 31)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows("SELECT ac_id, would_do FROM decisions WHERE rule_code = 'BR-10'"), [("401-A", 1)])


class TestShabbatAndHolidays(Base):
    def test_shabbat_closed(self):
        for when in (f"{FRIDAY}T14:00:00", f"{FRIDAY}T23:00:00", f"{SHABBAT}T12:00:00", f"{SHABBAT}T20:55:00"):
            self.assertEqual(self.send(when, 33), [], when)
        self.assertEqual(self.rule_log(), [])

    def test_before_and_after_shabbat(self):
        self.assertEqual(self.send(f"{FRIDAY}T13:55:00", 31), [("401-A", "on")])
        self.assertEqual(self.send(f"{SHABBAT}T21:00:00", 27, a=ON_AMPS), [("401-A", "off")])

    def test_yom_kippur_closed(self):
        # יום כיפור תשפ"ז: יום שני 21.9.2026
        self.assertEqual(self.send("2026-09-20T13:59:00", 31), [("401-A", "on")])
        self.assertEqual(self.send("2026-09-21T12:00:00", 33, a=ON_AMPS), [])
        self.assertEqual(self.send("2026-09-21T21:00:00", 27, a=ON_AMPS), [("401-A", "off")])

    def test_chol_hamoed_is_a_regular_day(self):
        self.assertEqual(self.send("2026-09-29T12:00:00", 31), [("401-A", "on")])   # ד' חול המועד סוכות

    def test_closed_hours_from_the_settings_screen(self):
        with connect(self.path) as conn:
            update_setting(conn, "holiday_closed_from", {"value": "12:00"})
            update_setting(conn, "holiday_closed_until", {"value": "19:00"})
        self.assertEqual(self.send(f"{FRIDAY}T12:30:00", 33), [])
        self.assertEqual(self.send(f"{SHABBAT}T19:00:00", 33), [("401-A", "on")])


class TestCalendar(unittest.TestCase):
    def test_known_dates(self):
        known = {
            (5784, 7, 1): "2023-09-16", (5785, 1, 15): "2025-04-13", (5785, 3, 6): "2025-06-02",
            (5786, 7, 1): "2025-09-23", (5786, 1, 15): "2026-04-02", (5786, 3, 6): "2026-05-22",
            (5787, 7, 1): "2026-09-12", (5787, 7, 10): "2026-09-21", (5787, 7, 15): "2026-09-26",
            (5787, 7, 22): "2026-10-03", (5787, 1, 15): "2027-04-22",
        }
        for hebrew, gregorian in known.items():
            self.assertEqual(hebrew_to_date(*hebrew).isoformat(), gregorian, hebrew)

    def test_eight_yom_tov_days_every_year(self):
        for year in range(2024, 2041):
            self.assertEqual(len(holidays_in(year)), 8, year)

    def test_rosh_hashana_never_on_sunday_wednesday_friday(self):
        for hebrew_year in range(5780, 5850):
            self.assertNotIn(hebrew_to_date(hebrew_year, 7, 1).weekday(), (6, 2, 4), hebrew_year)

    def test_closed_days(self):
        self.assertEqual(closed_day_name(date(2026, 12, 19)), "שבת")
        self.assertEqual(closed_day_name(date(2026, 9, 13)), "ראש השנה")
        self.assertIsNone(closed_day_name(date(2026, 12, 17)))
        # two days of Rosh Hashana straight into Shabbat-less week: closed from erev until motzei day 2
        self.assertIsNotNone(closed_window(datetime(2026, 9, 12, 22, 0)))
        self.assertIsNotNone(closed_window(datetime(2026, 9, 13, 20, 59)))
        self.assertIsNone(closed_window(datetime(2026, 9, 13, 21, 0)))


class TestRealServerRoom(Base):
    """חדר השרתים 104 בבניין האמיתי: מזגן אחד, בלי מד זרם (רק טמפרטורה ליד המזגן)."""
    data = "real"

    def send_104(self, when, temp, air):
        return self.post({"room_id": "104", "timestamp": when, "presence": False, "room_temp": temp,
                          "acs": [{"ac_id": "104-A", "temp_near_ac": air}]})

    def test_server_room(self):
        self.assertEqual(self.send_104(f"{THURSDAY}T23:00:00", 30.2, 30.2), [("104-A", "on")])
        self.assertEqual(self.send_104(f"{THURSDAY}T23:05:00", 29.5, 22.0), [])   # cold air: running
        self.assertEqual(self.send_104(f"{THURSDAY}T23:40:00", 28.0, 21.0), [("104-A", "off")])


if __name__ == "__main__":
    unittest.main()
