"""זיהוי אוטומטי של חשד לתקלה (אישיו #32, FR-26, BR-14). מתיקיית backend:
    python -m unittest tests.test_fault_detection -v

הקריאות עוברות בכתובת האמיתית /api/sensors/readings, כמו מהלוח בחדר.
בחדר 101: למזגן 101-A יש חיישן זרם (2.5 קוט"ש = כ-10.9 אמפר), ל-101-B אין.
"""

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
import fault_detection
from commands import send_command
from db.database import connect
from db.seed import seed
from tests.clock import use_system_clock

DAY = "2026-12-17"
WORKING = 9.8      # המדחס עובד
FAN = 0.4          # רק המאוורר (המדחס נח)
OFF = 0.05
HIGH = 17.5        # יותר מ-150% מהרגיל
ROOM = 26.0
WARM_AIR = 26.3    # אוויר שלא קר מהחדר: המזגן לא מקרר
COLD_AIR = 15.0    # אוויר קר: המזגן מקרר
HOT_AIR = 35.0     # אוויר חם: המזגן מחמם


def times(start, end, step=5):
    t = datetime.fromisoformat(f"{DAY}T{start}:00")
    stop = datetime.fromisoformat(f"{DAY}T{end}:00")
    while t <= stop:
        yield t.strftime("%H:%M")
        t += timedelta(minutes=step)


class FaultDetectionBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=DAY)
        self.addCleanup(use_system_clock(self.path, default="2026-12-17T23:59:00"))  # tests/clock.py
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        self.sent = []
        self.old_transmit = commands.transmit
        commands.transmit = lambda payload, url: self.sent.append(payload) or True
        with connect(self.path) as conn:
            # בלי שיעורים: הכללים של חלק א' לא שולחים פקודות באמצע
            conn.execute("DELETE FROM lessons")
            conn.execute("UPDATE acs SET has_current_sensor = 1, power_kw = 2.5 WHERE id = '101-A'")
            conn.execute("UPDATE acs SET has_current_sensor = 0 WHERE id = '101-B'")
        from main import app
        self.client = TestClient(app)
        self.headers = {}

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- helpers ----------

    def send(self, hhmm, a_amps=WORKING, a_temp=WARM_AIR, room_temp=ROOM, b_temp=None, presence=True,
             room="101"):
        if b_temp is None:
            # המזגן השני תקין: אם המערכת הדליקה אותו (המזגן השני ברגע החשד, #33), הוא מקרר
            b_temp = COLD_AIR if self.b_turned_on(room) else room_temp
        message = {"room_id": room, "timestamp": f"{DAY}T{hhmm}:00", "presence": presence,
                   "room_temp": room_temp,
                   "acs": [{"ac_id": f"{room}-A", "temp_near_ac": a_temp, "current_amps": a_amps},
                           {"ac_id": f"{room}-B", "temp_near_ac": b_temp}]}
        res = self.client.post("/api/sensors/readings", json=message)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["fault_suspects"]

    def b_turned_on(self, room):
        last = self.rows("SELECT action FROM decisions WHERE ac_id = ? AND action IN ('on', 'off') "
                         "AND would_do = 0 ORDER BY id DESC LIMIT 1", (f"{room}-B",))
        return bool(last) and last[0]["action"] == "on"

    def send_many(self, start, end, **kw):
        opened = []
        for t in times(start, end):
            opened += [(t, f["ac_id"], f["kind"]) for f in self.send(t, **kw)]
        return opened

    def rows(self, sql, params=()):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def ac_faults(self):
        return self.rows("SELECT id, ac_id, kind, source, status, description, opened_at, opened_by "
                         "FROM faults WHERE kind = 'ac' ORDER BY id")

    def alerts(self):
        # רק ההתראות של התקלות והפקודות. בלי תזכורות #42 (לפי שעון השרת, והתאריך בטסט כבר עבר),
        # ובלי "נוכחות בלי שיעור" (#43: בטסטים האלה אין שיעורים)
        return self.rows("SELECT type, ac_id, recipient_role FROM alerts "
                         "WHERE type IN ('fault_suspect', 'command_failed') ORDER BY id")

    def command(self, ac_id, action, **kw):
        with connect(self.path) as conn:
            return send_command(conn, ac_id, action, "בדיקה", "auto", **kw)

    def ac_status(self, ac_id="101-A"):
        return self.rows("SELECT status FROM acs WHERE id = ?", (ac_id,))[0]["status"]

    def set_rule(self, active=None, **params):
        with connect(self.path) as conn:
            row = conn.execute("SELECT params FROM rules WHERE code = 'BR-14'").fetchone()
            current = json.loads(row["params"])
            current.update(params)
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-14'", (json.dumps(current),))
            if active is not None:
                conn.execute("UPDATE rules SET is_active = ? WHERE code = 'BR-14'", (1 if active else 0,))

    def login(self, username):
        if username not in self.headers:
            res = self.client.post("/api/login", json={"username": username, "password": "1234"})
            self.assertEqual(res.status_code, 200, res.text)
            self.headers[username] = {"Authorization": f"Bearer {res.json()['token']}"}
        return self.headers[username]

    def action(self, fault_id, action, username="caretaker"):
        res = self.client.post(f"/api/faults/{fault_id}/actions", json={"action": action},
                               headers=self.login(username))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()


class TestCleaningHint(FaultDetectionBase):
    """חשד "לא מקרר" במזגן שקרוב לסף הניקוי (BR-15): החשד אומר שכדאי לנקות, ושייתכן שיש תקלה נוספת."""

    def set_hours_since_cleaning(self, hours, ac_id="101-A"):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET hours_since_cleaning = ? WHERE id = ?", (hours, ac_id))

    def set_cleaning_threshold(self, hours):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-15'",
                         (json.dumps({"every_work_hours": hours}),))

    def test_at_80_percent_or_more_the_suspect_recommends_cleaning(self):
        self.set_hours_since_cleaning(250)   # 83% מ-300
        self.send_many("09:00", "09:20")
        description = self.ac_faults()[0]["description"]
        self.assertIn("20 דקות בלי ירידה בטמפרטורה", description)  # החשד עצמו לא השתנה
        self.assertIn("כדאי לנקות את המזגן", description)
        self.assertIn("יכול להיות שיש גם תקלה נוספת", description)
        self.assertIn("מסף הניקוי של 300 שעות", description)
        self.assertEqual(self.ac_status(), "suspect")

    def test_past_the_threshold_also_recommends_cleaning(self):
        self.set_hours_since_cleaning(420)
        self.send_many("09:00", "09:20")
        self.assertIn("כדאי לנקות", self.ac_faults()[0]["description"])

    def test_below_80_percent_there_is_no_cleaning_note(self):
        self.set_hours_since_cleaning(200)   # 67% מ-300
        self.send_many("09:00", "09:20")
        description = self.ac_faults()[0]["description"]
        self.assertIn("20 דקות בלי ירידה בטמפרטורה", description)
        self.assertNotIn("ניקוי", description)

    def test_uses_the_threshold_from_the_rules_screen(self):
        self.set_cleaning_threshold(100)
        self.set_hours_since_cleaning(85)    # 85% מ-100
        self.send_many("09:00", "09:20")
        self.assertIn("מסף הניקוי של 100 שעות", self.ac_faults()[0]["description"])

    def test_abnormal_power_gets_no_cleaning_note(self):
        self.set_hours_since_cleaning(420)
        self.send_many("09:00", "09:15", a_amps=HIGH, a_temp=COLD_AIR)
        fault = self.ac_faults()[0]
        self.assertIn("צריכת חשמל חריגה", fault["description"])
        self.assertNotIn("ניקוי", fault["description"])


class TestNoCooling(FaultDetectionBase):
    """מזגן שפועל 20 דקות בלי ירידה בטמפרטורה (קריטריון הקבלה של FR-26)."""

    def test_opens_suspect_after_20_minutes_without_anyone_reporting(self):
        self.assertEqual(self.send_many("09:00", "09:15"), [])
        self.assertEqual(self.ac_faults(), [])
        self.assertEqual(self.send("09:20"), [{"ac_id": "101-A", "fault_id": 1, "kind": "no_cooling"}])
        fault = self.ac_faults()[0]
        self.assertEqual((fault["status"], fault["source"], fault["opened_by"]), ("suspect", "auto", None))
        self.assertEqual(fault["opened_at"], f"{DAY}T09:20:00")  # זמן הקריאה, לא שעון השרת
        self.assertIn("20 דקות בלי ירידה בטמפרטורה", fault["description"])
        self.assertIn("9.8 אמפר", fault["description"])
        self.assertEqual(self.ac_status(), "suspect")

    def test_caretaker_alert_and_read_only_update_for_the_secretary(self):
        self.send_many("09:00", "09:20")
        self.assertEqual(self.alerts(), [
            {"type": "fault_suspect", "ac_id": "101-A", "recipient_role": "caretaker"},
            {"type": "fault_suspect", "ac_id": "101-A", "recipient_role": "secretary"},
        ])

    def test_fault_appears_in_the_caretaker_list(self):
        self.send_many("09:00", "09:20")
        res = self.client.get("/api/faults", headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual([(f["ac_id"], f["status"], f["source"]) for f in res.json()],
                         [("101-A", "suspect", "auto")])

    def test_one_fault_only_while_it_continues(self):
        self.send_many("09:00", "10:30")
        self.assertEqual(len(self.ac_faults()), 1)
        self.assertEqual(len([a for a in self.alerts() if a["recipient_role"] == "caretaker"]), 1)

    def test_working_ac_is_not_suspected(self):
        self.assertEqual(self.send_many("09:00", "11:00", a_temp=COLD_AIR), [])
        self.assertEqual(self.ac_faults(), [])

    def test_compressor_resting_at_target_is_not_suspected(self):
        # הגיע לטמפרטורה: רק המאוורר עובד, והטמפרטורה לא משתנה. זה תקין.
        self.assertEqual(self.send_many("09:00", "11:00", a_amps=FAN, a_temp=ROOM - 1), [])

    def test_off_ac_is_not_suspected(self):
        self.assertEqual(self.send_many("09:00", "11:00", a_amps=OFF), [])

    def test_heating_is_not_mistaken_for_no_cooling(self):
        # מישהי העבירה לחימום בשלט: המדחס עובד והאוויר חם, לא קר. זה לא תקלה.
        self.assertEqual(self.send_many("09:00", "11:00", a_temp=HOT_AIR), [])

    def test_broken_heating_is_suspected(self):
        self.send("08:55", a_amps=OFF, room_temp=15.0, a_temp=15.0)
        self.command("101-A", "on", setpoint=22, mode="heat")
        opened = self.send_many("09:00", "09:20", room_temp=15.0, a_temp=15.4)
        self.assertEqual(opened, [("09:20", "101-A", "no_cooling")])

    def test_19_minutes_is_not_enough(self):
        self.send_many("09:00", "09:15")
        self.assertEqual(self.send("09:19"), [])
        self.assertEqual(self.ac_faults(), [])

    def test_one_cold_reading_starts_the_count_again(self):
        self.send_many("09:00", "09:15")
        self.send("09:20", a_temp=COLD_AIR)
        self.assertEqual(self.send_many("09:25", "09:40"), [])
        self.assertEqual(self.send("09:45"), [{"ac_id": "101-A", "fault_id": 1, "kind": "no_cooling"}])

    def test_remote_off_in_the_middle_is_not_a_fault(self):
        # שינוי בשלט אינו תקלה (BR-17): כיבוי בשלט עוצר את הספירה
        self.send_many("09:00", "09:15")
        self.send("09:20", a_amps=OFF)
        self.assertEqual(self.send_many("09:25", "09:40"), [])

    def test_remote_higher_setpoint_is_not_a_fault(self):
        # העלו טמפרטורה בשלט: המדחס נח, הזרם יורד
        self.send_many("09:00", "09:15")
        self.assertEqual(self.send_many("09:20", "10:30", a_amps=FAN), [])

    def test_missing_readings_start_the_count_again(self):
        self.send_many("09:00", "09:10")
        # 15 דקות בלי נתונים מהחדר
        self.assertEqual(self.send_many("09:25", "09:40"), [])
        self.assertEqual(self.send("09:45"), [{"ac_id": "101-A", "fault_id": 1, "kind": "no_cooling"}])

    def test_ac_without_current_sensor_is_never_suspected_this_way(self):
        # ל-101-B אין חיישן זרם, ולכן אין מקור שני
        # (דלוק בשלט, אז המערכת לא שלחה לו פקודה)
        self.send_many("09:00", "11:00", a_amps=OFF, b_temp=ROOM + 0.3)
        self.assertEqual([f["ac_id"] for f in self.ac_faults()], [])

    def test_other_ac_cooling_the_room_does_not_hide_the_broken_one(self):
        # 101-B מקרר את החדר, אבל מ-101-A לא יוצא אוויר קר
        temps = iter([26.0, 25.6, 25.2, 24.8, 24.4])
        opened = []
        for t in times("09:00", "09:20"):
            room = next(temps)
            opened += self.send(t, room_temp=room, a_temp=room + 0.3, b_temp=room - 8)
        self.assertEqual([f["ac_id"] for f in opened], ["101-A"])

    def test_without_sensor_near_ac_uses_room_temperature(self):
        opened = self.send_many("09:00", "09:20", a_temp=None)
        self.assertEqual(opened, [("09:20", "101-A", "no_cooling")])
        self.assertIn("החדר 26° ועכשיו 26°", self.ac_faults()[0]["description"])

    def test_without_sensor_near_ac_a_dropping_room_is_fine(self):
        temps = iter([27.0, 26.6, 26.2, 25.8, 25.4, 25.0, 24.6])
        opened = []
        for t in times("09:00", "09:30"):
            opened += self.send(t, a_temp=None, room_temp=next(temps))
        self.assertEqual(opened, [])

    def test_no_room_temperature_no_suspicion(self):
        self.assertEqual(self.send_many("09:00", "10:00", room_temp=None, b_temp=25.0), [])

    def test_computer_room_ac(self):
        with connect(self.path) as conn:
            power = conn.execute("SELECT power_kw, has_current_sensor FROM acs WHERE id = '401-B'").fetchone()
        self.assertEqual((power["power_kw"], power["has_current_sensor"]), (3.5, 1))
        message = lambda t: {"room_id": "401", "timestamp": f"{DAY}T{t}:00", "presence": True,
                             "room_temp": ROOM, "acs": [
                                 {"ac_id": "401-A", "temp_near_ac": COLD_AIR, "current_amps": 12.0},
                                 {"ac_id": "401-B", "temp_near_ac": WARM_AIR, "current_amps": 13.0}]}
        found = []
        for t in times("09:25", "09:45"):
            found += self.client.post("/api/sensors/readings", json=message(t)).json()["fault_suspects"]
        self.assertEqual([f["ac_id"] for f in found], ["401-B"])


class TestAfterCaretakerDecision(FaultDetectionBase):
    def test_false_alarm_is_not_reopened_while_the_same_situation_continues(self):
        self.send_many("09:00", "09:20")
        fault_id = self.ac_faults()[0]["id"]
        self.action(fault_id, "false_alarm")
        self.assertEqual(self.ac_status(), "ok")
        self.assertEqual(self.send_many("09:25", "12:00"), [])
        self.assertEqual(len(self.ac_faults()), 1)

    def test_not_cooling_again_after_false_alarm_opens_a_new_suspect(self):
        self.send_many("09:00", "09:20")
        self.action(self.ac_faults()[0]["id"], "false_alarm")
        self.send_many("09:25", "09:40")
        self.send("09:45", a_temp=COLD_AIR)  # קירר (המצב נקטע)
        self.assertEqual(self.send_many("09:50", "10:05"), [])
        self.assertEqual(self.send("10:10"), [{"ac_id": "101-A", "fault_id": 2, "kind": "no_cooling"}])
        self.assertEqual([f["status"] for f in self.ac_faults()], ["closed", "suspect"])

    def test_turned_off_and_on_again_after_false_alarm(self):
        self.send_many("09:00", "09:20")
        self.action(self.ac_faults()[0]["id"], "false_alarm")
        self.send("09:25", a_amps=OFF)
        self.assertEqual(len(self.send_many("09:30", "09:50")), 1)

    def test_confirmed_fault_blocks_new_suspects(self):
        self.send_many("09:00", "09:20")
        self.action(self.ac_faults()[0]["id"], "confirm")
        self.assertEqual(self.ac_status(), "faulty")
        self.send_many("09:25", "11:00")
        self.assertEqual(len(self.ac_faults()), 1)

    def test_caretaker_reported_fault_blocks_new_suspects(self):
        res = self.client.post("/api/faults", json={"ac_id": "101-A", "description": "מטפטף מים"},
                               headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 201, res.text)
        self.send_many("09:00", "10:00")
        self.assertEqual([f["source"] for f in self.ac_faults()], ["caretaker"])

    def test_sensor_fault_on_current_sensor_means_no_second_source(self):
        with connect(self.path) as conn:
            from faults import create_fault
            create_fault(conn, "sensor", "auto", "בדיקה", room_id="101", sensor="current:101-A",
                         timestamp=f"{DAY}T08:00:00")
        self.assertEqual(self.send_many("09:00", "10:00"), [])

    def test_sensor_fault_on_temperature_near_ac_falls_back_to_room(self):
        with connect(self.path) as conn:
            from faults import create_fault
            create_fault(conn, "sensor", "auto", "בדיקה", room_id="101", sensor="temp:101-A",
                         timestamp=f"{DAY}T08:00:00")
        # החיישן ליד המזגן "אומר" שיוצא אוויר קר, אבל הוא תקול. החדר לא מתקרר.
        opened = self.send_many("09:00", "09:20", a_temp=COLD_AIR)
        self.assertEqual(opened, [("09:20", "101-A", "no_cooling")])


class TestAbnormalPower(FaultDetectionBase):
    def test_high_current_for_15_minutes(self):
        opened = self.send_many("09:00", "09:15", a_amps=HIGH, a_temp=COLD_AIR)
        self.assertEqual(opened, [("09:15", "101-A", "abnormal_power")])
        description = self.ac_faults()[0]["description"]
        self.assertIn("צריכת חשמל חריגה: 17.5 אמפר במשך 15 דקות", description)
        self.assertIn("10.9 אמפר", description)

    def test_short_spike_is_fine(self):
        self.send_many("09:00", "09:05", a_amps=HIGH, a_temp=COLD_AIR)
        self.assertEqual(self.send_many("09:10", "10:00", a_temp=COLD_AIR), [])

    def test_high_current_needs_the_temperature_to_agree(self):
        # זרם גבוה בלי שום אוויר קר או חם: אולי חיישן הזרם משקר. לא "צריכה חריגה".
        # (אחרי 20 דקות זה כבר "לא מקרר")
        self.assertEqual(self.send_many("09:00", "09:15", a_amps=HIGH, a_temp=None), [])

    def test_ac_without_known_power(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET power_kw = NULL WHERE id = '101-A'")
        self.assertEqual(self.send_many("09:00", "10:00", a_amps=HIGH, a_temp=COLD_AIR), [])

    def test_threshold_from_the_rules_screen(self):
        self.set_rule(abnormal_amps_percent=200)  # 21.7 אמפר
        self.assertEqual(self.send_many("09:00", "10:00", a_amps=HIGH, a_temp=COLD_AIR), [])


class TestRuleSettings(FaultDetectionBase):
    def test_rule_turned_off(self):
        self.set_rule(active=False)
        self.assertEqual(self.send_many("09:00", "10:00"), [])

    def test_minutes_from_the_rules_screen(self):
        self.set_rule(no_temp_drop_min=30)
        self.assertEqual(self.send_many("09:00", "09:25"), [])
        self.assertEqual(self.send("09:30"), [{"ac_id": "101-A", "fault_id": 1, "kind": "no_cooling"}])

    def test_rules_screen_accepts_the_new_values(self):
        res = self.client.patch("/api/rules/BR-14",
                                json={"params": {"abnormal_amps_percent": 180, "abnormal_min": 20}},
                                headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["params"]["abnormal_amps_percent"], 180)
        res = self.client.patch("/api/rules/BR-14", json={"params": {"abnormal_min": "abc"}},
                                headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 400, res.text)

    def test_old_database_without_the_new_values(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-14'",
                         (json.dumps({"no_temp_drop_min": 20, "commands_without_response": 2,
                                      "sources_needed": 2}),))
        self.assertEqual(self.send_many("09:00", "09:15", a_amps=HIGH, a_temp=COLD_AIR),
                         [("09:15", "101-A", "abnormal_power")])

    def test_bad_values_fall_back_to_defaults(self):
        for bad in (0, -5, "abc", None, True, 1e400):
            with self.subTest(bad=bad), connect(self.path) as conn:
                conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-14'",
                             (json.dumps({"no_temp_drop_min": bad, "commands_without_response": bad}),))
                params = fault_detection.rule_params(conn)
                self.assertEqual(params["no_temp_drop_min"], 20)
                self.assertEqual(fault_detection.command_attempts(conn), 2)

    def test_broken_params_json(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET params = 'not json' WHERE code = 'BR-14'")
            self.assertEqual(fault_detection.rule_params(conn), fault_detection.DEFAULTS)
            self.assertEqual(fault_detection.command_attempts(conn), 2)

    def test_attempts_are_capped(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-14'",
                         (json.dumps({"commands_without_response": 1000}),))
            self.assertEqual(fault_detection.command_attempts(conn), fault_detection.MAX_COMMAND_ATTEMPTS)


class TestNoResponseToCommands(FaultDetectionBase):
    """מזגן שלא מגיב ל-2 פקודות."""

    def setUp(self):
        super().setUp()
        self.send("09:00", a_amps=OFF, a_temp=ROOM)  # השעה של הפקודות = הקריאה האחרונה

    def test_on_command_ignored_twice_with_both_sensors_agreeing(self):
        self.command("101-A", "on")
        self.send("09:05", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(self.ac_faults(), [])  # אחרי פעם אחת: שולחים שוב
        self.send("09:10", a_amps=OFF, a_temp=ROOM)
        fault = self.ac_faults()[0]
        self.assertEqual((fault["ac_id"], fault["status"], fault["opened_at"]), ("101-A", "suspect", f"{DAY}T09:10:00"))
        self.assertIn("2 פקודות הדלקה בלי תגובה", fault["description"])
        types = [a["type"] for a in self.alerts()]
        self.assertNotIn("command_failed", types)  # ההתראה על החשד מחליפה אותה
        self.assertEqual(types.count("fault_suspect"), 2)
        # רק הפקודות ל-101-A. ברגע החשד נשלחת גם הדלקה ל-101-B (המזגן השני, #33)
        self.assertEqual(len([p for p in self.sent if p["action"] == "on" and p["ac_id"] == "101-A"]), 2)
        self.assertEqual(len([p for p in self.sent if p["action"] == "on" and p["ac_id"] == "101-B"]), 1)

    def test_off_command_ignored_twice(self):
        self.command("101-A", "off")
        self.send("09:05", a_temp=COLD_AIR)
        self.send("09:10", a_temp=COLD_AIR)
        self.assertIn("פקודות כיבוי", self.ac_faults()[0]["description"])

    def test_sensors_disagree_is_not_an_ac_fault(self):
        # הזרם אומר כבוי, אבל יוצא אוויר קר: חיישן אחד משקר. לא מזמינים טכנאי.
        self.command("101-A", "on")
        self.send("09:05", a_amps=OFF, a_temp=COLD_AIR)
        self.send("09:10", a_amps=OFF, a_temp=COLD_AIR)
        self.assertEqual(self.ac_faults(), [])
        self.assertEqual([a["type"] for a in self.alerts()], ["command_failed"])

    def test_ac_without_current_sensor_on_a_hot_room(self):
        self.command("101-B", "on")
        self.send("09:05", a_amps=OFF, a_temp=ROOM, b_temp=ROOM + 0.2)
        self.send("09:10", a_amps=OFF, a_temp=ROOM, b_temp=ROOM + 0.2)
        self.assertEqual([f["ac_id"] for f in self.ac_faults()], ["101-B"])

    def test_ac_without_current_sensor_room_already_at_target(self):
        # החדר כבר ב-24°: מזגן דולק שהמדחס שלו נח נראה בדיוק אותו דבר. לא חושדים.
        self.command("101-B", "on", setpoint=24)
        for t in ("09:05", "09:10"):
            self.send(t, a_amps=OFF, a_temp=24.0, room_temp=24.3, b_temp=24.0)
        self.assertEqual(self.ac_faults(), [])
        # גם לא "פקודה לא בוצעה": אי אפשר לדעת, אז הפקודה נשארת "נשלחה" בלי אימות (#17, אחרי #49)
        self.assertEqual(self.alerts(), [])
        last = self.rows("SELECT status FROM commands WHERE ac_id = '101-B' ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(last["status"], "sent")

    def test_relay_command_is_not_an_ac_fault(self):
        self.command("101-A", "relay_off")
        self.send("09:05", a_temp=COLD_AIR)
        self.send("09:10", a_temp=COLD_AIR)
        self.assertEqual(self.ac_faults(), [])

    def test_rule_off_keeps_the_regular_alert(self):
        self.set_rule(active=False)
        self.command("101-A", "on")
        self.send("09:05", a_amps=OFF, a_temp=ROOM)
        self.send("09:10", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(self.ac_faults(), [])
        self.assertEqual([a["type"] for a in self.alerts()], ["command_failed"])

    def test_existing_fault_gets_the_regular_alert_not_a_second_fault(self):
        res = self.client.post("/api/faults", json={"ac_id": "101-A", "description": "רעש"},
                               headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 201, res.text)
        self.command("101-A", "on")
        self.send("09:05", a_amps=OFF, a_temp=ROOM)
        self.send("09:10", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(len(self.ac_faults()), 1)
        self.assertEqual([a["type"] for a in self.alerts()], ["command_failed"])

    def test_three_attempts_from_the_rules_screen(self):
        self.set_rule(commands_without_response=3)
        self.command("101-A", "on")
        self.send("09:05", a_amps=OFF, a_temp=ROOM)
        self.send("09:10", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(self.ac_faults(), [])
        self.send("09:15", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(len([p for p in self.sent if p["action"] == "on" and p["ac_id"] == "101-A"]), 3)
        self.assertIn("3 פקודות הדלקה", self.ac_faults()[0]["description"])

    def test_ac_that_responded_is_fine(self):
        self.command("101-A", "on")
        self.send("09:05", a_amps=WORKING, a_temp=COLD_AIR)
        self.assertEqual(self.ac_faults(), [])
        self.assertEqual(self.alerts(), [])

    def test_monitoring_only_sends_nothing_and_suspects_nothing(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE settings SET value = '1' WHERE key = 'monitoring_only'")
        self.command("101-A", "on")
        self.send("09:05", a_amps=OFF, a_temp=ROOM)
        self.send("09:10", a_amps=OFF, a_temp=ROOM)
        self.assertEqual(self.ac_faults(), [])


if __name__ == "__main__":
    unittest.main()
