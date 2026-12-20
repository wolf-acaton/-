"""תזכורת ניקוי (אישיו #36, FR-24, BR-15). מתיקיית backend:
    python -m unittest tests.test_cleaning -v

תנאי הסיום: מזגן שעבר את הסף מופיע ברשימה. "נוקה" מאפס את המונה.
"""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cleaning import ALERT_TYPE, CleaningError, check_cleaning, cleaning_list, mark_cleaned
from commands import process_reading
from db.database import connect
from db.seed import seed
from sensor_readings import save_message

NOW = "2026-12-17T09:00:00"
ON_AMPS = 9.8
OFF_AMPS = 0.05


def reading(room_id, timestamp, a_amps):
    return {
        "room_id": room_id,
        "timestamp": timestamp,
        "presence": True,
        "room_temp": 27.0,
        "acs": [{"ac_id": f"{room_id}-A", "temp_near_ac": 18.0 if a_amps > 1 else 27.0, "current_amps": a_amps}],
    }


class CleaningTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        # בנתוני הדמה כמה מזגנים כבר עברו את הסף. כאן מתחילים מאפס, ובכל טסט קובעים מה צריך.
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET hours_since_cleaning = 0, work_hours = 1000, is_on = 0, on_since = NULL")

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def set_hours(self, ac_id, hours):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET hours_since_cleaning = ? WHERE id = ?", (hours, ac_id))

    def due_ids(self, **kwargs):
        with connect(self.path) as conn:
            return [a["ac_id"] for a in cleaning_list(conn, now=NOW, **kwargs)["acs"]]

    def check(self, now=NOW):
        with connect(self.path) as conn:
            return check_cleaning(conn, now)

    def cleaning_alerts(self):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(
                "SELECT ac_id, recipient_role FROM alerts WHERE type = ? ORDER BY id", (ALERT_TYPE,))]

    def ac(self, ac_id):
        with connect(self.path) as conn:
            return dict(conn.execute("SELECT * FROM acs WHERE id = ?", (ac_id,)).fetchone())


class TestCleaningList(CleaningTestBase):
    def test_ac_past_the_threshold_is_in_the_list(self):
        self.set_hours("101-A", 300)
        self.set_hours("102-A", 299.9)
        self.assertEqual(self.due_ids(), ["101-A"])

    def test_most_urgent_first(self):
        self.set_hours("101-A", 310)
        self.set_hours("205-A", 450)
        self.set_hours("103-B", 320)
        self.assertEqual(self.due_ids(), ["205-A", "103-B", "101-A"])

    def test_item_details(self):
        self.set_hours("101-A", 320)
        with connect(self.path) as conn:
            result = cleaning_list(conn, now=NOW)
        self.assertEqual(result["every_work_hours"], 300)
        item = result["acs"][0]
        self.assertEqual(item["tag"], "AC-101-1")
        self.assertEqual(item["room_id"], "101")
        self.assertEqual(item["over_by"], 20)
        self.assertIsNone(item["last_cleaning"])

    def test_running_ac_counts_until_now(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET hours_since_cleaning = 299, is_on = 1, on_since = '2026-12-17T07:00:00' "
                         "WHERE id = '101-A'")
        self.assertEqual(self.due_ids(), ["101-A"])  # 299 + שעתיים שהוא דולק

    def test_threshold_from_the_rule(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-15'", (json.dumps({"every_work_hours": 100}),))
        self.set_hours("101-A", 150)
        self.assertEqual(self.due_ids(), ["101-A"])

    def test_inactive_rule_no_list_and_no_alert(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-15'")
        self.set_hours("101-A", 500)
        self.assertEqual(self.due_ids(), [])
        self.assertEqual(self.check(), [])

    def test_secretary_sees_only_her_grade(self):
        self.set_hours("101-A", 400)   # קומה 1 – ד׳
        self.set_hours("201-A", 400)   # קומה 2 – ה׳
        with connect(self.path) as conn:
            grade = conn.execute("SELECT grade_id FROM rooms WHERE id = '101'").fetchone()["grade_id"]
        self.assertEqual(self.due_ids(grade_id=grade), ["101-A"])


class TestAlert(CleaningTestBase):
    def test_one_alert_to_the_caretaker(self):
        self.set_hours("101-A", 301)
        self.assertEqual(self.check(), ["101-A"])
        self.assertEqual(self.check("2026-12-17T09:05:00"), [])
        self.assertEqual(self.check("2026-12-18T09:05:00"), [])
        self.assertEqual(self.cleaning_alerts(), [{"ac_id": "101-A", "recipient_role": "caretaker"}])

    def test_only_the_room_that_sent(self):
        self.set_hours("101-A", 301)
        self.set_hours("201-A", 301)
        with connect(self.path) as conn:
            self.assertEqual(check_cleaning(conn, NOW, room_id="101"), ["101-A"])
            self.assertEqual(check_cleaning(conn, NOW, room_id="201"), ["201-A"])

    def test_only_the_caretaker_gets_it(self):
        self.set_hours("101-A", 301)
        self.check("2026-12-17T20:00:00")  # בערב: נשמרת ברשימת "התראות הערב"
        with connect(self.path) as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT u.username, a.is_evening FROM alerts a JOIN users u ON u.id = a.recipient_user_id "
                "WHERE a.type = ?", (ALERT_TYPE,))]
        self.assertEqual(rows, [{"username": "caretaker", "is_evening": 1}])

    def test_threshold_changed_after_the_alert_no_second_alert(self):
        self.set_hours("101-A", 301)
        self.check()
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-15'", (json.dumps({"every_work_hours": 400}),))
        self.assertEqual(self.due_ids(), [])
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET params = ? WHERE code = 'BR-15'", (json.dumps({"every_work_hours": 300}),))
        self.assertEqual(self.check("2026-12-17T10:00:00"), [])  # עדיין לא נוקה: לא שולחים שוב

    def test_no_alert_below_the_threshold(self):
        self.set_hours("101-A", 200)
        self.assertEqual(self.check(), [])
        self.assertEqual(self.cleaning_alerts(), [])

    def test_alert_again_only_after_the_next_cleaning(self):
        self.set_hours("101-A", 301)
        self.check()
        with connect(self.path) as conn:
            mark_cleaned(conn, "101-A", now=NOW)
        self.set_hours("101-A", 305)  # עבד שוב 300 שעות
        self.assertEqual(self.check("2026-12-30T09:00:00"), ["101-A"])
        self.assertEqual(len(self.cleaning_alerts()), 2)

    def test_old_database_without_the_table(self):
        with connect(self.path) as conn:
            conn.execute("DROP TABLE cleaning_alerts")
        self.set_hours("101-A", 301)
        self.assertEqual(self.check(), ["101-A"])
        self.assertEqual(self.due_ids(), ["101-A"])


class TestMarkCleaned(CleaningTestBase):
    def test_cleaned_resets_the_counter_and_saves_history(self):
        self.set_hours("101-A", 320)
        with connect(self.path) as conn:
            caretaker = conn.execute("SELECT id FROM users WHERE username = 'caretaker'").fetchone()["id"]
            result = mark_cleaned(conn, "101-A", user_id=caretaker, now=NOW)
        self.assertEqual(result["date"], "2026-12-17")
        self.assertEqual(result["work_hours_at_cleaning"], 1000)
        self.assertEqual(self.ac("101-A")["hours_since_cleaning"], 0)
        self.assertEqual(self.ac("101-A")["work_hours"], 1000)  # שעות העבודה הכלליות לא מתאפסות
        self.assertEqual(self.due_ids(), [])
        with connect(self.path) as conn:
            rows = [dict(r) for r in conn.execute("SELECT ac_id, date, work_hours_at_cleaning, recorded_by FROM cleanings")]
        self.assertEqual(rows, [{"ac_id": "101-A", "date": "2026-12-17", "work_hours_at_cleaning": 1000,
                                 "recorded_by": caretaker}])

    def test_last_cleaning_date_in_the_list(self):
        with connect(self.path) as conn:
            mark_cleaned(conn, "101-A", day="2026-10-01", now=NOW)
        self.set_hours("101-A", 310)
        with connect(self.path) as conn:
            self.assertEqual(cleaning_list(conn, now=NOW)["acs"][0]["last_cleaning"], "2026-10-01")

    def test_running_ac_counts_from_the_cleaning(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET hours_since_cleaning = 310, is_on = 1, on_since = '2026-12-17T07:00:00' "
                         "WHERE id = '101-A'")
            result = mark_cleaned(conn, "101-A", now=NOW)
        self.assertEqual(result["work_hours_at_cleaning"], 1002)
        with connect(self.path) as conn:
            from decision_log import get_work_hours
            hours = get_work_hours(conn, ac_id="101-A", now="2026-12-17T10:00:00")[0]
        self.assertEqual(hours["hours_since_cleaning"], 1)
        self.assertEqual(hours["work_hours"], 1003)

    def test_bad_date(self):
        with connect(self.path) as conn:
            with self.assertRaises(CleaningError):
                mark_cleaned(conn, "101-A", day="17/12/2026", now=NOW)
            with self.assertRaises(CleaningError):
                mark_cleaned(conn, "101-A", day="2099-01-01", now=NOW)
        self.assertEqual(self.ac("101-A")["hours_since_cleaning"], 0)

    def test_unknown_ac(self):
        with connect(self.path) as conn:
            with self.assertRaises(CleaningError):
                mark_cleaned(conn, "999-A", now=NOW)


class TestHoursFromCurrentSensor(CleaningTestBase):
    def send(self, timestamp, amps):
        with connect(self.path) as conn:
            save_message(conn, reading("101", timestamp, amps))
            process_reading(conn, "101", timestamp)

    def test_turned_on_with_the_remote_counts(self):
        """המזגן הודלק בשלט: חיישן הזרם מזהה, וגם השעות האלה נספרות לניקוי."""
        self.set_hours("101-A", 298)
        self.send("2026-12-17T08:00:00", OFF_AMPS)
        self.send("2026-12-17T08:05:00", ON_AMPS)
        self.send("2026-12-17T08:10:00", ON_AMPS)   # שתי קריאות -> נרשם "שינוי בשלט"
        self.assertTrue(self.ac("101-A")["is_on"])
        with connect(self.path) as conn:
            self.assertEqual(cleaning_list(conn, now="2026-12-17T09:00:00")["acs"], [])
            due = [a["ac_id"] for a in cleaning_list(conn, now="2026-12-17T10:30:00")["acs"]]
        self.assertEqual(due, ["101-A"])


class TestDemoData(unittest.TestCase):
    """בנתוני הדמה כמה מזגנים כבר עברו 300 שעות, כדי שהרשימה לא תהיה ריקה בהדגמה."""

    def test_demo_list_is_not_empty_and_sorted(self):
        tmp = tempfile.mkdtemp()
        try:
            path, _ = seed(Path(tmp) / "test.db", data="demo", lessons_date="2026-12-17")
            with connect(path) as conn:
                acs = cleaning_list(conn, now=NOW)["acs"]
            self.assertGreater(len(acs), 0)
            hours = [a["hours_since_cleaning"] for a in acs]
            self.assertEqual(hours, sorted(hours, reverse=True))
            self.assertTrue(all(h >= 300 for h in hours))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestApi(CleaningTestBase):
    def setUp(self):
        super().setUp()
        from tests.device_auth import DeviceClient as TestClient

        from main import app
        self.client = TestClient(app)

    def headers(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def test_list(self):
        self.set_hours("101-A", 320)
        res = self.client.get("/api/cleaning", headers=self.headers("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body["can_mark"])
        self.assertEqual([a["tag"] for a in body["acs"]], ["AC-101-1"])

    def test_management_sees_but_cannot_mark(self):
        self.set_hours("101-A", 320)
        res = self.client.get("/api/cleaning", headers=self.headers("management"))
        self.assertFalse(res.json()["can_mark"])
        self.assertEqual(len(res.json()["acs"]), 1)
        res = self.client.post("/api/cleaning/AC-101-1", headers=self.headers("management"))
        self.assertEqual(res.status_code, 403)

    def test_secretary_sees_only_her_grade(self):
        self.set_hours("101-A", 320)
        self.set_hours("201-A", 320)
        res = self.client.get("/api/cleaning", headers=self.headers("secretary_d"))
        self.assertEqual([a["ac_id"] for a in res.json()["acs"]], ["101-A"])
        res = self.client.post("/api/cleaning/AC-101-1", headers=self.headers("secretary_d"))
        self.assertEqual(res.status_code, 403)

    def test_mark_cleaned(self):
        self.set_hours("101-A", 320)
        res = self.client.post("/api/cleaning/ac-101-1", json={"date": "2026-12-16"},
                               headers=self.headers("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["date"], "2026-12-16")
        self.assertEqual(self.ac("101-A")["hours_since_cleaning"], 0)
        card = self.client.get("/api/acs/AC-101-1", headers=self.headers("caretaker")).json()
        self.assertEqual(card["last_cleaning"], "2026-12-16")
        self.assertEqual(card["cleanings"][0]["recorded_by"], "יהודה שרטר")

    def test_mark_cleaned_without_body(self):
        self.set_hours("101-A", 320)
        res = self.client.post("/api/cleaning/AC-101-1", headers=self.headers("caretaker"))
        self.assertEqual(res.status_code, 200, res.text)

    def test_errors(self):
        headers = self.headers("caretaker")
        self.assertEqual(self.client.post("/api/cleaning/AC-999-1", headers=headers).status_code, 404)
        res = self.client.post("/api/cleaning/AC-101-1", json={"date": "אתמול"}, headers=headers)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.client.get("/api/cleaning").status_code, 401)

    def test_reading_sends_the_alert(self):
        self.set_hours("101-A", 320)
        res = self.client.post("/api/sensors/readings", json=reading("101", NOW, OFF_AMPS))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["cleaning_alerts"], ["101-A"])
        res = self.client.post("/api/sensors/readings", json=reading("101", "2026-12-17T09:05:00", OFF_AMPS))
        self.assertEqual(res.json()["cleaning_alerts"], [])


if __name__ == "__main__":
    unittest.main()
