"""מיזי – עוזר הצ'אט (אישיו #101). מתיקיית backend:
    python -m unittest tests.test_assistant -v

הבדיקות לא פונות לאינטרנט: הבקשה ל-OpenAI מוחלפת בפונקציה מזויפת.
"""

import io
import os
import shutil
import tempfile
import unittest
import urllib.error
import zlib
from datetime import datetime
from pathlib import Path
from unittest import mock

import assistant
import assistant_docs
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
        os.environ.pop("OPENAI_API_KEY", None)
        # קובץ .env אמיתי של המפתחת לא ישפיע על הבדיקות
        self.env_file = mock.patch.object(assistant, "ENV_FILE", Path(self.tmp) / "no.env")
        self.env_file.start()
        # האינדקס של האפיון נשמר בתיקייה הזמנית, ולא דורס את זה של המפתחת
        self.index_file = mock.patch.object(assistant_docs, "INDEX_FILE", Path(self.tmp) / "index.json")
        self.index_file.start()
        assistant_docs._loaded.clear()
        assistant._status_cache.update(checked=0.0, ok=False, reason=None)
        with connect(self.path) as conn:
            self.caretaker = dict(conn.execute("SELECT * FROM users WHERE role = 'caretaker'").fetchone())

    def tearDown(self):
        assistant_docs._loaded.clear()
        self.index_file.stop()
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

    def test_how_many_acs_and_rooms(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET is_on = 0, status = 'ok'")
            conn.execute("UPDATE acs SET is_on = 1, status = 'faulty' WHERE id = '203-A'")
            rooms, acs = conn.execute("SELECT COUNT(DISTINCT r.id), COUNT(a.id) FROM rooms r "
                                      "LEFT JOIN acs a ON a.room_id = r.id WHERE r.floor = 2").fetchone()
            total = conn.execute("SELECT COUNT(*) FROM acs").fetchone()[0]
        _, facts = self.facts("כמה מזגנים יש בקומה 2")
        self.assertEqual(len(facts), 1)          # רק הספירה, בלי תקלות וטמפרטורות
        self.assertIn(f"קומה 2: {rooms} חדרים, {acs} מזגנים. דולקים עכשיו: 1, כבויים: {acs - 1}.", facts[0].text)
        self.assertIn("מקולקלים: 1", facts[0].text)

        with connect(self.path) as conn:         # חדר אחד בלי שנתון (כמו מזכירות) לא נספר ככיתה
            conn.execute("UPDATE rooms SET grade_id = NULL WHERE id = '203'")
            computers = conn.execute("SELECT COUNT(*) FROM rooms WHERE floor = 2 AND is_computer_room = 1").fetchone()[0]
        self.assertIn(f"{rooms - computers - 1} כיתות של שנתון, {computers} חדרי מחשבים, 1 חדרים בלי שנתון",
                      self.text(self.facts("כמה כיתות יש בקומה 2?")[1]))

        text = self.text(self.facts("כמה מזגנים יש?")[1])
        self.assertIn(f"{total} מזגנים", text)
        self.assertIn(f"קומה 2: {rooms} חדרים, {acs} מזגנים", text)
        self.assertIn("אין במסד חדרים בקומה 9", self.text(self.facts("כמה חדרים יש בקומה 9?")[1]))

    def test_count_words_only_when_counting(self):
        for question, expected in (("מה מספר המזגנים בקומה 2?", True), ("כמה חדרים יש?", True),
                                   ("כמה עלו התיקונים בקומה 2 החודש?", False), ("יש תקלות בחדר 203?", False)):
            self.assertEqual("inventory" in self.facts(question)[0].topics, expected, question)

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


class FakeOpenAI:
    """מחליף את הבקשה לשרת. שומר מה נשלח, ומחזיר תשובה קבועה או שגיאה."""

    def __init__(self, reply="בחדר 203 היה חם כי המזגן כבה (חדר 203, אתמול).", error=None):
        self.reply, self.error, self.calls = reply, error, []

    def __call__(self, method, url, body=None, timeout=None):
        self.calls.append({"method": method, "url": url, "body": body})
        if self.error:
            raise AssistantUnavailable(self.error)
        if url.endswith("/embeddings"):
            return {"data": [{"index": i, "embedding": self.embedding(t)} for i, t in enumerate(body["input"])]}
        if method == "GET":
            return {"id": "x"}
        return {"choices": [{"message": {"content": self.reply}}]}


    @staticmethod
    def embedding(text):
        """embedding מזויף: מונה מילים. טקסטים עם מילים משותפות יוצאים קרובים."""
        vector = [0.0] * 4096
        for word in assistant_docs._words(text):
            vector[zlib.crc32(word.encode()) % 4096] += 1
        return vector

    def chats(self):
        return [c for c in self.calls if c["url"].endswith("/chat/completions")]


class TestAnswers(AssistantBase):
    def with_key(self, fake):
        os.environ["OPENAI_API_KEY"] = "test-key"
        return mock.patch.object(assistant, "_http_json", fake)

    def test_answer_from_the_data(self):
        self.fault("203-A", "2026-12-16T08:00:00")
        fake = FakeOpenAI()
        with self.with_key(fake):
            result = self.ask("יש תקלות בחדר 203?",
                              history=[{"role": "user", "text": "שלום"}, {"role": "assistant", "text": "היי!"}])
        self.assertEqual(result["mode"], "ai")
        self.assertEqual(result["answer"], fake.reply)
        self.assertTrue(any(s["kind"] == "fault" and s["room"] == "203" for s in result["sources"]))

        body = fake.calls[-1]["body"]
        self.assertIn(NOT_FOUND, body["messages"][0]["content"])
        last = body["messages"][-1]["content"]
        self.assertIn("נתונים מהמסד", last)
        self.assertIn("לא מקרר", last)
        self.assertNotIn("[1]", last)            # בלי מספור פנימי שהמודל עלול לצטט
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user", "assistant", "user"])
        self.assertNotIn("test-key", str(body))  # המפתח רק בכותרת, לא בגוף ולא בכתובת
        self.assertNotIn("test-key", fake.calls[-1]["url"])

    def test_no_data_does_not_ask_for_an_answer(self):
        fake = FakeOpenAI()
        with self.with_key(fake):
            result = self.ask("מי ניצח במשחק אתמול?")
        self.assertEqual((result["answer"], result["mode"], result["sources"]), (NOT_FOUND, "no_data", []))
        self.assertEqual(fake.chats(), [])

    def test_model_says_not_found(self):
        fake = FakeOpenAI(reply=NOT_FOUND + ".")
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
        with self.with_key(FakeOpenAI(error="offline")):
            result = self.ask("יש תקלות בחדר 203?")
            st = assistant.status()
        self.assertEqual((result["mode"], result["reason"]), ("offline", "offline"))
        self.assertEqual((st["available"], st["reason"]), (False, "offline"))
        self.assertIn("אין חיבור", st["message"])

    def test_key_is_sent_only_in_the_header(self):
        os.environ["OPENAI_API_KEY"] = "test-key"
        reply = mock.MagicMock()
        reply.__enter__.return_value.read.return_value = b'{"id": "x"}'
        with mock.patch("urllib.request.urlopen", return_value=reply) as urlopen:
            self.assertTrue(assistant.status()["available"])
        req = urlopen.call_args[0][0]
        self.assertEqual(req.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(req.full_url, "https://api.openai.com/v1/models/gpt-4o-mini")

    def test_openai_errors_have_a_clear_reason(self):
        os.environ["OPENAI_API_KEY"] = "test-key"
        for code, error, reason in ((401, "invalid_api_key", "bad_key"), (429, "insufficient_quota", "no_credit"),
                                    (429, "billing_not_active", "no_credit"), (429, "rate_limit_exceeded", "busy"), (404, "model_not_found", "bad_model"),
                                    (403, "model_not_found", "bad_model"), (500, "", "busy"), (400, "", "error")):
            http_error = urllib.error.HTTPError("https://x", code, "", {}, io.BytesIO(error.encode()))
            with self.subTest(code=code, error=error), mock.patch("urllib.request.urlopen", side_effect=http_error):
                result = self.ask("יש תקלות בחדר 203?")
                self.assertEqual((result["mode"], result["reason"]), ("offline", reason))
                self.assertIn(assistant.REASON_MESSAGES[reason], result["answer"])

    def test_connection_lost_while_reading_the_error(self):
        os.environ["OPENAI_API_KEY"] = "test-key"
        http_error = urllib.error.HTTPError("https://x", 500, "", {}, io.BytesIO())
        with mock.patch.object(http_error, "read", side_effect=TimeoutError), \
                mock.patch("urllib.request.urlopen", side_effect=http_error):
            self.assertEqual(self.ask("יש תקלות בחדר 203?")["reason"], "busy")

    def test_no_credit_stays_until_a_question_succeeds(self):
        with self.with_key(FakeOpenAI(error="no_credit")):
            self.ask("יש תקלות בחדר 203?")
        assistant._status_cache["checked"] -= assistant.STATUS_CACHE_SECONDS + 1
        with self.with_key(FakeOpenAI()):
            self.assertEqual(assistant.status()["reason"], "no_credit")
            self.assertEqual(self.ask("יש תקלות בחדר 203?")["mode"], "ai")
            self.assertTrue(assistant.status()["available"])

    def test_status_is_checked_at_most_once_a_minute(self):
        fake = FakeOpenAI()
        with self.with_key(fake):
            self.assertTrue(assistant.status()["available"])
            self.assertTrue(assistant.status()["available"])
        self.assertEqual(len(fake.calls), 1)

    def test_key_from_env_file(self):
        env_file = Path(self.tmp) / ".env"
        env_file.write_text("# הערה\nOPENAI_API_KEY = \"from-file\"\n", encoding="utf-8")
        with mock.patch.object(assistant, "ENV_FILE", env_file):
            self.assertEqual(assistant.api_key(), "from-file")
            os.environ["OPENAI_API_KEY"] = "from-env"
            self.assertEqual(assistant.api_key(), "from-env")   # משתנה סביבה קודם לקובץ

    def test_question_must_be_reasonable(self):
        for bad in ("", "   ", "א" * 401):
            with self.assertRaises(assistant.QuestionError):
                self.ask(bad)


class TestSpec(AssistantBase):
    """האפיון: חלוקה לצ'אנקים עם חפיפה, אינדקס וחיפוש."""

    def with_key(self, fake):
        os.environ["OPENAI_API_KEY"] = "test-key"
        return mock.patch.object(assistant, "_http_json", fake)

    def test_chunks_overlap_and_nothing_is_lost(self):
        text = "\n".join(f"משפט מספר {i} על המזגנים בחדר." for i in range(200))
        pieces = assistant_docs.split_text(text, size=300, overlap=60)
        self.assertGreater(len(pieces), 10)
        position = 0
        for before, after in zip(pieces, pieces[1:], strict=False):
            self.assertLessEqual(len(before), 300)
            shared = max(n for n in range(61) if before.endswith(after[:n]))
            self.assertGreater(shared, 20)
            start = text.index(before, max(position - 60, 0))
            self.assertLessEqual(text.index(after, start + 1), start + len(before))   # אין רווח בין הקטעים
            position = start + len(before)
        self.assertTrue(text.endswith(pieces[-1]))

    def test_short_or_unbroken_text(self):
        self.assertEqual(assistant_docs.split_text("סעיף קצר"), ["סעיף קצר"])
        pieces = assistant_docs.split_text("א" * 2000, size=800, overlap=150)   # בלי רווחים: לא נתקע
        self.assertEqual([len(p) for p in pieces], [800, 800, 700])

    def test_sections_of_the_real_spec(self):
        chunks = assistant_docs.load_chunks()
        self.assertTrue(all(0 < len(c.text) <= assistant_docs.CHUNK_SIZE for c in chunks))
        permissions = [c for c in chunks if c.title.startswith("6.4 הרשאות")]
        self.assertEqual([c.section.startswith(assistant_docs.UPDATED_LABEL) for c in permissions], [False, True])
        self.assertIn("יכול לעשות:", permissions[0].text)               # שורה בטבלה עם שם העמודה
        self.assertFalse([c for c in chunks if "שאלות פתוחות" in c.section])

    def test_general_question_uses_the_spec(self):
        fake = FakeOpenAI(reply="לפי האפיון, אין מצלמות (אפיון, סעיף 6.6).")
        with self.with_key(fake):
            result = self.ask("האם יש מצלמות? פרטיות, חיישני הנוכחות")
        self.assertEqual(result["mode"], "ai")
        self.assertTrue(any(s["kind"] == "spec" for s in result["sources"]))
        sent = fake.chats()[0]["body"]["messages"][-1]["content"]
        self.assertIn("קטעים מהאפיון:", sent)
        self.assertIn("אין מצלמות", sent)
        self.assertIn("שעת הסגירה (כיבוי לילה, BR-12): 22:00", sent)      # הערך שבתוקף, מהמסד

    def test_citations_are_removed_from_the_answer(self):
        reply = "היא רואה תקלות (קריאה בלבד) (אפיון, סעיף 6.4).\nמזגן 412-A (בקומה 4) מקולקל (נתונים מהמסד)."
        with self.with_key(FakeOpenAI(reply=reply)):
            self.assertEqual(self.ask("מה המטרה של פרטיות, מצלמות, חיישני הנוכחות?")["answer"],
                             "היא רואה תקלות.\nמזגן 412-A (בקומה 4) מקולקל.")

    def test_question_about_a_place_or_a_count_stays_in_the_database(self):
        fake = FakeOpenAI()
        with self.with_key(fake):
            for question in ("יש תקלות בחדר 203?", "כמה חדרים יש בסמינר?", "איזה מזגן הכי בעייתי?"):
                self.assertFalse([f for f in self.facts(question)[1] if f.source["kind"] == "spec"], question)
        self.assertEqual(fake.calls, [])

    def test_index_is_built_once_and_again_when_the_model_changes(self):
        fake = FakeOpenAI()

        def embedded():
            """כמה טקסטים נשלחו מאז הפעם הקודמת."""
            count = sum(len(c["body"]["input"]) for c in fake.calls)
            fake.calls.clear()
            return count

        with self.with_key(fake):
            self.facts("מה המטרה של פרטיות?")
            self.assertGreater(embedded(), 50)
            assistant_docs._loaded.clear()                               # כמו הפעלה מחדש של השרת: נקרא מהקובץ
            self.facts("מה המטרה של פרטיות?")
            self.assertEqual(embedded(), 1)
            assistant_docs.INDEX_FILE.write_text("{קובץ פגום", encoding="utf-8")
            assistant_docs._loaded.clear()
            self.facts("מה המטרה של פרטיות?")
            self.assertGreater(embedded(), 50)
            os.environ["AKLIMA_OPENAI_EMBED_MODEL"] = "other-model"
            self.facts("מה המטרה של פרטיות?")
            self.assertGreater(embedded(), 50)

    def test_without_ai_searches_by_words(self):
        result = self.ask("האם יש מצלמות? פרטיות, חיישני הנוכחות")
        self.assertEqual((result["mode"], result["reason"]), ("offline", "no_key"))
        self.assertIn("אין מצלמות", result["answer"])
        self.assertNotIn("BR-01", result["answer"])                      # רשימת הכללים מיועדת רק למודל

    def test_many_faults_do_not_push_the_spec_out(self):
        for ac in ("101-A", "102-A", "103-A", "104-A", "105-A", "106-A", "107-A", "108-A", "109-A", "110-A"):
            self.fault(ac, "2026-12-16T08:00:00")
        question = "איך עובד זיהוי אוטומטי של תקלה, חשד ואישור?"
        self.assertIn("אפיון", " ".join(s["label"] for s in self.ask(question)["sources"]))
        # ה-embedding המזויף (ספירת מילים) נותן ציונים נמוכים יותר מהאמיתי
        with mock.patch.object(assistant_docs, "MIN_SIMILARITY", 0.1), \
                self.with_key(FakeOpenAI(reply="לפי האפיון, סעיף 4.2")):
            self.assertTrue([s for s in self.ask(question)["sources"] if s["kind"] == "spec"])

    def test_missing_spec_file_does_not_break_mizi(self):
        with mock.patch.object(assistant_docs, "SPEC_FILE", Path(self.tmp) / "missing.docx"), \
                self.assertLogs("aklima.assistant", "WARNING"):
            self.assertEqual(self.ask("מה המטרה של פרטיות?")["answer"], NOT_FOUND)


class TestHistory(AssistantBase):
    def understand(self, *questions):
        history = [{"role": "user", "text": q} for q in questions[:-1]]
        with connect(self.path) as conn:
            return assistant._understand(conn, questions[-1], history, NOW)[0]

    def test_chain_of_follow_ups_keeps_the_topic(self):
        q = self.understand("כמה מזגנים יש בקומה 1?", "ומה בקומה 2?", "ובקומה 3?")
        self.assertEqual((q.topics, q.floors), ({"inventory"}, [3]))

    def test_follow_up_keeps_the_place_and_the_time(self):
        q = self.understand("יש תקלות בחדר 203 החודש?", "וכמה עלו התיקונים?")
        self.assertEqual((q.rooms, q.period_label), (["203"], "החודש"))
        self.assertIn("costs", q.topics)
        self.assertEqual(self.understand("יש תקלות בחדר 203?", "כמה עלו התיקונים שם?").rooms, ["203"])

    def test_whole_building_drops_the_place(self):
        q = self.understand("כמה מזגנים יש בקומה 1?", "ובכל הסמינר?")
        self.assertEqual((q.topics, q.has_place), ({"inventory"}, False))
        self.assertFalse(self.understand("כמה מזגנים יש בקומה 2?", "וכמה מזגנים יש בסך הכול?").has_place)

    def test_this_month_is_not_a_follow_up(self):
        self.assertFalse(self.understand("יש תקלות בחדר 203?", "כמה עלו התיקונים בחודש הזה?").has_place)
        self.assertEqual(self.understand("יש תקלות בחדר 203?", "כמה עלו התיקונים בחדר הזה?").rooms, ["203"])

    def test_independent_question_starts_a_new_subject(self):
        q = self.understand("יש תקלות בחדר 203?", "מה מותר למזכירה לעשות?")
        self.assertEqual((q.topics, q.has_place), (set(), False))
        q = self.understand("יש תקלות בחדר 203?", "כמה עלו התיקונים בקומה 2?")
        self.assertEqual((q.rooms, q.floors), ([], [2]))

    def test_new_subject_that_starts_like_a_follow_up_searches_the_spec(self):
        q = self.understand("למה בחדר 203 היה חם אתמול?", "ומה מותר למזכירה לעשות?")
        self.assertTrue(assistant._is_general(q))
        self.assertEqual(q.search_text, "ומה מותר למזכירה לעשות?")
        self.assertFalse(assistant._is_general(self.understand("יש תקלות בחדר 203?", "ומה עם 204?")))

    def test_follow_up_searches_the_spec_with_the_previous_question(self):
        q = self.understand("מה מותר למזכירה לעשות?", "ולהנהלה?")
        self.assertEqual(q.search_text, "מה מותר למזכירה לעשות?\nולהנהלה?")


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
