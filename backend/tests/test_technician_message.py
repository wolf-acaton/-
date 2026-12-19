"""בדיקות להודעה לטכנאי (אישיו #102). מתיקיית backend:
    python -m unittest tests.test_technician_message -v
"""

import unittest
from datetime import date

from db.database import connect
from faults import FaultError, FaultNotFound, apply_action, create_fault, record_repair
from technician_message import NOT_ENTERED, build_message, can_prepare_message, collect_facts
from tests.test_faults import FaultsTestBase

AC = "205-A"
DESCRIPTION = "פועל 20 דקות בלי ירידה בטמפרטורה"


class MessageTestBase(FaultsTestBase):
    def setUp(self):
        super().setUp()
        self.caretaker = self.user("caretaker")
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET manufacturer = 'Tadiran', model = 'Platinum 24', year = 2023 WHERE id = ?",
                         (AC,))
            conn.execute("DELETE FROM repairs")
            self.tag = conn.execute("SELECT tag FROM acs WHERE id = ?", (AC,)).fetchone()["tag"]

    def message(self, fault_id):
        with connect(self.path) as conn:
            return build_message(conn, fault_id)

    def facts(self, fault_id):
        with connect(self.path) as conn:
            return collect_facts(conn, fault_id)

    def open_fault(self):
        fault_id = self.suspect(AC)
        self.act(fault_id, "confirm", self.caretaker)
        return fault_id

    def repair(self, fault_id, work="הוחלף מדחס", **kwargs):
        with connect(self.path) as conn:
            record_repair(conn, fault_id, self.caretaker, work, repair_date=date(2026, 1, 5), **kwargs)

    def fail_check(self, fault_id, note="הטמפרטורה לא ירדה"):
        self.act(fault_id, "fix_failed", note=note)


class TestMessageContent(MessageTestBase):
    def test_ac_details_symptom_and_detection(self):
        text = self.message(self.open_fault())
        for expected in (self.tag, "חדר: 205 (קומה 2)", "Tadiran", "Platinum 24", "2023", DESCRIPTION,
                         "זוהתה אוטומטית על ידי המערכת", "פתוחה"):
            self.assertIn(expected, text)

    def test_opened_at_is_shown(self):
        fault_id = self.suspect(AC, timestamp="2026-12-17T08:30:00")
        self.assertIn("17.12.2026 08:30", self.message(fault_id))

    def test_caretaker_fault_says_so(self):
        with connect(self.path) as conn:
            fault_id = create_fault(conn, "ac", "caretaker", "טפטוף מהמזגן", ac_id=AC, user=self.caretaker)["id"]
            text = build_message(conn, fault_id)
        self.assertIn("נרשמה על ידי אב הבית", text)
        self.assertIn("טפטוף מהמזגן", text)
        self.assertNotIn("זוהתה אוטומטית", text)

    def test_suspect_is_marked_unconfirmed(self):
        self.assertIn("חשד (טרם אושרה)", self.message(self.suspect(AC)))

    def test_missing_ac_fields_are_not_invented(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET manufacturer = NULL, model = '', year = NULL WHERE id = ?", (AC,))
        text = self.message(self.open_fault())
        for field in ("יצרן", "דגם", "שנה"):
            self.assertIn(f"- {field}: {NOT_ENTERED}", text)

    def test_no_repairs(self):
        text = self.message(self.open_fault())
        self.assertIn("- אין תיקונים קודמים רשומים", text)
        self.assertNotIn("הבדיקה אחרי התיקון", text)

    def test_nothing_is_saved(self):
        fault_id = self.open_fault()
        with connect(self.path) as conn:
            before = [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("faults", "fault_status_history", "repairs", "alerts")]
        self.message(fault_id)
        with connect(self.path) as conn:
            after = [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                     for t in ("faults", "fault_status_history", "repairs", "alerts")]
        self.assertEqual(before, after)


class TestRepairHistory(MessageTestBase):
    def test_previous_repair_with_details(self):
        old = self.open_fault()
        self.repair(old, cost=450.5, technician="משה")
        self.act(old, "fix_verified")
        text = self.message(self.open_fault())
        self.assertIn("- 05.01.2026: הוחלף מדחס (טכנאי: משה, עלות: 450.50 ₪)", text)
        self.assertNotIn("הבדיקה אחרי התיקון נכשלה", text)

    def test_repair_without_cost_or_technician_shows_neither(self):
        old = self.open_fault()
        self.repair(old)
        self.act(old, "fix_verified")
        text = self.message(self.open_fault())
        self.assertIn("- 05.01.2026: הוחלף מדחס\n", text)
        self.assertNotIn("עלות", text)
        self.assertNotIn("טכנאי:", text)

    def test_failed_repair_is_marked_with_the_reason(self):
        fault_id = self.open_fault()
        self.repair(fault_id)
        self.fail_check(fault_id)
        text = self.message(fault_id)
        self.assertIn("הבדיקה אחרי התיקון נכשלה והתקלה נפתחה מחדש: הטמפרטורה לא ירדה", text)

    def test_only_the_failed_repair_is_marked(self):
        fault_id = self.open_fault()
        self.repair(fault_id, work="ניקוי מסנן")
        self.fail_check(fault_id)
        self.repair(fault_id, work="החלפת מדחס")
        text = self.message(fault_id)
        first, second = text.index("ניקוי מסנן"), text.index("החלפת מדחס")
        self.assertEqual(text.count("הבדיקה אחרי התיקון נכשלה"), 1)
        self.assertLess(first, text.index("הבדיקה אחרי התיקון נכשלה"))
        self.assertLess(text.index("הבדיקה אחרי התיקון נכשלה"), second)
        self.assertEqual([r["failed"] for r in self.facts(fault_id)["repairs"]], [True, False])

    def test_failure_stays_with_its_repair_when_dates_are_out_of_order(self):
        fault_id = self.open_fault()
        self.repair(fault_id, work="תיקון ראשון")  # 05.01.2026
        self.fail_check(fault_id)
        with connect(self.path) as conn:
            record_repair(conn, fault_id, self.caretaker, "תיקון שני", repair_date=date(2026, 1, 1))
        repairs = self.facts(fault_id)["repairs"]
        self.assertEqual([(r["work_done"], r["failed"]) for r in repairs],
                         [("תיקון שני", False), ("תיקון ראשון", True)])

    def test_repairs_of_other_acs_are_not_included(self):
        other = self.suspect("101-A")
        self.act(other, "confirm", self.caretaker)
        self.repair(other, work="תיקון במזגן אחר")
        self.assertNotIn("תיקון במזגן אחר", self.message(self.open_fault()))

    def test_repair_without_history_has_no_outcome(self):
        # תיקון שנוסף ישירות למסד (כמו בנתוני הדמו) לא מקבל תוצאה מומצאת
        fault_id = self.open_fault()
        with connect(self.path) as conn:
            conn.execute("INSERT INTO repairs (fault_id, ac_id, work_done, date) VALUES (?, ?, 'החלפת גז', '2025-03-01')",
                         (fault_id, AC))
        repairs = self.facts(fault_id)["repairs"]
        self.assertEqual([(r["work_done"], r["failed"]) for r in repairs], [("החלפת גז", False)])


class TestReplacementAdvice(MessageTestBase):
    def test_no_recommendation_for_new_ac(self):
        self.assertNotIn("המלצה", self.message(self.open_fault()))

    def test_recommendation_with_the_existing_reasons(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET year = 2005 WHERE id = ?", (AC,))
        text = self.message(self.open_fault())
        self.assertIn("המלצה: כדאי לשקול החלפה של המזגן.", text)
        self.assertIn("המזגן בן", text)
        self.assertIn("משנת 2005", text)


class TestWhoCanGetAMessage(MessageTestBase):
    def test_unknown_fault(self):
        with connect(self.path) as conn, self.assertRaises(FaultNotFound):
            build_message(conn, 9999)

    def test_sensor_fault_is_refused(self):
        with connect(self.path) as conn:
            fault_id = create_fault(conn, "sensor", "auto", "שותק", room_id="205", sensor="presence")["id"]
            with self.assertRaises(FaultError):
                build_message(conn, fault_id)

    def test_closed_fault_is_refused(self):
        fault_id = self.suspect(AC)
        self.act(fault_id, "false_alarm", self.caretaker)
        with connect(self.path) as conn, self.assertRaises(FaultError):
            build_message(conn, fault_id)

    def test_can_prepare_message_by_status(self):
        base = {"kind": "ac"}
        for status, expected in (("suspect", True), ("open", True), ("in_progress", True),
                                 ("fixed_testing", True), ("closed", False)):
            self.assertEqual(can_prepare_message({**base, "status": status}), expected, status)
        self.assertFalse(can_prepare_message({"kind": "sensor", "status": "open"}))


class TestMessageApi(MessageTestBase):
    def setUp(self):
        super().setUp()
        self.fault = self.open_fault()

    def post(self, fault_id=None, username="caretaker"):
        headers = self.login(username) if username else {}
        return self.client.post(f"/api/faults/{fault_id or self.fault}/technician-message", headers=headers)

    def test_caretaker_gets_the_message(self):
        res = self.post()
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"message": self.message(self.fault)})
        self.assertIn(self.tag, res.json()["message"])

    def test_secretary_and_management_are_refused(self):
        for username in ("secretary_h", "secretary_d", "management"):
            self.assertEqual(self.post(username=username).status_code, 403, username)

    def test_no_login_is_refused(self):
        self.assertEqual(self.post(username=None).status_code, 401)

    def test_unknown_fault(self):
        self.assertEqual(self.post(9999).status_code, 404)

    def test_sensor_and_closed_faults_are_refused(self):
        with connect(self.path) as conn:
            sensor = create_fault(conn, "sensor", "auto", "שותק", room_id="205", sensor="presence")["id"]
        closed = self.suspect("101-A")
        self.act(closed, "false_alarm", self.caretaker)
        for fault_id in (sensor, closed):
            res = self.post(fault_id)
            self.assertEqual(res.status_code, 400, res.text)
            self.assertIn("הודעה לטכנאי", res.json()["detail"])

    def test_secretary_is_refused_before_the_fault_is_looked_up(self):
        self.assertEqual(self.post(9999, username="secretary_h").status_code, 403)

    def test_button_flag_in_the_list_and_in_one_fault(self):
        with connect(self.path) as conn:
            create_fault(conn, "sensor", "auto", "שותק", room_id="205", sensor="presence")
        closed = self.suspect("101-A")
        self.act(closed, "false_alarm", self.caretaker)
        flags = {}
        for username in ("caretaker", "secretary_h", "management"):
            rows = self.client.get("/api/faults?include_closed=true", headers=self.login(username)).json()
            flags[username] = {(f["kind"], f["status"]): f["can_prepare_message"] for f in rows}
        self.assertEqual(flags["caretaker"], {("ac", "open"): True, ("sensor", "suspect"): False,
                                              ("ac", "closed"): False})
        for username in ("secretary_h", "management"):
            self.assertFalse(any(flags[username].values()), username)
        one = self.client.get(f"/api/faults/{self.fault}", headers=self.login("caretaker")).json()
        self.assertTrue(one["can_prepare_message"])

    def test_request_changes_nothing(self):
        with connect(self.path) as conn:
            before = conn.execute("SELECT status, updated_at FROM faults WHERE id = ?", (self.fault,)).fetchone()
        self.post()
        with connect(self.path) as conn:
            after = conn.execute("SELECT status, updated_at FROM faults WHERE id = ?", (self.fault,)).fetchone()
        self.assertEqual(tuple(before), tuple(after))


if __name__ == "__main__":
    unittest.main()
