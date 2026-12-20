"""Tests for the fault list and statuses (issue #19) and caretaker-added faults (issue #26). From the backend folder:
    python -m unittest tests.test_faults -v
"""

import json
import os
import shutil
import sqlite3
import tempfile
import typing
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

from api.faults import ActionName
from db.database import connect
from db.seed import seed
from faults import (
    TRANSITIONS,
    USER_ACTIONS,
    FaultError,
    FaultPermissionError,
    FaultTransitionError,
    apply_action,
    create_fault,
    get_history,
    send_overdue_reminders,
)


class FaultsTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        from main import app
        self.client = TestClient(app)

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def user(self, username):
        with connect(self.path) as conn:
            return dict(conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone())

    def suspect(self, ac_id="205-A", **kwargs):
        with connect(self.path) as conn:
            return create_fault(conn, kind="ac", source="auto", ac_id=ac_id,
                                description="פועל 20 דקות בלי ירידה בטמפרטורה", **kwargs)["id"]

    def act(self, fault_id, action, user=None, note=None):
        with connect(self.path) as conn:
            return apply_action(conn, fault_id, action, user=user, note=note)

    def ac_status(self, ac_id):
        with connect(self.path) as conn:
            return conn.execute("SELECT status FROM acs WHERE id = ?", (ac_id,)).fetchone()["status"]

    def fault_row(self, fault_id):
        with connect(self.path) as conn:
            return dict(conn.execute("SELECT * FROM faults WHERE id = ?", (fault_id,)).fetchone())

    def history(self, fault_id):
        with connect(self.path) as conn:
            return get_history(conn, fault_id)

    def login(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}


class TestCreateFault(FaultsTestBase):
    def test_auto_fault_opens_as_suspect_and_marks_ac_suspect(self):
        fid = self.suspect("205-A")
        row = self.fault_row(fid)
        self.assertEqual((row["status"], row["source"], row["room_id"]), ("suspect", "auto", "205"))
        self.assertEqual(self.ac_status("205-A"), "suspect")
        self.assertEqual(self.ac_status("205-B"), "ok")
        h = self.history(fid)
        self.assertEqual(len(h), 1)
        self.assertEqual((h[0]["from_status"], h[0]["to_status"], h[0]["action"]), (None, "suspect", "create"))

    def test_auto_detection_does_not_duplicate_an_active_fault(self):
        with connect(self.path) as conn:
            first = create_fault(conn, kind="ac", source="auto", ac_id="205-A", description="א")
            second = create_fault(conn, kind="ac", source="auto", ac_id="205-A", description="ב")
            n = conn.execute("SELECT COUNT(*) n FROM faults").fetchone()["n"]
        self.assertTrue(first["created"])
        self.assertEqual(second, {"id": first["id"], "created": False})
        self.assertEqual(n, 1)

    def test_suspect_alerts_caretaker_and_grade_secretary_only(self):
        self.suspect("205-A")
        with connect(self.path) as conn:
            rows = conn.execute(
                "SELECT u.username FROM alerts a JOIN users u ON u.id = a.recipient_user_id "
                "WHERE a.type = 'fault_suspect'").fetchall()
        self.assertEqual({r["username"] for r in rows}, {"caretaker", "secretary_h"})

    def test_sensor_fault_does_not_touch_ac_status(self):
        with connect(self.path) as conn:
            fid = create_fault(conn, kind="sensor", source="auto", room_id="101", sensor="presence",
                               description="לא הגיע נתון 15 דקות")["id"]
        self.assertEqual(self.fault_row(fid)["kind"], "sensor")
        self.assertEqual((self.ac_status("101-A"), self.ac_status("101-B")), ("ok", "ok"))

    def test_caretaker_fault_opens_as_open_and_marks_ac_faulty(self):
        with connect(self.path) as conn:
            fid = create_fault(conn, kind="ac", source="caretaker", ac_id="101-B",
                               description="מטפטף מים", user=self.user("caretaker"))["id"]
        row = self.fault_row(fid)
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["opened_by"], self.user("caretaker")["id"])
        self.assertEqual(self.ac_status("101-B"), "faulty")

    def test_only_caretaker_can_add_a_fault(self):
        for username in ("secretary_d", "management"):
            with connect(self.path) as conn, self.assertRaises(FaultPermissionError):
                create_fault(conn, kind="ac", source="caretaker", ac_id="101-A",
                             description="רעש", user=self.user(username))

    def test_invalid_input_is_rejected(self):
        bad = [
            dict(kind="ac", source="auto", ac_id="999-Z", description="x"),
            dict(kind="ac", source="auto", ac_id="101-A", description="   "),
            dict(kind="ac", source="auto", ac_id="101-A", description="x" * 1001),
            dict(kind="ac", source="auto", ac_id="101-A", room_id="205", description="x"),
            dict(kind="ac", source="auto", description="x"),
            dict(kind="sensor", source="auto", room_id="101", description="x"),
            dict(kind="sensor", source="auto", room_id="999", sensor="presence", description="x"),
            dict(kind="other", source="auto", ac_id="101-A", description="x"),
            dict(kind="ac", source="teacher", ac_id="101-A", description="x"),
            dict(kind="ac", source="auto", ac_id="101-A", description="x", status="closed"),
        ]
        for kwargs in bad:
            with self.subTest(kwargs=kwargs), connect(self.path) as conn, self.assertRaises(FaultError):
                create_fault(conn, **kwargs)
        with connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) n FROM faults").fetchone()["n"], 0)

    def test_database_rejects_an_unknown_status(self):
        fid = self.suspect()
        with self.assertRaises(sqlite3.IntegrityError), connect(self.path) as conn:
            conn.execute("UPDATE faults SET status = 'whatever' WHERE id = ?", (fid,))


class TestTransitions(FaultsTestBase):
    def setUp(self):
        super().setUp()
        self.caretaker = self.user("caretaker")

    def test_confirm_moves_to_open_and_marks_ac_faulty(self):
        fid = self.suspect("205-A")
        fault = self.act(fid, "confirm", self.caretaker)
        self.assertEqual(fault["status"], "open")
        self.assertEqual(self.ac_status("205-A"), "faulty")
        self.assertEqual(self.ac_status("205-B"), "ok")

    def test_false_alarm_closes_and_restores_ac_to_ok(self):
        fid = self.suspect("205-A")
        fault = self.act(fid, "false_alarm", self.caretaker)
        self.assertEqual((fault["status"], fault["close_reason"]), ("closed", "false_alarm"))
        self.assertIsNotNone(fault["closed_at"])
        self.assertEqual(self.ac_status("205-A"), "ok")

    def test_closing_tells_the_grade_secretary(self):
        fid = self.suspect("205-A")
        self.act(fid, "false_alarm", self.caretaker)
        with connect(self.path) as conn:
            rows = conn.execute(
                "SELECT u.username FROM alerts a JOIN users u ON u.id = a.recipient_user_id "
                "WHERE a.type = 'fault_closed'").fetchall()
        self.assertEqual([r["username"] for r in rows], ["secretary_h"])

    def test_full_lifecycle_saves_every_transition_with_date_and_user(self):
        fid = self.suspect("205-A")
        self.act(fid, "confirm", self.caretaker)
        self.act(fid, "start_work", self.caretaker)
        self.act(fid, "mark_fixed", self.caretaker, note="הוחלף קבל")
        self.assertEqual(self.ac_status("205-A"), "suspect")  # מחכה לבדיקה בהפעלה הבאה
        fault = self.act(fid, "fix_verified")  # המערכת
        self.assertEqual((fault["status"], fault["close_reason"]), ("closed", "fixed"))
        self.assertEqual(self.ac_status("205-A"), "ok")

        h = self.history(fid)
        self.assertEqual([x["to_status"] for x in h],
                         ["suspect", "open", "in_progress", "fixed_testing", "closed"])
        self.assertTrue(all(x["timestamp"] for x in h))
        self.assertEqual(h[1]["user_id"], self.caretaker["id"])
        self.assertEqual(h[3]["note"], "הוחלף קבל")
        self.assertIsNone(h[4]["user_id"])

    def test_failed_fix_reopens_with_flag_and_note(self):
        fid = self.suspect("205-A")
        self.act(fid, "confirm", self.caretaker)
        self.act(fid, "mark_fixed", self.caretaker)
        fault = self.act(fid, "fix_failed")
        self.assertEqual(fault["status"], "open")
        self.assertTrue(fault["reopened"])
        self.assertEqual(self.ac_status("205-A"), "faulty")
        self.assertEqual(self.history(fid)[-1]["note"], "התיקון לא הצליח")

    def test_every_illegal_transition_is_rejected(self):
        """לכל סטטוס, כל פעולה שלא מותרת ממנו נדחית, והתקלה לא משתנה."""
        paths = {
            "suspect": [],
            "open": ["confirm"],
            "in_progress": ["confirm", "start_work"],
            "fixed_testing": ["confirm", "mark_fixed"],
            "closed": ["false_alarm"],
        }
        for status, steps in paths.items():
            for action, rule in TRANSITIONS.items():
                if status in rule["from"]:
                    continue
                with self.subTest(status=status, action=action):
                    fid = self.suspect("205-A")
                    for step in steps:
                        self.act(fid, step, self.caretaker)
                    self.assertEqual(self.fault_row(fid)["status"], status)
                    before = len(self.history(fid))
                    with self.assertRaises(FaultTransitionError):
                        self.act(fid, action, self.caretaker)
                    self.assertEqual(self.fault_row(fid)["status"], status)
                    self.assertEqual(len(self.history(fid)), before)
                    with connect(self.path) as conn:  # מנקים לבדיקה הבאה
                        conn.execute("DELETE FROM fault_status_history")
                        conn.execute("DELETE FROM faults")
                        conn.execute("UPDATE acs SET status = 'ok'")

    def test_secretary_and_management_cannot_change_status(self):
        fid = self.suspect("205-A")
        for username in ("secretary_h", "management"):
            with self.assertRaises(FaultPermissionError):
                self.act(fid, "confirm", self.user(username))
        self.assertEqual(self.fault_row(fid)["status"], "suspect")

    def test_system_cannot_confirm_or_dismiss(self):
        fid = self.suspect("205-A")
        for action in ("confirm", "false_alarm", "start_work"):
            with self.assertRaises(FaultPermissionError):
                self.act(fid, action)

    def test_ac_stays_faulty_while_another_fault_is_open(self):
        fid = self.suspect("205-A")
        with connect(self.path) as conn:
            create_fault(conn, kind="ac", source="caretaker", ac_id="205-A", description="רעש",
                         user=self.caretaker)
        self.act(fid, "false_alarm", self.caretaker)
        self.assertEqual(self.ac_status("205-A"), "faulty")

    def test_note_is_validated(self):
        fid = self.suspect("205-A")
        with self.assertRaises(FaultError):
            self.act(fid, "confirm", self.caretaker, note="x" * 501)
        self.assertEqual(self.fault_row(fid)["status"], "suspect")


class TestFaultsApi(FaultsTestBase):
    def setUp(self):
        super().setUp()
        self.f205 = self.suspect("205-A")   # שנתון ה׳ (קומה 2)
        self.f101 = self.suspect("101-A")   # שנתון ד׳ (קומה 1)
        self.f401 = self.suspect("401-A")   # חדר מחשבים

    def ids(self, username, query=""):
        res = self.client.get(f"/api/faults{query}", headers=self.login(username))
        self.assertEqual(res.status_code, 200)
        return {f["id"] for f in res.json()}, res.json()

    def test_login_required(self):
        self.assertEqual(self.client.get("/api/faults").status_code, 401)
        self.assertEqual(self.client.get(f"/api/faults/{self.f205}").status_code, 401)
        res = self.client.post(f"/api/faults/{self.f205}/actions", json={"action": "confirm"})
        self.assertEqual(res.status_code, 401)

    def test_caretaker_and_management_see_all(self):
        for username in ("caretaker", "management"):
            self.assertEqual(self.ids(username)[0], {self.f205, self.f101, self.f401})

    def test_secretary_sees_only_her_grade(self):
        ids, faults = self.ids("secretary_h")
        self.assertEqual(ids, {self.f205})
        self.assertEqual(faults[0]["actions"], [])
        self.assertFalse(faults[0]["can_edit"])
        self.assertEqual(self.ids("secretary_d")[0], {self.f101})
        self.assertEqual(self.ids("secretary_v")[0], set())

    def test_secretary_cannot_open_a_fault_of_another_grade(self):
        res = self.client.get(f"/api/faults/{self.f101}", headers=self.login("secretary_h"))
        self.assertEqual(res.status_code, 404)
        res = self.client.get(f"/api/faults/{self.f401}", headers=self.login("secretary_h"))
        self.assertEqual(res.status_code, 404)
        res = self.client.get(f"/api/faults/{self.f205}", headers=self.login("secretary_h"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["history"][0]["to_status"], "suspect")

    def test_only_caretaker_can_change_status(self):
        for username in ("secretary_h", "management"):
            res = self.client.post(f"/api/faults/{self.f205}/actions", json={"action": "confirm"},
                                   headers=self.login(username))
            self.assertEqual(res.status_code, 403, username)
        self.assertEqual(self.fault_row(self.f205)["status"], "suspect")

    def test_caretaker_confirms_and_room_shows_ac_faulty(self):
        headers = self.login("caretaker")
        res = self.client.post(f"/api/faults/{self.f205}/actions", json={"action": "confirm"},
                               headers=headers)
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "open")
        self.assertEqual(body["status_label"], "פתוחה")
        self.assertEqual(body["actions"], ["start_work"])
        self.assertEqual([h["action"] for h in body["history"]], ["create", "confirm"])
        room = self.client.get("/api/rooms/205", headers=headers).json()
        self.assertEqual({a["id"]: a["status"] for a in room["acs"]}["205-A"], "faulty")

    def test_illegal_transition_returns_409(self):
        headers = self.login("caretaker")
        res = self.client.post(f"/api/faults/{self.f205}/actions", json={"action": "start_work"},
                               headers=headers)
        self.assertEqual(res.status_code, 409)

    def test_system_actions_are_not_available_from_the_api(self):
        headers = self.login("caretaker")
        for action in ("mark_fixed", "fix_verified", "fix_failed", "close", "'; DROP TABLE faults; --"):
            res = self.client.post(f"/api/faults/{self.f205}/actions", json={"action": action},
                                   headers=headers)
            self.assertEqual(res.status_code, 422, action)
        self.assertEqual(self.fault_row(self.f205)["status"], "suspect")

    def test_bad_requests_are_rejected(self):
        headers = self.login("caretaker")
        cases = [
            {"action": "confirm", "note": "x" * 501},
            {"action": "confirm", "extra": 1},
            {},
        ]
        for body in cases:
            res = self.client.post(f"/api/faults/{self.f205}/actions", json=body, headers=headers)
            self.assertEqual(res.status_code, 422, body)
        res = self.client.post("/api/faults/999999/actions", json={"action": "confirm"}, headers=headers)
        self.assertEqual(res.status_code, 404)
        self.assertEqual(self.client.get("/api/faults?status=nope", headers=headers).status_code, 422)

    def test_filters_do_not_allow_sql_injection(self):
        headers = self.login("secretary_h")
        res = self.client.get("/api/faults", params={"room_id": "101' OR '1'='1"}, headers=headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), [])
        with connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) n FROM faults").fetchone()["n"], 3)

    def test_closed_faults_hidden_by_default(self):
        self.act(self.f205, "false_alarm", self.user("caretaker"))
        self.assertNotIn(self.f205, self.ids("caretaker")[0])
        self.assertIn(self.f205, self.ids("caretaker", "?include_closed=true")[0])
        self.assertEqual(self.ids("caretaker", "?status=closed")[0], {self.f205})

    def test_api_actions_match_the_module(self):
        self.assertEqual(typing.get_args(ActionName), USER_ACTIONS)


class TestSecretaryView(FaultsTestBase):
    """מה רואה מזכירת השנתון (אישיו #44, FR-23)."""

    def test_secretary_of_floor_2_sees_only_her_faults_and_cannot_edit(self):
        self.suspect("101-A")
        hers = self.suspect("205-A")
        confirmed = self.suspect("206-A")
        self.act(confirmed, "confirm", self.user("caretaker"))
        headers = self.login("secretary_h")
        faults = self.client.get("/api/faults", headers=headers).json()
        self.assertEqual({f["id"] for f in faults}, {hers, confirmed})
        for f in faults:
            self.assertEqual((f["floor"], f["actions"], f["can_edit"], f["can_repair"]), (2, [], False, False))
        self.assertEqual([f["floor"] for f in self.client.get("/api/floors", headers=headers).json()], [2])

    def test_secretary_is_told_about_a_suspect_and_about_closing(self):
        fault_id = self.suspect("205-A")
        self.act(fault_id, "false_alarm", self.user("caretaker"))
        self.suspect("101-A")                      # שנתון אחר
        alerts = self.client.get("/api/alerts", headers=self.login("secretary_h")).json()
        self.assertEqual(sorted((a["type"], a["room_id"]) for a in alerts),
                         [("fault_closed", "205"), ("fault_suspect", "205")])


class TestRepairs(FaultsTestBase):
    def setUp(self):
        super().setUp()
        self.headers = self.login("caretaker")
        self.fault = self.suspect("205-A")
        self.act(self.fault, "confirm", self.user("caretaker"))

    def repair(self, fault_id=None, headers=None, **body):
        return self.client.post(f"/api/faults/{fault_id or self.fault}/repairs",
                                json={"work_done": "הוחלף מדחס", **body}, headers=headers or self.headers)

    def repairs(self):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, fault_id, ac_id, work_done, cost, technician, date FROM repairs")]

    def test_repair_is_saved_and_fault_moves_to_testing(self):
        res = self.repair(cost=450.5, technician=" משה ", date="2026-01-05")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["status"], "fixed_testing")
        self.assertFalse(res.json()["can_repair"])
        self.assertEqual(res.json()["history"][-1]["note"], "הוחלף מדחס")
        self.assertEqual(self.repairs(), [{
            "id": 1, "fault_id": self.fault, "ac_id": "205-A", "work_done": "הוחלף מדחס", "cost": 450.5,
            "technician": "משה", "date": "2026-01-05"}])

    def test_only_work_done_is_required(self):
        self.assertEqual(self.repair().status_code, 200)
        saved = self.repairs()[0]
        self.assertEqual((saved["cost"], saved["technician"], saved["date"]),
                         (None, None, date.today().isoformat()))

    def test_sensor_repair_has_no_ac(self):
        with connect(self.path) as conn:
            fault_id = create_fault(conn, kind="sensor", source="auto", room_id="101", sensor="presence",
                                    description="לא הגיע נתון", status="open")["id"]
        self.assertEqual(self.repair(fault_id).status_code, 200)
        self.assertIsNone(self.repairs()[0]["ac_id"])

    def test_bad_repairs_change_nothing(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        for body in ({"work_done": "  "}, {"work_done": "x" * 501}, {"cost": -1}, {"date": tomorrow},
                     {"technician": "x" * 101}):
            self.assertEqual(self.repair(**body).status_code, 400, body)
        for body in ({"date": "אתמול"}, {"cost": "יקר"}, {"extra": 1}):
            self.assertEqual(self.repair(**body).status_code, 422, body)
        self.assertEqual(self.repair(999999).status_code, 404)
        self.assertEqual(self.repairs(), [])
        self.assertEqual(self.fault_row(self.fault)["status"], "open")

    def test_suspect_cannot_be_repaired_before_it_is_confirmed(self):
        suspect = self.suspect("101-A")
        self.assertEqual(self.repair(suspect).status_code, 409)
        self.assertEqual(self.repairs(), [])

    def test_only_caretaker_records_a_repair(self):
        for username in ("secretary_h", "management"):
            self.assertEqual(self.repair(headers=self.login(username)).status_code, 403, username)
        self.assertEqual(self.repairs(), [])


class TestOverdue(FaultsTestBase):
    def ago(self, **delta):
        return (datetime.now() - timedelta(**delta)).isoformat(timespec="seconds")

    def faults(self):
        return self.client.get("/api/faults", headers=self.login("caretaker")).json()

    def set_rule(self, active=True, **params):
        with connect(self.path) as conn:
            old = json.loads(conn.execute("SELECT params FROM rules WHERE code = 'BR-20b'").fetchone()["params"])
            conn.execute("UPDATE rules SET params = ?, is_active = ? WHERE code = 'BR-20b'",
                         (json.dumps({**old, **params}), 1 if active else 0))

    def test_untreated_faults_are_marked_and_come_first(self):
        fresh = self.suspect("101-A", timestamp=self.ago(hours=23))
        old_suspect = self.suspect("102-A", timestamp=self.ago(hours=25))
        fresh_open = self.suspect("103-A", status="open", timestamp=self.ago(days=2))
        old_open = self.suspect("104-A", status="open", timestamp=self.ago(days=4))
        faults = self.faults()
        self.assertEqual([f["id"] for f in faults], [old_suspect, old_open, fresh, fresh_open])
        self.assertEqual([f["overdue"] for f in faults], [True, True, False, False])

    def test_treating_a_fault_removes_the_mark(self):
        fault = self.suspect(timestamp=self.ago(days=10))
        self.assertTrue(self.faults()[0]["overdue"])
        self.assertFalse(self.act(fault, "confirm", self.user("caretaker"))["overdue"])

    def test_times_come_from_the_rule(self):
        self.suspect(timestamp=self.ago(hours=3))
        self.assertFalse(self.faults()[0]["overdue"])
        self.set_rule(suspect_hours=2)
        self.assertTrue(self.faults()[0]["overdue"])
        self.set_rule(suspect_hours=10 ** 15)
        self.assertFalse(self.faults()[0]["overdue"])
        self.set_rule(active=False, suspect_hours=2)
        self.assertFalse(self.faults()[0]["overdue"])


class TestOverdueReminders(FaultsTestBase):
    """תזכורת לאב הבית על תקלה שלא טופלה בזמן (אישיו #42, BR-20b)."""

    OPENED = "2026-12-17T09:00:00"

    def remind(self, timestamp):
        with connect(self.path) as conn:
            return send_overdue_reminders(conn, timestamp)

    def reminders(self):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT recipient_role, ac_id, message FROM alerts WHERE type = 'fault_reminder'")]

    def test_suspect_after_24_hours_gets_a_reminder_for_the_caretaker_only(self):
        # התזכורת לפי השעון של השרת. הקריאה בשעה קבועה ביום: קריאה בלילה מפעילה את כיבוי הלילה,
        # שמנסה לשלוח פקודות למזגנים. הסימון בכתום של חשד בן 25 שעות נבדק ב-TestOverdue.
        opened = (datetime.now() - timedelta(hours=25)).isoformat(timespec="seconds")
        fault = self.suspect("205-A", timestamp=opened)
        res = self.client.post("/api/sensors/readings", json={"room_id": "101", "timestamp": "2026-12-18T09:00:00"})
        self.assertEqual(res.status_code, 200)
        reminders = self.reminders()
        self.assertTrue(reminders)
        self.assertEqual({r["recipient_role"] for r in reminders}, {"caretaker"})
        self.assertEqual({r["ac_id"] for r in reminders}, {"205-A"})
        self.assertIn(f"(תקלה {fault})", reminders[0]["message"])

    def test_no_reminder_before_the_time(self):
        self.suspect(timestamp=self.OPENED)
        self.suspect("101-A", status="open", timestamp=self.OPENED)
        self.assertEqual(self.remind("2026-12-18T08:59:00"), [])
        self.assertEqual(self.reminders(), [])

    def test_open_fault_after_3_days_gets_a_reminder(self):
        fault = self.suspect(status="open", timestamp=self.OPENED)
        self.assertEqual(self.remind("2026-12-20T09:00:00"), [fault])

    def test_one_reminder_until_the_fault_is_updated(self):
        fault = self.suspect(timestamp=self.OPENED)
        self.assertEqual(self.remind("2026-12-18T09:00:00"), [fault])
        self.assertEqual(self.remind("2026-12-19T09:00:00"), [])
        with connect(self.path) as conn:
            apply_action(conn, fault, "confirm", user=self.user("caretaker"), timestamp="2026-12-19T10:00:00")
        self.assertEqual(self.remind("2026-12-22T10:00:00"), [fault])


class TestAddFaultApi(FaultsTestBase):
    """אב הבית מוסיף תקלה שחיישן לא רואה (אישיו #26, FR-18)."""

    def add(self, username, body):
        return self.client.post("/api/faults", json=body, headers=self.login(username))

    def count(self, table):
        with connect(self.path) as conn:
            return conn.execute(f"SELECT COUNT(*) n FROM {table}").fetchone()["n"]

    def test_caretaker_adds_a_fault_and_it_is_saved(self):
        res = self.add("caretaker", {"ac_id": "101-B", "description": "  מטפטף מים על השולחן  "})
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual((body["ac_id"], body["room_id"], body["kind"]), ("101-B", "101", "ac"))
        self.assertEqual((body["source"], body["status"]), ("caretaker", "open"))
        self.assertEqual(body["description"], "מטפטף מים על השולחן")
        self.assertEqual(body["actions"], ["start_work"])
        self.assertTrue(body["can_edit"])
        self.assertEqual([h["action"] for h in body["history"]], ["create"])

        row = self.fault_row(body["id"])
        caretaker_id = self.user("caretaker")["id"]
        self.assertEqual((row["source"], row["opened_by"], row["ac_id"]), ("caretaker", caretaker_id, "101-B"))
        self.assertEqual(self.history(body["id"])[0]["user_id"], caretaker_id)
        self.assertEqual(self.ac_status("101-B"), "faulty")
        self.assertEqual(self.ac_status("101-A"), "ok")

    def test_new_fault_appears_at_once_in_the_list_with_its_ac(self):
        fid = self.add("caretaker", {"ac_id": "101-B", "description": "רעש חזק"}).json()["id"]
        for username in ("caretaker", "management", "secretary_d"):
            res = self.client.get("/api/faults", headers=self.login(username))
            faults = {f["id"]: f for f in res.json()}
            self.assertIn(fid, faults, username)
            self.assertEqual(faults[fid]["ac_id"], "101-B")
        secretary_view = {f["id"]: f for f in self.client.get(
            "/api/faults", headers=self.login("secretary_d")).json()}[fid]
        self.assertEqual((secretary_view["actions"], secretary_view["can_edit"]), ([], False))
        res = self.client.get("/api/faults", headers=self.login("secretary_h"))
        self.assertNotIn(fid, {f["id"] for f in res.json()})

    def test_room_shows_the_ac_faulty(self):
        self.add("caretaker", {"ac_id": "101-B", "description": "ריח שרוף"})
        room = self.client.get("/api/rooms/101", headers=self.login("caretaker")).json()
        self.assertEqual({a["id"]: a["status"] for a in room["acs"]}["101-B"], "faulty")

    def test_no_alert_is_sent(self):
        before = self.count("alerts")
        self.add("caretaker", {"ac_id": "101-B", "description": "מטפטף"})
        self.assertEqual(self.count("alerts"), before)

    def test_several_active_faults_on_the_same_ac_are_allowed(self):
        auto_id = self.suspect("101-A")
        res = self.add("caretaker", {"ac_id": "101-A", "description": "גם מטפטף"})
        self.assertEqual(res.status_code, 201)
        self.assertNotEqual(res.json()["id"], auto_id)
        self.assertEqual(self.fault_row(auto_id)["status"], "suspect")
        self.assertEqual(self.ac_status("101-A"), "faulty")  # יש תקלה פתוחה

    def test_only_caretaker_can_add(self):
        for username in ("secretary_d", "secretary_h", "secretary_v", "management"):
            res = self.add(username, {"ac_id": "101-A", "description": "רעש"})
            self.assertEqual(res.status_code, 403, username)
            self.assertEqual(res.json()["detail"], "רק אב הבית יכול להוסיף תקלה")
        self.assertEqual(self.count("faults"), 0)
        self.assertEqual(self.ac_status("101-A"), "ok")

    def test_login_required(self):
        res = self.client.post("/api/faults", json={"ac_id": "101-A", "description": "רעש"})
        self.assertEqual(res.status_code, 401)
        self.assertEqual(self.count("faults"), 0)

    def test_unknown_ac_or_empty_description_returns_400(self):
        cases = [
            ({"ac_id": "999-Z", "description": "רעש"}, "המזגן 999-Z לא קיים"),
            ({"ac_id": "101-A", "description": "   "}, "חסר תיאור"),
            ({"ac_id": "101-A", "description": ""}, "חסר תיאור"),
        ]
        for body, detail in cases:
            res = self.add("caretaker", body)
            self.assertEqual(res.status_code, 400, body)
            self.assertEqual(res.json()["detail"], detail)
        self.assertEqual(self.count("faults"), 0)

    def test_bad_requests_are_rejected(self):
        cases = [
            {"ac_id": "101-A"},
            {"description": "רעש"},
            {},
            {"ac_id": "101-A", "description": "x" * 1001},
            {"ac_id": "", "description": "רעש"},
            {"ac_id": "x" * 21, "description": "רעש"},
            {"ac_id": 101, "description": "רעש"},
            {"ac_id": "101-A", "description": None},
            {"ac_id": "101-A", "description": "רעש", "source": "auto"},
            {"ac_id": "101-A", "description": "רעש", "status": "closed"},
            {"ac_id": "101-A", "description": "רעש", "kind": "sensor"},
        ]
        for body in cases:
            res = self.add("caretaker", body)
            self.assertEqual(res.status_code, 422, body)
        self.assertEqual(self.count("faults"), 0)

    def test_longest_description_is_accepted(self):
        res = self.add("caretaker", {"ac_id": "101-A", "description": "x" * 1000})
        self.assertEqual(res.status_code, 201)

    def test_ac_id_is_not_open_to_sql_injection(self):
        res = self.add("caretaker", {"ac_id": "101-A' OR '1'='1", "description": "רעש"})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.count("faults"), 0)


if __name__ == "__main__":
    unittest.main()
