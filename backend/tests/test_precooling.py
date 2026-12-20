"""קירור מראש ותחזית מזג אוויר (אישיו #20)."""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import commands
import weather
from db.database import connect
from db.seed import seed
from commands import send_command
from precooling import run_precooling
from sensor_readings import save_message

DAY = "2026-12-17"
ROOM = "101"  # 101-A ראשי, 101-B משני


def at(hhmm):
    return f"{DAY}T{hhmm}:00"


class PrecoolingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        # שיעור אחד ב-08:00 בחדר 101, כמו שמערכת השעות (#9) תכתוב לטבלה
        self.sql("DELETE FROM lessons WHERE room_id = ?", ROOM)
        self.add_lesson("08:00", "08:45")

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- עזרים ----------

    def sql(self, sql, *params):
        with connect(self.path) as conn:
            conn.execute(sql, params)

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def add_lesson(self, start, end, cancelled=0):
        self.sql("INSERT INTO lessons (room_id, date, start_time, end_time, subject, is_cancelled) "
                 "VALUES (?, ?, ?, ?, 'חומש', ?)", ROOM, DAY, start, end, cancelled)

    def outside(self, temperature, day=DAY):
        with connect(self.path) as conn:
            weather.set_manual(conn, date.fromisoformat(day), temperature)

    def set_rule(self, code, is_active=None, **params):
        with connect(self.path) as conn:
            rule = conn.execute("SELECT params, is_active FROM rules WHERE code = ?", (code,)).fetchone()
            new_params = {**json.loads(rule["params"]), **params}
            active = rule["is_active"] if is_active is None else int(is_active)
            conn.execute("UPDATE rules SET params = ?, is_active = ? WHERE code = ?",
                         (json.dumps(new_params), active, code))

    def run_at(self, hhmm, room_temp=25.0, presence=True):
        """קריאת חיישנים מהחדר בשעה hhmm, ואז הקירור מראש. מחזירה את הפקודות."""
        with connect(self.path) as conn:
            save_message(conn, {"room_id": ROOM, "timestamp": at(hhmm), "presence": presence,
                                "room_temp": room_temp, "acs": []})
            return [tuple(a) for a in run_precooling(conn, ROOM, at(hhmm))]

    def log(self):
        return self.rows("SELECT ac_id, action, rule_code, would_do FROM decisions ORDER BY id")

    def board_off(self, hhmm, ac_id):
        """אב הבית מכבה מזגן מהלוח בשעה hhmm (BR-11: בתוקף 60 דקות)."""
        with connect(self.path) as conn:
            save_message(conn, {"room_id": ROOM, "timestamp": at(hhmm), "presence": False, "acs": []})
            send_command(conn, ac_id, "off", "פקודה ידנית מהלוח", "dashboard")
        self.sent.clear()


class TestPrecooling(PrecoolingBase):
    def test_31_two_acs_15_minutes_before(self):
        self.outside(31)
        self.assertEqual(self.run_at("07:44"), [])
        self.assertEqual(self.run_at("07:45"), [("101-A", "on"), ("101-B", "on")])
        self.assertEqual({d["rule_code"] for d in self.log()}, {"BR-01"})
        self.assertEqual([p.get("setpoint") for p in self.sent], [24, 24])
        self.assertEqual([p.get("mode") for p in self.sent], ["cool", "cool"])
        self.assertEqual(self.run_at("07:50"), [])  # לא חוזרים על זה

    def test_28_one_ac_10_minutes_before(self):
        self.outside(28)
        self.assertEqual(self.run_at("07:45"), [])
        self.assertEqual(self.run_at("07:49"), [])
        self.assertEqual(self.run_at("07:50"), [("101-A", "on")])
        self.assertEqual(self.log()[0]["rule_code"], "BR-02")

    def test_boundaries(self):
        for temp, expected in ((30, [("101-A", "on")]), (26, [("101-A", "on")]), (25.9, [])):
            with self.subTest(temp=temp):
                self.sql("DELETE FROM commands")
                self.sql("DELETE FROM decisions")
                self.sql("UPDATE acs SET is_on = 0, on_since = NULL")
                self.outside(temp)
                self.assertEqual(self.run_at("07:50"), expected)

    def test_24_no_precooling(self):
        self.outside(24)
        for hhmm in ("07:45", "07:50", "07:55"):
            self.assertEqual(self.run_at(hhmm), [])

    def test_cancelled_lesson_gets_no_cooling(self):
        self.sql("UPDATE lessons SET is_cancelled = 1 WHERE room_id = ?", ROOM)
        self.outside(31)
        self.assertEqual(self.run_at("07:45"), [])
        self.assertEqual(self.run_at("08:10", room_temp=27), [])  # גם לא בזמן השיעור

    def test_lesson_cancelled_after_precooling_started(self):
        self.outside(31)
        self.run_at("07:45")
        self.sql("UPDATE lessons SET is_cancelled = 1 WHERE room_id = ?", ROOM)
        self.assertEqual(self.run_at("07:50"), [("101-A", "off"), ("101-B", "off")])
        self.assertEqual(self.run_at("07:55"), [])

    def test_lesson_removed_by_schedule_counts_as_cancelled(self):
        """מערכת השעות יכולה גם למחוק את השיעור במקום לסמן אותו כמבוטל."""
        self.outside(28)
        self.run_at("07:50")
        self.sql("DELETE FROM lessons WHERE room_id = ?", ROOM)
        self.assertEqual(self.run_at("07:55"), [("101-A", "off")])

    def test_lesson_moved_later_keeps_cooling_if_still_in_window(self):
        self.outside(31)
        self.run_at("07:45")
        self.sql("UPDATE lessons SET start_time = '07:55' WHERE room_id = ?", ROOM)
        self.assertEqual(self.run_at("07:50"), [])

    def test_ac_already_on_is_counted(self):
        self.outside(31)
        self.sql("UPDATE acs SET is_on = 1 WHERE id = '101-A'")
        self.assertEqual(self.run_at("07:45"), [("101-B", "on")])

    def test_back_to_back_lessons_no_extra_commands(self):
        self.add_lesson("08:50", "09:35")
        self.outside(28)
        self.run_at("07:50")
        self.assertEqual(self.run_at("08:40"), [])  # המזגן כבר דולק מהשיעור הקודם

    def test_faulty_main_ac_skipped(self):
        self.sql("UPDATE acs SET status = 'faulty' WHERE id = '101-A'")
        self.outside(28)
        self.assertEqual(self.run_at("07:50"), [("101-B", "on")])
        self.outside(31)
        self.sql("DELETE FROM commands")
        self.sql("DELETE FROM decisions")
        self.sql("UPDATE acs SET is_on = 0")
        self.assertEqual(self.run_at("07:45"), [("101-B", "on")])  # רק מזגן אחד תקין

    def test_board_off_ac_is_not_precooled(self):
        self.board_off("07:00", "101-A")  # בתוקף עד 08:00
        self.outside(31)
        self.assertEqual(self.run_at("07:45"), [("101-B", "on")])
        self.assertNotIn("101-A", [p["ac_id"] for p in self.sent])

    def test_no_other_ac_no_precooling(self):
        self.sql("UPDATE acs SET status = 'faulty' WHERE id = '101-B'")
        self.board_off("07:00", "101-A")
        self.outside(28)
        self.assertEqual(self.run_at("07:50"), [])
        self.assertEqual(self.sent, [])

    def test_board_off_expired_is_precooled(self):
        self.board_off("06:45", "101-A")  # בתוקף עד 07:45
        self.outside(28)
        self.assertEqual(self.run_at("07:50"), [("101-A", "on")])

    def test_rule_turned_off(self):
        self.set_rule("BR-01", is_active=False)
        self.outside(31)
        self.assertEqual(self.run_at("07:45"), [])

    def test_rule_values_from_rules_screen(self):
        self.set_rule("BR-02", minutes_before=20)
        self.outside(28)
        self.assertEqual(self.run_at("07:40"), [("101-A", "on")])

    def test_setpoint_from_br05(self):
        self.set_rule("BR-05", cool_setpoint=23)
        self.outside(28)
        self.run_at("07:50")
        self.assertEqual(self.sent[0]["setpoint"], 23)

    def test_monitoring_only_logs_once(self):
        self.sql("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.outside(31)
        self.run_at("07:45")
        self.run_at("07:50")
        self.assertEqual(self.sent, [])
        self.assertEqual([(d["ac_id"], d["would_do"]) for d in self.log()], [("101-A", 1), ("101-B", 1)])

    def test_forecast_of_lesson_start_hour(self):
        """שיעור ב-09:00: התחזית של 09:00 קובעת, לא של 08:00."""
        self.sql("DELETE FROM lessons WHERE room_id = ?", ROOM)
        self.add_lesson("09:00", "09:45")
        self.outside(24)
        self.sql("UPDATE weather_forecast SET temperature = 31 WHERE hour = ?", f"{DAY}T09:00")
        self.assertEqual(self.run_at("08:45"), [("101-A", "on"), ("101-B", "on")])


class TestInLesson(PrecoolingBase):
    def test_cool_day_turns_on_only_above_24(self):
        self.outside(24)
        self.assertEqual(self.run_at("08:05", room_temp=24), [])
        self.assertEqual(self.run_at("08:10", room_temp=24.5), [("101-A", "on")])
        self.assertEqual(self.log()[0]["rule_code"], "BR-03")
        self.assertEqual(self.run_at("08:15", room_temp=25), [])

    def test_br03_skips_board_off_ac(self):
        self.board_off("07:30", "101-A")  # בתוקף עד 08:30
        self.outside(24)
        self.assertEqual(self.run_at("08:10", room_temp=26), [("101-B", "on")])

    def test_not_before_lesson_or_after(self):
        self.outside(24)
        self.assertEqual(self.run_at("07:55", room_temp=27), [])
        self.assertEqual(self.run_at("08:45", room_temp=27), [])

    def test_empty_room_not_cooled(self):
        self.outside(24)
        self.assertEqual(self.run_at("08:10", room_temp=27, presence=False), [])

    def test_no_forecast_works_like_cool_day(self):
        self.assertEqual(self.run_at("07:45"), [])  # אין תחזית: אין קירור מראש
        self.assertEqual(self.run_at("08:10", room_temp=26), [("101-A", "on")])

    def test_hot_day_not_br03(self):
        self.outside(28)
        self.sql("UPDATE rules SET is_active = 0 WHERE code = 'BR-02'")
        self.assertEqual(self.run_at("08:10", room_temp=27), [])

    def test_once_per_lesson(self):
        self.outside(24)
        self.run_at("08:10", room_temp=26)
        self.sql("UPDATE acs SET is_on = 0")  # כובה בשלט
        self.assertEqual(self.run_at("08:15", room_temp=26), [])


class TestWeather(PrecoolingBase):
    def setUp(self):
        super().setUp()
        self.clock = datetime(2026, 12, 17, 7, 0)
        self.calls = 0
        self.response = {f"{DAY}T{h:02d}:00": 20.0 + h for h in range(24)}
        self.old = weather.fetch_forecast, weather.wall_clock, os.environ.get("AKLIMA_WEATHER_FETCH")
        weather.fetch_forecast = self.fake_fetch
        weather.wall_clock = lambda: self.clock
        os.environ["AKLIMA_WEATHER_FETCH"] = "on"

    def tearDown(self):
        weather.fetch_forecast, weather.wall_clock, fetch = self.old
        os.environ["AKLIMA_WEATHER_FETCH"] = fetch or "off"
        super().tearDown()

    def fake_fetch(self):
        self.calls += 1
        if self.response is None:
            raise weather.WeatherError("אין אינטרנט")
        return dict(self.response)

    def temp(self, hour):
        with connect(self.path) as conn:
            return weather.outside_temp_at(conn, datetime.fromisoformat(f"{DAY}T{hour}"))

    def test_fetch_once_an_hour(self):
        self.run_at("07:00")
        self.run_at("07:05")
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.temp("08:30"), 28.0)
        self.clock += timedelta(minutes=59)
        self.run_at("07:10")
        self.assertEqual(self.calls, 1)
        self.clock += timedelta(minutes=1)
        self.run_at("07:15")
        self.assertEqual(self.calls, 2)

    def test_failure_keeps_last_forecast(self):
        self.run_at("07:00")
        self.response = None
        self.clock += timedelta(hours=1)
        self.run_at("07:05")
        self.assertEqual(self.temp("08:00"), 28.0)
        last = self.rows("SELECT ok FROM weather_fetches ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(last["ok"], 0)

    def test_fetched_forecast_drives_precooling(self):
        self.response[f"{DAY}T08:00"] = 31.0
        self.assertEqual(self.run_at("07:45"), [("101-A", "on"), ("101-B", "on")])

    def test_manual_not_overwritten(self):
        self.outside(31)
        self.run_at("07:00")
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.temp("08:00"), 31.0)
        with connect(self.path) as conn:
            weather.clear_manual(conn, date.fromisoformat(DAY))
        self.run_at("07:05")
        self.assertEqual(self.temp("08:00"), 28.0)

    def test_fetch_off(self):
        os.environ["AKLIMA_WEATHER_FETCH"] = "off"
        self.run_at("07:00")
        self.assertEqual(self.calls, 0)

    def test_parse_open_meteo(self):
        data = {"hourly": {"time": ["2026-12-17T08:00", "2026-12-17T09:00", "2026-12-17T10:00"],
                           "temperature_2m": [18.4, None, 21.0]}}
        self.assertEqual(weather.parse_forecast(data), {"2026-12-17T08:00": 18.4, "2026-12-17T10:00": 21.0})
        for bad in ({}, {"hourly": {"time": [], "temperature_2m": []}}, None):
            with self.assertRaises(weather.WeatherError):
                weather.parse_forecast(bad)


class TestEndpoints(PrecoolingBase):
    """דרך השרת: התשובה לקריאת חיישנים, ו-GET /api/weather."""

    def setUp(self):
        super().setUp()
        from tests.device_auth import DeviceClient as TestClient

        from main import app
        self.client = TestClient(app)

    def test_readings_response_has_precooling(self):
        self.outside(31)
        res = self.client.post("/api/sensors/readings", json={
            "room_id": ROOM, "timestamp": at("07:45"), "presence": True, "room_temp": 25.0, "acs": []})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["precooling"], [["101-A", "on"], ["101-B", "on"]])

    def test_weather_endpoint(self):
        self.outside(31)
        self.run_at("07:00")
        self.assertEqual(self.client.get("/api/weather").status_code, 401)
        token = self.client.post("/api/login", json={"username": "caretaker", "password": "1234"})
        headers = {"Authorization": f"Bearer {token.json()['token']}"}
        data = self.client.get("/api/weather", headers=headers).json()
        self.assertEqual(data["location"], "בני ברק")
        self.assertEqual(len(data["hours"]), 24)
        self.assertEqual(data["hours"][8], {"hour": f"{DAY}T08:00", "temperature": 31.0, "source": "manual"})
        self.assertEqual(data["outside_now"], 31.0)  # לפס העליון במסכים (#108)

    def test_fetch_does_not_lock_the_database(self):
        """המשיכה לוקחת כמה שניות ברשת. בזמן הזה חדר אחר צריך להצליח לכתוב למסד."""
        writes = []

        def fetch_while_another_room_writes():
            other = sqlite3.connect(self.path, timeout=0.1)
            try:
                other.execute("UPDATE settings SET value = value WHERE key = 'closing_time'")
                other.commit()
                writes.append("ok")
            except sqlite3.OperationalError as e:
                writes.append(str(e))
            finally:
                other.close()
            raise weather.WeatherError("אין אינטרנט")

        old = weather.fetch_forecast, os.environ.get("AKLIMA_WEATHER_FETCH")
        weather.fetch_forecast = fetch_while_another_room_writes
        os.environ["AKLIMA_WEATHER_FETCH"] = "on"
        try:
            res = self.client.post("/api/sensors/readings", json={
                "room_id": ROOM, "timestamp": at("07:00"), "presence": True, "room_temp": 22.0, "acs": []})
        finally:
            weather.fetch_forecast, fetch = old
            os.environ["AKLIMA_WEATHER_FETCH"] = fetch or "off"
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(writes, ["ok"])


if __name__ == "__main__":
    unittest.main()
