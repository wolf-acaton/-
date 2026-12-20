"""מיזי – עוזר הצ'אט (אישיו #101). מתיקיית backend:
    python -m unittest tests.test_assistant -v

הבדיקות לא פונות לאינטרנט: הבקשה ל-Gemini מוחלפת בפונקציה מזויפת.
"""

import os
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import assistant
from assistant import NOT_FOUND, AssistantUnavailable
from db.database import connect
from db.seed import seed
from decision_log import record_decision
from faults import apply_action, create_fault

try:
    from tests.device_auth import DeviceClient as TestClient
except ImportError:  # בלי fastapi מותקן רצות רק בדיקות הלוגיקה
    TestClient = None

NOW = datetime(2026, 12, 17, 12, 0)   # "היום" של הבדיקות. "אתמול" = 16.12.2026


class AssistantBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo")
        self.env = mock.patch.dict(os.environ, {"AKLIMA_DB": str(self.path)})
        self.env.start()
        os.environ.pop("GEMINI_API_KEY", None)
        # קובץ .env אמיתי של המפתחת לא ישפיע על הבדיקות
        self.env_file = mock.patch.object(assistant, "ENV_FILE", Path(self.tmp) / "no.env")
        self.env_file.start()
        assistant._status_cache.update(checked=0.0, ok=False, reason=None)
        with connect(self.path) as conn:
            self.caretaker = dict(conn.execute("SELECT * FROM users WHERE role = 'caretaker'").fetchone())

    def tearDown(self):
        self.env_file.stop()
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fault(self, ac_id, opened, description="לא מקרר"):
        with connect(self.path) as conn:
            fid = create_fault(conn, "ac", "auto", description, ac_id=ac_id, notify=False, timestamp=opened)["id"]
            apply_action(conn, fid, "confirm", user=self.caretaker, notify=False, timestamp=opened)
        return fid

    def repair(self, fid, ac_id, day, cost):
        with connect(self.path) as conn:
            conn.execute("INSERT INTO repairs (fault_id, ac_id, work_done, cost, date) VALUES (?, ?, 'החלפת קבל', ?, ?)",
                         (fid, ac_id, cost, day))

    def reading(self, room_id, timestamp, temperature, presence=1):
        with connect(self.path) as conn:
            conn.execute("INSERT INTO sensor_readings (timestamp, room_id, presence, temperature) VALUES (?, ?, ?, ?)",
                         (timestamp, room_id, presence, temperature))

    def facts(self, question, history=None):
        with connect(self.path) as conn:
            return assistant.retrieve(conn, question, history, now=NOW)

    def ask(self, question, history=None):
        with connect(self.path) as conn:
            return assistant.answer(conn, question, history, now=NOW)

    def text(self, facts):
        return "\n".join(f.text for f in facts)


class TestUnderstandingTheQuestion(AssistantBase):
    def parse(self, text):
        with connect(self.path) as conn:
            return assistant.parse_question(conn, text, NOW)

    def test_room_ac_and_floor(self):
        q = self.parse("למה בחדר 203 היה חם, ומה עם המזגן 104-B ובקומה 3?")
        self.assertEqual(q.rooms, ["203"])
        self.assertEqual(q.acs, ["104-B"])
        self.assertEqual(q.floors, [3])
        self.assertIn("temperature", q.topics)

    def test_unknown_room_is_ignored(self):
        self.assertEqual(self.parse("מה קורה בחדר 999?").rooms, [])

    def test_ac_tag_from_the_sticker(self):
        self.assertEqual(self.parse("מה עם AC-101-1?").acs, ["101-A"])

    def test_relative_dates_follow_the_system_clock(self):
        q = self.parse("מה היה אתמול?")
        self.assertEqual((q.since, q.until.date().isoformat()), (datetime(2026, 12, 16), "2026-12-16"))
        q = self.parse("כמה עלו התיקונים החודש?")
        self.assertEqual(q.since, datetime(2026, 12, 1))
        q = self.parse("ובחודש שעבר?")
        self.assertEqual((q.since.date().isoformat(), q.until.date().isoformat()), ("2026-11-01", "2026-11-30"))

    def test_explicit_date(self):
        q = self.parse("מה היה בחדר 101 ב-14.12?")
        self.assertEqual(q.since, datetime(2026, 12, 14))
        self.assertEqual(q.rooms, ["101"])  # 14.12 הוא לא מספר חדר

    def test_words_with_prefixes(self):
        q = self.parse("והתקלות בקומה 2?")
        self.assertIn("faults", q.topics)
        self.assertTrue(self.parse("איזה מזגן הכי בעייתי?").ranking)
        self.assertNotIn("temperature", self.parse("מה היה ביום חמישי בחדר 101?").topics)
        self.assertIn("temperature", self.parse("היה חם בחדר 101?").topics)


class TestRetrieval(AssistantBase):
    def test_why_was_it_hot(self):
        self.reading("203", "2026-12-16T09:00:00", 27.5)
        self.reading("203", "2026-12-16T10:00:00", 29.0)
        self.reading("203", "2026-12-15T10:00:00", 35.0)    # שלשום: לא בטווח
        with connect(self.path) as conn:
            record_decision(conn, "203-A", "off", "החדר ריק 15 דקות", "auto", timestamp="2026-12-16T09:30:00")
            conn.execute("INSERT INTO weather_forecast (hour, temperature, source, fetched_at) "
                         "VALUES ('2026-12-16T12:00', 31.0, 'api', '2026-12-16T00:00:00')")
        fid = self.fault("203-A", "2026-12-16T08:00:00")

        q, facts = self.facts("למה בחדר 203 היה חם אתמול?")
        text = self.text(facts)
        self.assertIn("מקסימום 29.0°", text)
        self.assertNotIn("35.0", text)
        self.assertIn("החדר ריק 15 דקות", text)
        self.assertIn(f"תקלה #{fid}", text)
        self.assertIn("31.0°", text)
        kinds = {f.source["kind"] for f in facts}
        self.assertTrue({"room", "readings", "decision", "fault", "weather"} <= kinds)
        self.assertTrue(all(f.source.get("room", "203") == "203" for f in facts if f.source["kind"] != "weather"))

    def test_repair_costs_on_a_floor_this_month(self):
        f1 = self.fault("201-A", "2026-12-02T09:00:00")
        self.repair(f1, "201-A", "2026-12-03", 450)
        f2 = self.fault("205-B", "2026-12-05T09:00:00")
        self.repair(f2, "205-B", "2026-12-06", 300.5)
        f3 = self.fault("101-A", "2026-12-05T09:00:00")
        self.repair(f3, "101-A", "2026-12-06", 9999)        # קומה אחרת
        f4 = self.fault("202-A", "2026-11-20T09:00:00")
        self.repair(f4, "202-A", "2026-11-21", 7777)        # חודש קודם

        _, facts = self.facts("כמה עלו התיקונים בקומה 2 החודש?")
        text = self.text(facts)
        self.assertIn("2 תיקונים, עלות כוללת 750.50 ₪", text)
        self.assertNotIn("9,999", text)
        self.assertNotIn("7,777", text)

    def test_most_problematic_ac(self):
        for day in ("2026-12-01", "2026-12-05", "2026-12-09"):
            fid = self.fault("305-A", f"{day}T09:00:00")
            with connect(self.path) as conn:   # תקלה חדשה על אותו מזגן נפתחת רק אחרי שהקודמת נסגרה
                apply_action(conn, fid, "mark_fixed", notify=False, timestamp=f"{day}T12:00:00")
                apply_action(conn, fid, "fix_verified", notify=False, timestamp=f"{day}T13:00:00")
        self.fault("110-B", "2026-12-02T09:00:00")
        _, facts = self.facts("איזה מזגן הכי בעייתי?")
        ranking = next(f for f in facts if f.source["kind"] == "ranking")
        self.assertIn("1. מזגן 305-A (חדר 305): 3 תקלות", ranking.text)
        self.assertIn("2. מזגן 110-B", ranking.text)

    def test_nothing_about_the_place(self):
        _, facts = self.facts("יש תקלות בחדר 107?")
        self.assertIn("אין תקלות רשומות בחדר 107", self.text(facts))

    def test_unrelated_question_finds_nothing(self):
        self.assertEqual(self.facts("איך מכינים עוגת שוקולד?")[1], [])

    def test_follow_up_question(self):
        self.fault("204-A", "2026-12-10T09:00:00", "רעש חזק")
        history = [{"role": "user", "text": "יש תקלות בחדר 203?"},
                   {"role": "assistant", "text": "אין תקלות רשומות בחדר 203."}]
        _, facts = self.facts("ומה עם 204?", history)
        self.assertIn("רעש חזק", self.text(facts))

    def test_cleaning(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET hours_since_cleaning = 450 WHERE id = '302-B'")
        _, facts = self.facts("אילו מזגנים צריך לנקות?")
        self.assertIn("מזגן 302-B (חדר 302): 450 שעות", self.text(facts))


class FakeGemini:
    """מחליף את הבקשה לשרת. שומר מה נשלח, ומחזיר תשובה קבועה או שגיאה."""

    def __init__(self, reply="בחדר 203 היה חם כי המזגן כבה (חדר 203, אתמול).", error=None):
        self.reply, self.error, self.calls = reply, error, []

    def __call__(self, method, url, body=None, timeout=None):
        self.calls.append({"method": method, "url": url, "body": body})
        if self.error:
            raise AssistantUnavailable(self.error)
        if method == "GET":
            return {"name": "models/x"}
        return {"candidates": [{"content": {"parts": [{"text": self.reply}]}}]}


class TestAnswers(AssistantBase):
    def with_key(self, fake):
        os.environ["GEMINI_API_KEY"] = "test-key"
        return mock.patch.object(assistant, "_http_json", fake)

    def test_answer_from_the_data(self):
        self.fault("203-A", "2026-12-16T08:00:00")
        fake = FakeGemini()
        with self.with_key(fake):
            result = self.ask("יש תקלות בחדר 203?",
                              history=[{"role": "user", "text": "שלום"}, {"role": "assistant", "text": "היי!"}])
        self.assertEqual(result["mode"], "ai")
        self.assertEqual(result["answer"], fake.reply)
        self.assertTrue(any(s["kind"] == "fault" and s["room"] == "203" for s in result["sources"]))

        body = fake.calls[-1]["body"]
        self.assertIn(NOT_FOUND, body["systemInstruction"]["parts"][0]["text"])
        last = body["contents"][-1]["parts"][0]["text"]
        self.assertIn("נתונים מהמסד", last)
        self.assertIn("לא מקרר", last)
        self.assertEqual([c["role"] for c in body["contents"]], ["user", "model", "user"])
        self.assertNotIn("test-key", str(body))  # המפתח רק בכותרת, לא בגוף ולא בכתובת
        self.assertNotIn("test-key", fake.calls[-1]["url"])

    def test_no_data_does_not_call_the_ai(self):
        fake = FakeGemini()
        with self.with_key(fake):
            result = self.ask("מי ניצח במשחק אתמול?")
        self.assertEqual((result["answer"], result["mode"], result["sources"]), (NOT_FOUND, "no_data", []))
        self.assertEqual(fake.calls, [])

    def test_model_says_not_found(self):
        fake = FakeGemini(reply=NOT_FOUND + ".")
        with self.with_key(fake):
            result = self.ask("יש תקלות בחדר 203?")
        self.assertEqual((result["answer"], result["sources"]), (NOT_FOUND, []))

    def test_without_a_key_shows_the_data_and_a_clear_message(self):
        self.fault("203-A", "2026-12-16T08:00:00")
        with mock.patch.object(assistant, "_http_json", side_effect=AssertionError("אסור לפנות לרשת")):
            result = self.ask("יש תקלות בחדר 203?")
            self.assertEqual(assistant.status()["reason"], "no_key")
        self.assertEqual((result["mode"], result["available"]), ("offline", False))
        self.assertIn("אין לי חיבור ל-AI", result["answer"])
        self.assertIn("לא מקרר", result["answer"])

    def test_no_internet(self):
        self.fault("203-A", "2026-12-16T08:00:00")
        with self.with_key(FakeGemini(error="offline")):
            result = self.ask("יש תקלות בחדר 203?")
            st = assistant.status()
        self.assertEqual((result["mode"], result["reason"]), ("offline", "offline"))
        self.assertEqual((st["available"], st["reason"]), (False, "offline"))
        self.assertIn("אין חיבור", st["message"])

    def test_status_is_checked_at_most_once_a_minute(self):
        fake = FakeGemini()
        with self.with_key(fake):
            self.assertTrue(assistant.status()["available"])
            self.assertTrue(assistant.status()["available"])
        self.assertEqual(len(fake.calls), 1)

    def test_key_from_env_file(self):
        env_file = Path(self.tmp) / ".env"
        env_file.write_text("# הערה\nGEMINI_API_KEY = \"from-file\"\n", encoding="utf-8")
        with mock.patch.object(assistant, "ENV_FILE", env_file):
            self.assertEqual(assistant.api_key(), "from-file")
            os.environ["GEMINI_API_KEY"] = "from-env"
            self.assertEqual(assistant.api_key(), "from-env")   # משתנה סביבה קודם לקובץ

    def test_question_must_be_reasonable(self):
        for bad in ("", "   ", "א" * 401):
            with self.assertRaises(assistant.QuestionError):
                self.ask(bad)


class TestRealBuilding(unittest.TestCase):
    """בנתונים האמיתיים יש חדרים בלי מספר: קוד מהתג ("2C03") ושם ("תפוח")."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="real")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def parse(self, text):
        with connect(self.path) as conn:
            return assistant.parse_question(conn, text, NOW)

    def test_room_by_name_or_code(self):
        self.assertEqual(self.parse("מה המצב בחדר תפוח?").rooms, ["2C03"])
        self.assertEqual(self.parse("ומה בתפוח?").rooms, ["2C03"])
        self.assertEqual(self.parse("יש תקלות ב-2c03?").rooms, ["2C03"])
        q = self.parse("יש תקלות במזגן 2C03-A?")
        self.assertEqual((q.rooms, q.acs), ([], ["2C03-A"]))

    def test_main_ac_not_decided_yet(self):
        with connect(self.path) as conn:
            _, facts = assistant.retrieve(conn, "מה המצב בחדר תפוח?", now=NOW)
        self.assertIn("(תפוח)", facts[0].text)
        self.assertIn("לא נקבע", facts[0].text)


@unittest.skipIf(TestClient is None, "fastapi לא מותקן")
class TestApi(AssistantBase):
    def setUp(self):
        super().setUp()
        from main import app
        self.client = TestClient(app)

    def headers(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def test_caretaker_and_management_only(self):
        for username, code in (("caretaker", 200), ("management", 200), ("secretary_d", 403)):
            h = self.headers(username)
            self.assertEqual(self.client.get("/api/assistant/status", headers=h).status_code, code, username)
            res = self.client.post("/api/assistant/ask", json={"question": "יש תקלות?"}, headers=h)
            self.assertEqual(res.status_code, code, username)

    def test_needs_login(self):
        self.assertEqual(self.client.get("/api/assistant/status").status_code, 401)
        self.assertEqual(self.client.post("/api/assistant/ask", json={"question": "שלום"}).status_code, 401)

    def test_ask(self):
        res = self.client.post("/api/assistant/ask", json={"question": "מה המתכון לחלה?"},
                               headers=self.headers("caretaker"))
        self.assertEqual(res.json()["answer"], NOT_FOUND)
        st = self.client.get("/api/assistant/status", headers=self.headers("management")).json()
        self.assertEqual((st["available"], st["reason"], st["name"]), (False, "no_key", "מיזי"))

    def test_bad_question(self):
        h = self.headers("caretaker")
        self.assertEqual(self.client.post("/api/assistant/ask", json={"question": "  "}, headers=h).status_code, 400)
        res = self.client.post("/api/assistant/ask", json={"question": "שאלה", "history": "לא רשימה"}, headers=h)
        self.assertEqual(res.status_code, 422)


if __name__ == "__main__":
    unittest.main()
