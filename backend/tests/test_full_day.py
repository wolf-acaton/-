"""בדיקה כוללת: יום לימודים שלם ברצף אחד, על החדרים האמיתיים של הסמינר (אישיו #49). מתיקיית backend:
    python -m unittest tests.test_full_day -v

החדרים והמזגנים מהסקר (data/acs.csv), עם הקונטקטורים ומדידת הזרם המתוכננים (data="real_planned",
db/real_data.planned_relays): בסקר עוד אין "שיטת שליטה", והרכיבים עוד לא הותקנו.
כמו בטסטים של #32 ו-#45: הסימולטור (hardware/simulator) מריץ את כל החדרים, כל 5 דקות הקריאות
עוברות בכתובת האמיתית /api/sensors/readings, והפקודות של השרת מגיעות לסימולטור.
הסימולטור והשרת עובדים לפי אותה מערכת שעות (demo_schedule.py), ובחדרי התרחיש יש יום לימודים מלא.
אב הבית פועל דרך ה-API כמו מהממשק.

התרחיש (יום חם, 31° בתחזית), מ-07:00 עד 06:15 למחרת, בהרצה אחת (החדרים: הקבועים למטה):
  07:45  קירור מראש לפני השיעור של 08:00 בחדר 110 (BR-01, #20)
  08:30  111-A מפסיק לקרר → חשד אוטומטי (#32), 111-B נדלק (#33)
  09:00  חיישן הנוכחות בחדר 116 מפסיק לשלוח (#30)
  09:30  אב הבית מאשר את התקלה ב-111-A מהמסך (#19, #27, #33)
  10:00  תלמידה בחדר 109 מכבה את המזגנים בשלט (#17, #28)
  10:45  כל הבנות יוצאות מחדר 114 באמצע שיעור, וחוזרות ב-11:20 (#21)
  11:30  אב הבית רושם תיקון ל-111-A, והטכנאי באמת תיקן (#45)
  21:00  מצב "מעקב בלבד" (#23). 21:15 מישהי מדליקה בשלט את 117-A בחדר ריק
  22:00  כיבוי לילה (#22), גם במצב "מעקב בלבד"
  06:00  החשמל חוזר, ו-110-A נדלק מעצמו (Auto Restart) → מכובה (#22)
בסוף בודקים גם הרשאות (#6, #26) ויומן החלטות (#7).

ההרצה לוקחת בערך דקה, ורצה פעם אחת לכל הטסטים בקובץ (setUpClass).
"""

import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
import weather
from db.database import connect
from db.seed import seed
from demo_schedule import ensure_full_day, export_schedule
from tests.clock import use_system_clock

SIMULATOR = Path(__file__).resolve().parents[2] / "hardware" / "simulator"
sys.path.insert(0, str(SIMULATOR))
from model import READING_EVERY_MIN, Simulation  # noqa: E402
from rooms import build_rooms, hhmm_to_min  # noqa: E402

DATA = "real_planned"
# חדרי התרחיש בבניין האמיתי (קומה 1, שני מזגנים בכל חדר; A מקבל קונטקטור ומדידת זרם)
PRECOOL = "110"       # קירור מראש, ובבוקר שאחרי: Auto Restart של 110-A
FAULT = "111"         # 111-A מתקלקל, 111-B הוא המזגן השני
SILENT = "116"        # חיישן הנוכחות מפסיק לשלוח
REMOTE = "109"        # כיבוי בשלט
EMPTY = "114"         # הבנות יוצאות וחוזרות
EVENING = "117"       # הדלקה בשלט בערב, במצב "מעקב בלבד"
OTHER_FLOOR = "208"   # קומה 2: של מזכירת שנתון ה׳
FULL_DAY = (PRECOOL, FAULT, SILENT, REMOTE, EMPTY)

DAY = datetime(2026, 7, 15)
NEXT = DAY + timedelta(days=1)
FORECAST = 31


def at(hhmm, day=DAY):
    return f"{day.date().isoformat()}T{hhmm}:00"


class FullDay(unittest.TestCase):
    # ---------- ההרצה (פעם אחת) ----------

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.path, _ = seed(Path(cls.tmp) / "test.db", data=DATA, lessons_date=DAY.date().isoformat())
        cls.old_env = {k: os.environ.get(k) for k in ("AKLIMA_DB", "AKLIMA_WEATHER_FETCH")}
        os.environ["AKLIMA_DB"] = str(cls.path)
        os.environ["AKLIMA_WEATHER_FETCH"] = "off"
        with connect(cls.path) as conn:
            for day in (DAY, NEXT):
                weather.set_manual(conn, day.date(), FORECAST)
            ensure_full_day(conn, DAY.date().isoformat(), FULL_DAY)
            schedule = export_schedule(conn, DAY.date().isoformat())
        # התראות ותזכורות לפי שעון הסימולציה ולא לפי השעון במחשב (tests/clock.py)
        cls.restore_clock = use_system_clock(cls.path, default=at("07:00"))
        cls.old_transmit = commands.transmit
        commands.transmit = cls.transmit
        from main import app
        cls.client = TestClient(app)
        cls.headers = {}
        cls.notes = {}  # מה קרה באמצע (מזהה תקלה, תשובות של ה-API)
        sim_schedule = {r["id"]: [(hhmm_to_min(s), hhmm_to_min(e), "lesson") for s, e in schedule.get(r["id"], [])]
                        for r in build_rooms(DATA)}
        cls.sim = Simulation(DAY.replace(hour=7), data=DATA, seed=1, outside_min=26, outside_max=34, schedule=sim_schedule)
        try:
            cls.run_scenario()
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.restore_clock()
        commands.transmit = cls.old_transmit
        for key, value in cls.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def transmit(cls, payload, url):
        cls.sim.command(payload["ac_id"], payload["action"], payload.get("setpoint"), payload.get("mode"),
                        payload.get("channel", "ir"))
        return True

    @classmethod
    def login(cls, username):
        if username not in cls.headers:
            res = cls.client.post("/api/login", json={"username": username, "password": "1234"})
            assert res.status_code == 200, res.text
            cls.headers[username] = {"Authorization": f"Bearer {res.json()['token']}"}
        return cls.headers[username]

    @classmethod
    def fault_id(cls, ac_id):
        with connect(cls.path) as conn:
            row = conn.execute("SELECT id FROM faults WHERE kind = 'ac' AND ac_id = ? ORDER BY id DESC LIMIT 1",
                               (ac_id,)).fetchone()
        return row["id"] if row else None

    # ---------- מה קורה במהלך היום ----------

    @classmethod
    def confirm_105(cls, sim):
        fault_id = cls.fault_id(f"{FAULT}-A")
        cls.notes["fault_105"] = fault_id
        res = cls.client.post(f"/api/faults/{fault_id}/actions", json={"action": "confirm"},
                              headers=cls.login("caretaker"))
        cls.notes["confirm_status"] = res.status_code

    @classmethod
    def repair_105(cls, sim):
        res = cls.client.post(f"/api/faults/{cls.notes['fault_105']}/repairs",
                              json={"work_done": "הוחלף קבל", "cost": 450, "technician": "יוסי"},
                              headers=cls.login("caretaker"))
        cls.notes["repair_status"] = res.status_code
        sim.clear_faults(f"{FAULT}-A")

    @classmethod
    def monitoring(cls, value):
        def run(sim):
            res = cls.client.put("/api/settings/monitoring_only", json={"value": value == "1"},
                                 headers=cls.login("caretaker"))
            cls.notes[f"monitoring_{value}"] = res.status_code
        return run

    @staticmethod
    def auto_restart(ac_id):
        def run(sim):
            ac = sim.get_ac(ac_id)
            if ac.relay_closed:
                ac.on = True
                sim.log(f"{ac_id} turned itself on when the power came back")
        return run

    @classmethod
    def run_scenario(cls):
        sim = cls.sim
        events = [
            (at("08:30"), lambda s: s.set_fault("not_cooling", f"{FAULT}-A")),
            (at("09:00"), lambda s: s.set_fault("sensor", SILENT, "presence")),
            (at("09:30"), cls.confirm_105),
            (at("10:00"), lambda s: [s.remote(a, "off") for a in (f"{REMOTE}-A", f"{REMOTE}-B") if s.get_ac(a).running]),
            (at("10:45"), lambda s: s.leave(EMPTY)),
            (at("11:20"), lambda s: s.back(EMPTY)),
            (at("11:30"), cls.repair_105),
            (at("21:00"), cls.monitoring("1")),
            (at("21:15"), lambda s: s.remote(f"{EVENING}-A", "on", 22)),
            (at("06:02", NEXT), cls.auto_restart(f"{PRECOOL}-A")),
        ]
        events = sorted(((datetime.fromisoformat(t), fn) for t, fn in events), key=lambda e: e[0])
        end = NEXT.replace(hour=6, minute=15)
        cls.snapshots = {}
        while sim.clock < end:
            sim.step()
            while events and events[0][0] <= sim.clock:
                events.pop(0)[1](sim)
            if sim.now_min() % READING_EVERY_MIN:
                continue
            for message in sim.readings():
                res = cls.client.post("/api/sensors/readings", json=message)
                assert res.status_code == 200, res.text
            stamp = sim.clock.isoformat(timespec="minutes")
            if stamp in (at("22:10")[:16], at("21:40")[:16], at("06:10", NEXT)[:16]):
                cls.snapshots[stamp] = {a.id: a.running for a in sim.acs.values()}

    # ---------- עזרים לבדיקות ----------

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def decisions(self, ac_id, start, end, action=None):
        sql = "SELECT * FROM decisions WHERE ac_id = ? AND timestamp >= ? AND timestamp < ?"
        params = [ac_id, start, end]
        if action:
            sql += " AND action = ?"
            params.append(action)
        return self.rows(sql + " ORDER BY id", *params)

    def commands_between(self, ac_id, start, end, action=None):
        sql = "SELECT * FROM commands WHERE ac_id = ? AND sent_at >= ? AND sent_at < ?"
        params = [ac_id, start, end]
        if action:
            sql += " AND action = ?"
            params.append(action)
        return self.rows(sql, *params)

    def faults_of(self, ac_id):
        return self.rows("SELECT * FROM faults WHERE kind = 'ac' AND ac_id = ? ORDER BY id", ac_id)

    # ---------- #20 קירור מראש ----------

    def test_20_precooling_two_acs_before_first_lesson(self):
        """ב-31° בתחזית: שני מזגנים 15 דקות לפני השיעור של 08:00."""
        for ac in (f"{PRECOOL}-A", f"{PRECOOL}-B"):
            on = self.decisions(ac, at("07:40"), at("08:00"), "on")
            self.assertTrue(on, f"{ac} לא הודלק בקירור מראש")
            self.assertEqual(on[0]["rule_code"], "BR-01")
            self.assertEqual(on[0]["timestamp"], at("07:45"))

    # ---------- #32 + #33 חשד לתקלה והמזגן השני ----------

    def test_32_suspect_opens_by_itself(self):
        fault = self.faults_of(f"{FAULT}-A")[0]
        self.assertEqual((fault["source"], fault["opened_by"]), ("auto", None))
        self.assertGreaterEqual(fault["opened_at"], at("08:50"))
        self.assertLess(fault["opened_at"], at("09:30"))

    def test_33_second_ac_on_at_suspect(self):
        opened = self.faults_of(f"{FAULT}-A")[0]["opened_at"]
        on = [d for d in self.decisions(f"{FAULT}-B", opened, at("09:30"), "on") if d["rule_code"] == "BR-14"]
        self.assertTrue(on, f"{FAULT}-B לא הודלק ברגע החשד")
        alert = self.rows(f"SELECT message FROM alerts WHERE type = 'fault_suspect' AND ac_id = '{FAULT}-A' "
                          "AND recipient_role = 'caretaker'")[0]
        self.assertIn("המזגן השני בחדר", alert["message"])

    def test_33_faulty_ac_not_operated_after_confirm(self):
        """אחרי "מאשר תקלה" המזגן התקול לא מקבל הדלקה, גם לא בקירור מראש של 09:50, עד שנרשם תיקון."""
        self.assertEqual(self.notes["confirm_status"], 200)
        self.assertEqual(self.commands_between(f"{FAULT}-A", at("09:30"), at("11:30"), "on"), [])
        # המזגן השני נשאר דולק כל הזמן הזה
        self.assertEqual(self.commands_between(f"{FAULT}-B", at("09:30"), at("11:30"), "off"), [])

    # ---------- #19 #27 #45 סטטוסים ובדיקה אחרי תיקון ----------

    def test_45_repair_check_closes_the_fault(self):
        self.assertEqual(self.notes["repair_status"], 200)
        fault = self.faults_of(f"{FAULT}-A")[0]
        self.assertEqual((fault["status"], fault["close_reason"]), ("closed", "fixed"))
        history = [h["to_status"] for h in self.rows(
            "SELECT to_status FROM fault_status_history WHERE fault_id = ? ORDER BY id", fault["id"])]
        self.assertEqual(history, ["suspect", "open", "fixed_testing", "closed"])
        self.assertEqual(self.rows(f"SELECT status FROM acs WHERE id = '{FAULT}-A'")[0]["status"], "ok")

    # ---------- #30 חיישן נוכחות לא שולח ----------

    def test_30_silent_presence_sensor(self):
        faults = self.rows(f"SELECT * FROM faults WHERE kind = 'sensor' AND room_id = '{SILENT}'")
        self.assertTrue(faults, "לא נפתחה תקלת חיישן בחדר 106")
        self.assertIn("BR-18a", faults[0]["description"])
        offs = [d for d in self.decisions(f"{SILENT}-A", at("09:00"), at("22:00"), "off") +
                self.decisions(f"{SILENT}-B", at("09:00"), at("22:00"), "off") if d["rule_code"] == "BR-06"]
        self.assertEqual(offs, [], "המערכת כיבתה בגלל חדר ריק כשחיישן הנוכחות לא עובד")

    # ---------- #17 #28 השלט גובר ----------

    def test_28_remote_off_stays_off_until_lesson_end(self):
        for ac in (f"{REMOTE}-A", f"{REMOTE}-B"):
            self.assertEqual(self.commands_between(ac, at("10:00"), at("10:35"), "on"), [], ac)
            self.assertEqual(self.faults_of(ac), [], f"נפתח חשד על {ac} אחרי כיבוי בשלט")

    def test_17_remote_change_logged_as_remote(self):
        remote = self.rows(f"SELECT * FROM decisions WHERE ac_id LIKE '{REMOTE}-%' AND source = 'remote' "
                           "AND action = 'off' AND timestamp >= ? AND timestamp < ?", at("10:00"), at("10:20"))
        self.assertTrue(remote, "הכיבוי בשלט לא נרשם ביומן עם המקור 'שלט'")
        # שינוי בשלט לא שולח התראה לאב הבית
        alerts = self.rows(f"SELECT * FROM alerts WHERE room_id = '{REMOTE}' AND timestamp >= ? AND timestamp < ?",
                           at("10:00"), at("10:35"))
        self.assertEqual(alerts, [])

    # ---------- #21 חדר ריק וחזרה לחדר ----------

    def test_21_empty_room_alert_off_and_back_on(self):
        alert = self.rows(f"SELECT timestamp FROM alerts WHERE room_id = '{EMPTY}' AND type LIKE 'empty_room%' "
                          "AND timestamp >= ? ORDER BY id LIMIT 1", at("10:45"))
        self.assertTrue(alert, "אין התראת חדר ריק בחדר 102")
        self.assertLessEqual(alert[0]["timestamp"], at("11:00"))  # 15 הדקות הראשונות של השיעור לא נספרות
        offs = [d for a in (f"{EMPTY}-A", f"{EMPTY}-B") for d in self.decisions(a, at("10:45"), at("11:20"), "off")
                if d["rule_code"] == "BR-06"]
        self.assertTrue(offs, "המזגנים בחדר 102 לא כובו")
        self.assertLessEqual(offs[0]["timestamp"], at("11:10"))  # 10 דקות אחרי ההתראה
        ons = [d for a in (f"{EMPTY}-A", f"{EMPTY}-B") for d in self.decisions(a, at("11:20"), at("11:25"), "on")
               if d["rule_code"] == "BR-07"]
        self.assertTrue(ons, "המזגן בחדר 102 לא נדלק כשהבנות חזרו")
        self.assertEqual(ons[0]["timestamp"], at("11:20"))

    # ---------- #23 מעקב בלבד ----------

    def test_23_monitoring_only_logs_without_commands(self):
        self.assertEqual(self.notes["monitoring_1"], 200)
        sent = self.rows("SELECT * FROM commands WHERE sent_at >= ? AND sent_at < ?", at("21:00"), at("22:00"))
        self.assertEqual(sent, [], "במצב מעקב נשלחה פקודה לפני כיבוי הלילה")
        would = self.rows("SELECT * FROM decisions WHERE would_do = 1 AND timestamp >= ? AND timestamp < ?",
                          at("21:00"), at("22:00"))
        self.assertTrue(would, "אין ביומן 'הייתי עושה...' במצב מעקב")
        self.assertTrue(self.snapshots[at("21:40")[:16]][f"{EVENING}-A"], f"{EVENING}-A כובה במצב מעקב")

    # ---------- #22 כיבוי לילה ----------

    def test_22_night_everything_off_except_computer_protection(self):
        running = [ac for ac, on in self.snapshots[at("22:10")[:16]].items() if on]
        kept = {d["ac_id"] for d in self.rows(
            "SELECT ac_id FROM decisions WHERE rule_code = 'BR-10' AND action = 'on'")}
        self.assertEqual([ac for ac in running if ac not in kept], [],
                         "מזגנים שנשארו דולקים אחרי 22:00")
        self.assertTrue(self.commands_between(f"{EVENING}-A", at("22:00"), at("22:10"), "off"),
                        "כיבוי הלילה לא פעל במצב מעקב")

    def test_22_auto_restart_at_six_turned_off(self):
        self.assertFalse(self.snapshots[at("06:10", NEXT)[:16]][f"{PRECOOL}-A"], f"{PRECOOL}-A נשאר דולק אחרי 06:00")
        self.assertTrue(self.commands_between(f"{PRECOOL}-A", at("06:00", NEXT), at("06:15", NEXT), "off"))

    # ---------- #7 יומן החלטות ----------

    def test_07_every_off_has_reason_and_source(self):
        offs = self.rows("SELECT * FROM decisions WHERE action = 'off'")
        self.assertGreater(len(offs), 20)
        for d in offs:
            self.assertTrue(d["reason"], d)
            self.assertIn(d["source"], ("auto", "remote", "dashboard", "system"), d)

    def test_07_work_hours_updated(self):
        res = self.client.get(f"/api/acs/{PRECOOL}-A/work-hours", headers=self.login("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)

    # ---------- #116 כמה נחסך ----------

    def test_116_saved_today_goes_up(self):
        from saved_today import saved_hours_today
        with connect(self.path) as conn:
            noon = saved_hours_today(conn, now=datetime.fromisoformat(at("12:00")))
            night = saved_hours_today(conn, now=datetime.fromisoformat(at("23:00")))
        self.assertTrue(any(ac.startswith(f"{EMPTY}-") for ac in noon), "החדר שהתרוקן לא נספר בחיסכון")
        self.assertGreater(sum(night.values()), sum(noon.values()))  # כיבוי הלילה מוסיף
        floors = self.client.get("/api/floors", headers=self.login("caretaker")).json()
        saved = [f["saved_today"] for f in floors]
        self.assertGreater(sum(f["ils"] for f in saved), 0)           # שקלים, גם בלי הספק בסקר
        self.assertGreater(sum(f["acs_estimated"] for f in saved), 0)

    # ---------- #6 #26 הרשאות ----------

    def test_06_secretary_sees_only_her_floor(self):
        res = self.client.get(f"/api/rooms/{PRECOOL}", headers=self.login("secretary_h"))
        self.assertIn(res.status_code, (403, 404), res.text)
        res = self.client.get(f"/api/rooms/{OTHER_FLOOR}", headers=self.login("secretary_h"))
        self.assertEqual(res.status_code, 200, res.text)

    def test_06_management_cannot_send_commands(self):
        res = self.client.post(f"/api/acs/{OTHER_FLOOR}-A/command", json={"action": "on"}, headers=self.login("management"))
        self.assertEqual(res.status_code, 403, res.text)

    def test_26_secretary_cannot_add_a_fault(self):
        res = self.client.post("/api/faults", json={"ac_id": f"{OTHER_FLOOR}-A", "description": "לא מקרר"},
                               headers=self.login("secretary_h"))
        self.assertEqual(res.status_code, 403, res.text)

    def test_26_caretaker_adds_a_fault(self):
        res = self.client.post("/api/faults", json={"ac_id": f"{OTHER_FLOOR}-B", "description": "מטפטף"},
                               headers=self.login("caretaker"))
        self.assertIn(res.status_code, (200, 201), res.text)
        self.assertTrue(self.faults_of(f"{OTHER_FLOOR}-B"))

    def test_31_savings_report_for_management_only(self):
        self.assertEqual(self.client.get("/api/savings", headers=self.login("management")).status_code, 200)
        self.assertEqual(self.client.get("/api/savings", headers=self.login("secretary_h")).status_code, 403)

    # ---------- יום בלי חשדות שווא ----------

    def test_no_false_suspects(self):
        """ביום שלם עם שלט, הפסקות ובנות שיוצאות, החשד היחיד הוא על המזגן שבאמת התקלקל."""
        suspects = self.rows("SELECT ac_id FROM faults WHERE kind = 'ac' AND source = 'auto'")
        self.assertEqual([f["ac_id"] for f in suspects], [f"{FAULT}-A"])


if __name__ == "__main__":
    unittest.main()
