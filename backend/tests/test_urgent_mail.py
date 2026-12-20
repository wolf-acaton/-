"""מייל על התראה דחופה (אישיו #121).

השליחה מוחלפת בשרת מייל מדומה (FakeSMTP), ורצה מיד ולא ברקע, כך שלא יוצא מייל אמיתי.
"""

import os
import shutil
import smtplib
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from tests.device_auth import DeviceClient as TestClient

import assistant
import mailer
from alerts import URGENT_TYPES, create_alert, is_urgent_type
from db.database import connect
from db.seed import seed

MAIL_ENV = {
    "AKLIMA_MAIL": "on",
    "AKLIMA_SMTP_HOST": "smtp.test",
    "AKLIMA_SMTP_USER": "aklima@test.org",
    "AKLIMA_SMTP_PASSWORD": "secret",
}


class FakeSMTP:
    """שרת מייל מדומה: זוכר לאן התחברו ומה נשלח."""

    connections = []
    sent = []
    fail = None
    refused = set()

    def __init__(self, host, port, timeout=None, context=None):
        if FakeSMTP.fail:
            raise FakeSMTP.fail
        FakeSMTP.connections.append((type(self).__name__, host, port))
        self.tls = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.tls = True

    def login(self, user, password):
        self.user = (user, password)

    def send_message(self, msg):
        if msg["To"] in FakeSMTP.refused:
            raise smtplib.SMTPRecipientsRefused({msg["To"]: (550, b"no such user")})
        FakeSMTP.sent.append(msg)


class FakeSMTPSSL(FakeSMTP):
    pass


class TestUrgentMail(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        FakeSMTP.connections, FakeSMTP.sent, FakeSMTP.fail, FakeSMTP.refused = [], [], None, set()
        patches = [
            mock.patch.dict(os.environ, MAIL_ENV),
            # ה-.env של המפתחת לא משפיע על הבדיקות
            mock.patch.object(assistant, "ENV_FILE", Path(self.tmp) / "no.env"),
            mock.patch.object(mailer.smtplib, "SMTP", FakeSMTP),
            mock.patch.object(mailer.smtplib, "SMTP_SSL", FakeSMTPSSL),
            mock.patch.object(mailer, "_in_background", lambda job: job()),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.set_email("caretaker", "caretaker@school.test")
        self.set_email("secretary_h", "secretary.h@school.test")

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def set_email(self, username, email):
        with connect(self.path) as conn:
            conn.execute("UPDATE users SET email = ? WHERE username = ?", (email, username))

    def alert(self, alert_type, urgent=False, room_id="205", targets=("caretaker", "grade_secretary")):
        with connect(self.path) as conn:
            return create_alert(conn, alert_type, f"הודעה על {alert_type}", set(targets), room_id=room_id,
                                timestamp=datetime.now().isoformat(timespec="seconds"), urgent=urgent)

    def recipients(self):
        return sorted(m["To"] for m in FakeSMTP.sent)

    def test_urgent_alert_mails_every_recipient_with_an_address(self):
        self.alert("fault_suspect")
        self.assertEqual(self.recipients(), ["caretaker@school.test", "secretary.h@school.test"])
        msg = FakeSMTP.sent[0]
        self.assertEqual(msg["From"], "aklima@test.org")
        self.assertIn("205", msg["Subject"])
        self.assertIn("הודעה על fault_suspect", msg.get_content())
        self.assertEqual(FakeSMTP.connections, [("FakeSMTP", "smtp.test", 587)])  # כל המיילים בחיבור אחד

    def test_regular_alert_sends_no_mail(self):
        self.alert("cleaning_due")
        self.assertEqual(FakeSMTP.sent, [])
        self.assertEqual(FakeSMTP.connections, [])

    def test_urgent_flag_makes_any_type_urgent(self):
        self.alert("some_new_type", urgent=True)
        self.assertEqual(len(FakeSMTP.sent), 2)

    def test_only_the_rooms_secretary_gets_mail(self):
        self.set_email("secretary_d", "secretary.d@school.test")
        self.alert("empty_room")
        self.assertNotIn("secretary.d@school.test", self.recipients())

    def test_recipient_without_address_is_skipped(self):
        self.set_email("secretary_h", None)
        self.alert("sensor_fault")
        self.assertEqual(self.recipients(), ["caretaker@school.test"])

    def test_no_addresses_no_connection(self):
        self.set_email("caretaker", None)
        self.set_email("secretary_h", None)
        self.alert("sensor_fault")
        self.assertEqual(FakeSMTP.connections, [])

    def test_without_mail_server_the_alert_is_saved_and_logged(self):
        with mock.patch.dict(os.environ, {"AKLIMA_SMTP_HOST": ""}):
            with self.assertLogs("uvicorn.error", level="WARNING") as logs:
                ids = self.alert("fault_suspect")
        self.assertEqual(len(ids), 2)
        self.assertEqual(FakeSMTP.connections, [])
        self.assertIn("was not sent", logs.output[0])

    def test_mail_server_failure_does_not_break_the_alert(self):
        FakeSMTP.fail = ConnectionRefusedError("no server")
        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            ids = self.alert("fault_suspect")
        self.assertEqual(len(ids), 2)
        self.assertIn("was not sent", logs.output[0])

    def test_refused_address_does_not_stop_the_others(self):
        FakeSMTP.refused = {"caretaker@school.test"}
        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            self.alert("fault_suspect")
        self.assertEqual(self.recipients(), ["secretary.h@school.test"])
        self.assertIn("caretaker@school.test", logs.output[0])

    def test_mail_off_sends_nothing_and_logs_nothing(self):
        with mock.patch.dict(os.environ, {"AKLIMA_MAIL": "off"}):
            self.alert("fault_suspect")
        self.assertEqual(FakeSMTP.connections, [])

    def test_port_465_uses_ssl_from_the_start(self):
        with mock.patch.dict(os.environ, {"AKLIMA_SMTP_PORT": "465"}):
            self.alert("fault_suspect")
        self.assertEqual(FakeSMTP.connections, [("FakeSMTPSSL", "smtp.test", 465)])

    def test_bad_port_falls_back_to_default(self):
        with mock.patch.dict(os.environ, {"AKLIMA_SMTP_PORT": "abc"}):
            with self.assertLogs("uvicorn.error", level="WARNING"):
                self.alert("fault_suspect")
        self.assertEqual(FakeSMTP.connections, [("FakeSMTP", "smtp.test", 587)])


class TestUrgentType(unittest.TestCase):
    def test_urgent_types(self):
        for alert_type in URGENT_TYPES:
            self.assertTrue(is_urgent_type(alert_type))
        self.assertFalse(is_urgent_type("cleaning_due"))
        self.assertTrue(is_urgent_type("cleaning_due", urgent=1))


class TestUrgentTypeInApi(unittest.TestCase):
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

    def test_api_tells_the_screen_which_alerts_are_urgent(self):
        now = datetime.now().isoformat(timespec="seconds")
        with connect(self.path) as conn:
            create_alert(conn, "fault_suspect", "חשד", {"caretaker"}, room_id="205", timestamp=now)
            create_alert(conn, "cleaning_due", "ניקוי", {"caretaker"}, room_id="205", timestamp=now)
        token = self.client.post("/api/login", json={"username": "caretaker", "password": "1234"}).json()["token"]
        alerts = self.client.get("/api/alerts", headers={"Authorization": f"Bearer {token}"}).json()
        by_type = {a["type"]: a for a in alerts}
        self.assertTrue(by_type["fault_suspect"]["is_urgent_type"])
        self.assertFalse(by_type["fault_suspect"]["is_urgent"])  # #46 נשאר כמו שהיה
        self.assertFalse(by_type["cleaning_due"]["is_urgent_type"])


if __name__ == "__main__":
    unittest.main()
