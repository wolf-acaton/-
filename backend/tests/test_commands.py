import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.device_auth import DeviceClient as TestClient

import commands
from commands import CommandError, send_command
from db.database import connect
from db.seed import seed
from tests.clock import use_system_clock

ON_AMPS = 9.8
OFF_AMPS = 0.05


def reading(room_id, timestamp, a_amps, b_temp=27.0, room_temp=27.0, presence=True):
    return {
        "room_id": room_id,
        "timestamp": timestamp,
        "presence": presence,
        "room_temp": room_temp,
        "acs": [
            {"ac_id": f"{room_id}-A", "temp_near_ac": 18.0 if a_amps > 1 else room_temp,
             "current_amps": a_amps},
            {"ac_id": f"{room_id}-B", "temp_near_ac": b_temp},
        ],
    }


class TestCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date="2026-12-17")
        self.addCleanup(use_system_clock(self.path, default="2026-12-17T23:59:00"))  # tests/clock.py
        self.old_db = os.environ.get("AKLIMA_DB")
        os.environ["AKLIMA_DB"] = str(self.path)
        # הבדיקות כאן על שליחת פקודות, לא על הקירור מראש (#20): בנתוני הדמה יש שיעור בחדר 101
        # ב-08:50–09:35, ובלי זה BR-03 מדליק מזגן בקריאה של 09:00 ומוסיף פקודה שהבדיקות לא מצפות לה.
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code IN ('BR-01', 'BR-02', 'BR-03')")
        self.sent = []
        self.old_transmit = commands.transmit
        self.urls = []
        commands.transmit = lambda payload, url: self.urls.append(url) or self.sent.append(payload) or True
        # הכלל של #20 (BR-03) מדליק מזגן בשיעור כשבחדר מעל 24°, וקריאת הפתיחה כאן היא 27° בזמן שיעור.
        # הבדיקות כאן סופרות פקודות, אז מכבים אותו כדי שלא תצא פקודה נוספת שאינה חלק מהבדיקה.
        with connect(self.path) as conn:
            conn.execute("UPDATE rules SET is_active = 0 WHERE code = 'BR-03'")
        from main import app
        self.client = TestClient(app)
        self.send_reading("101", "2026-12-17T09:00:00", OFF_AMPS)

    def tearDown(self):
        commands.transmit = self.old_transmit
        if self.old_db is None:
            os.environ.pop("AKLIMA_DB", None)
        else:
            os.environ["AKLIMA_DB"] = self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def send_reading(self, *args, **kwargs):
        res = self.client.post("/api/sensors/readings", json=reading(*args, **kwargs))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def command(self, ac_id, action, **kwargs):
        with connect(self.path) as conn:
            return send_command(conn, ac_id, action, "בדיקה", "auto", **kwargs)

    def rows(self, sql, *params):
        with connect(self.path) as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def status_of(self, command_id):
        return self.rows("SELECT status, attempts FROM commands WHERE id = ?", command_id)[0]

    def test_command_goes_to_the_hardware_and_the_log(self):
        result = self.command("101-A", "on")
        self.assertEqual(result["channel"], "ir")
        self.assertEqual(self.sent, [{"ac_id": "101-A", "action": "on"}])
        log = self.rows("SELECT action, source FROM decisions WHERE ac_id = '101-A'")
        self.assertEqual(log, [{"action": "on", "source": "auto"}])

    def test_successful_command_is_verified(self):
        result = self.command("101-A", "on")
        self.send_reading("101", "2026-12-17T09:05:00", ON_AMPS)
        self.assertEqual(self.status_of(result["command_id"]), {"status": "verified", "attempts": 1})
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.rows("SELECT * FROM alerts"), [])

    def test_failed_command_is_resent_then_alerts(self):
        result = self.command("101-A", "on")
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS)
        self.assertEqual(self.status_of(result["command_id"]), {"status": "pending", "attempts": 2})
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.rows("SELECT * FROM alerts"), [])

        self.send_reading("101", "2026-12-17T09:10:00", OFF_AMPS)
        self.assertEqual(self.status_of(result["command_id"])["status"], "failed")
        # המזגן לא הגיב לשתי פקודות, והזרם והטמפרטורה מסכימים: נפתח חשד לתקלה (#32),
        # וההתראה על החשד מחליפה את ההתראה "פקודה לא בוצעה"
        # (בלי תזכורות #42: הן לפי שעון השרת, והתאריך בטסט כבר עבר)
        alerts = self.rows("SELECT type, ac_id, recipient_role FROM alerts WHERE type != 'fault_reminder' "
                           "ORDER BY recipient_role")
        self.assertEqual(alerts, [{"type": "fault_suspect", "ac_id": "101-A", "recipient_role": "caretaker"},
                                  {"type": "fault_suspect", "ac_id": "101-A", "recipient_role": "secretary"}])
        faults = self.rows("SELECT ac_id, source, status FROM faults")
        self.assertEqual(faults, [{"ac_id": "101-A", "source": "auto", "status": "suspect"}])
        self.assertEqual(len([p for p in self.sent if p["ac_id"] == "101-A"]), 2)
        # ברגע החשד המזגן השני בחדר מופעל (#33)
        self.assertEqual([(p["ac_id"], p["action"]) for p in self.sent if p["ac_id"] != "101-A"], [("101-B", "on")])
        ac = self.rows("SELECT is_on FROM acs WHERE id = '101-A'")[0]
        self.assertEqual(ac["is_on"], 0)

    def test_resend_that_works_is_verified_without_alert(self):
        result = self.command("101-A", "on")
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS)
        self.send_reading("101", "2026-12-17T09:10:00", ON_AMPS)
        self.assertEqual(self.status_of(result["command_id"]), {"status": "verified", "attempts": 2})
        self.assertEqual(self.rows("SELECT * FROM alerts"), [])

    def test_remote_change_is_logged_without_alert(self):
        self.send_reading("101", "2026-12-17T09:05:00", ON_AMPS)
        self.assertEqual(self.rows("SELECT * FROM decisions WHERE ac_id = '101-A'"), [])
        res = self.send_reading("101", "2026-12-17T09:10:00", ON_AMPS)
        self.assertEqual(res["remote_changes"], [["101-A", "on"]])
        log = self.rows("SELECT action, source, reason FROM decisions WHERE ac_id = '101-A'")
        self.assertEqual(log, [{"action": "on", "source": "remote", "reason": "שינוי בשלט בכיתה"}])
        self.assertEqual(self.rows("SELECT * FROM alerts"), [])
        self.assertEqual(self.sent, [])

    def test_remote_off_after_command_is_not_a_failure(self):
        result = self.command("101-A", "on")
        self.send_reading("101", "2026-12-17T09:05:00", ON_AMPS)
        self.send_reading("101", "2026-12-17T09:10:00", OFF_AMPS)
        self.send_reading("101", "2026-12-17T09:15:00", OFF_AMPS)
        self.assertEqual(self.status_of(result["command_id"])["status"], "verified")
        last = self.rows("SELECT action, source FROM decisions WHERE ac_id = '101-A' ORDER BY id DESC")[0]
        self.assertEqual(last, {"action": "off", "source": "remote"})
        self.assertEqual(self.rows("SELECT * FROM alerts"), [])
        self.assertEqual(len(self.sent), 1)

    def test_relay_only_for_acs_with_a_relay(self):
        result = self.command("101-A", "relay_off")
        self.assertEqual(result["channel"], "relay")
        self.assertEqual(self.sent[-1], {"ac_id": "101-A", "action": "off", "channel": "relay"})
        with self.assertRaises(CommandError):
            self.command("101-B", "relay_off")

    def test_set_is_sent_without_verification(self):
        result = self.command("101-A", "set", setpoint=24, mode="cool")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(self.sent[-1], {"ac_id": "101-A", "action": "set", "setpoint": 24, "mode": "cool"})

    def test_new_command_replaces_the_pending_one(self):
        first = self.command("101-A", "on")
        second = self.command("101-A", "off")
        self.assertEqual(self.status_of(first["command_id"])["status"], "replaced")
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS)
        self.assertEqual(self.status_of(second["command_id"])["status"], "verified")

    def test_without_board_address_goes_to_the_simulator(self):
        self.command("102-A", "on")
        self.assertEqual(self.urls, [commands.hardware_url()])

    def test_each_room_gets_its_own_board(self):
        msg_101 = reading("101", "2026-12-17T09:05:00", OFF_AMPS)
        msg_101["command_url"] = "http://192.168.1.31:8100"
        msg_102 = reading("102", "2026-12-17T09:05:00", OFF_AMPS)
        msg_102["command_url"] = "http://192.168.1.32:8100/"
        self.client.post("/api/sensors/readings", json=msg_101)
        self.client.post("/api/sensors/readings", json=msg_102)
        self.command("101-A", "on")
        self.command("102-B", "on")
        self.assertEqual(self.urls, ["http://192.168.1.31:8100", "http://192.168.1.32:8100"])

    def test_resend_goes_to_the_same_board(self):
        msg = reading("101", "2026-12-17T09:05:00", OFF_AMPS)
        msg["command_url"] = "http://192.168.1.31:8100"
        self.client.post("/api/sensors/readings", json=msg)
        self.command("101-A", "on")
        self.send_reading("101", "2026-12-17T09:10:00", OFF_AMPS)
        self.assertEqual(self.urls, ["http://192.168.1.31:8100", "http://192.168.1.31:8100"])

    def test_malformed_board_address_is_ignored(self):
        for url in ("http://192.168.1.5:80x", "http://", "https://:8100"):
            msg = reading("101", "2026-12-17T09:05:00", OFF_AMPS)
            msg["command_url"] = url
            self.assertEqual(self.client.post("/api/sensors/readings", json=msg).status_code, 200, url)
        self.command("101-A", "on")
        self.assertEqual(self.urls, [commands.hardware_url()])

    def test_malformed_url_does_not_break_sending(self):
        commands.transmit = self.old_transmit
        self.assertFalse(commands.transmit(commands.RoomPayload("101", ac_id="101-A", action="off"), "http://192.168.1.5:80x"))

    def test_bad_board_address_is_ignored(self):
        msg = reading("101", "2026-12-17T09:05:00", OFF_AMPS)
        msg["command_url"] = "file:///etc/passwd"
        self.client.post("/api/sensors/readings", json=msg)
        self.command("101-A", "on")
        self.assertEqual(self.urls, [commands.hardware_url()])

    # ---------- מדחס שנח (#17, נמצא בבדיקה הכוללת #49) ----------
    # מזגן בלי חיישן זרם, בחדר שכבר קרוב ליעד: המדחס נח, והאוויר לא קר.
    # אי אפשר לדעת אם הפקודה בוצעה, אז לא שולחים שוב ולא מתריעים.

    def test_room_at_target_command_left_unverified(self):
        result = self.command("101-B", "on", setpoint=24)
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS, b_temp=24.1, room_temp=24.3)
        self.assertEqual(self.status_of(result["command_id"]), {"status": "sent", "attempts": 1})
        self.assertEqual(len([p for p in self.sent if p["ac_id"] == "101-B"]), 1)
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE type = 'command_failed'"), [])
        self.assertEqual(self.rows("SELECT is_on FROM acs WHERE id = '101-B'")[0]["is_on"], 1)

    def test_no_false_remote_off_while_compressor_rests(self):
        self.command("101-B", "on", setpoint=24)
        for t in ("09:05", "09:10", "09:15"):
            self.send_reading("101", f"2026-12-17T{t}:00", OFF_AMPS, b_temp=24.1, room_temp=24.3)
        remote = self.rows("SELECT * FROM decisions WHERE ac_id = '101-B' AND source = 'remote'")
        self.assertEqual(remote, [])

    def test_room_far_from_target_still_resends(self):
        result = self.command("101-B", "on", setpoint=24)
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS, b_temp=27.0, room_temp=27.0)
        self.assertEqual(self.status_of(result["command_id"]), {"status": "pending", "attempts": 2})

    def test_cold_air_still_verifies(self):
        result = self.command("101-B", "on", setpoint=24)
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS, b_temp=18.0, room_temp=24.3)
        self.assertEqual(self.status_of(result["command_id"])["status"], "verified")

    def test_ac_with_current_sensor_is_not_guessed(self):
        """101-A יש לו חיישן זרם: זרם של מזגן כבוי = הפקודה לא בוצעה, גם בחדר קר."""
        result = self.command("101-A", "on", setpoint=24)
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS, room_temp=24.3)
        self.assertEqual(self.status_of(result["command_id"]), {"status": "pending", "attempts": 2})

    def test_off_command_is_not_affected(self):
        with connect(self.path) as conn:
            conn.execute("UPDATE acs SET is_on = 1 WHERE id = '101-B'")
        result = self.command("101-B", "off")
        self.send_reading("101", "2026-12-17T09:05:00", OFF_AMPS, b_temp=24.3, room_temp=24.3)
        self.assertEqual(self.status_of(result["command_id"])["status"], "verified")


if __name__ == "__main__":
    unittest.main()
