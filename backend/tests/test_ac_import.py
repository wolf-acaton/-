"""בדיקות לכרטיס המזגן ולייבוא מ-Excel (אישיו #34)."""

import io
import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests.device_auth import DeviceClient as TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from ac_import import AGE, COLUMNS, CONTROL, MODEL, POWER, ROOM, TAG, YEAR, ImportFailed, import_acs
from db.database import connect
from db.seed import seed
from decision_log import record_decision
from faults import apply_action, create_fault
from samples.make_acs_sample import SAMPLE_FILE

# חדר 101 של שנתון ד׳ (secretary_d), חדר 201 של שנתון ה׳ (secretary_h)
ROW = dict(zip(COLUMNS, ("AC-101-1", 101, "קיר חלונות", "אלקטרה", "X1", 2024, 5.2, "חדש", "שלט וממסר")))


def row(**changes):
    """שורה תקינה, עם שינויים לפי שם הקבוע: row(tag="AC-101-2", age="ישן")."""
    names = {"tag": TAG, "room": ROOM, "model": MODEL, "year": YEAR, "power": POWER, "age": AGE, "control": CONTROL}
    return {**ROW, **{names[k]: v for k, v in changes.items()}}


def excel(*rows, columns=COLUMNS):
    book = Workbook()
    book.active.append(columns)
    for r in rows:
        book.active.append([r[c] for c in columns])
    file = io.BytesIO()
    book.save(file)
    file.seek(0)
    return file


class AcTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo")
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

    def empty_acs(self):
        with connect() as conn:
            conn.execute("DELETE FROM acs")

    def run_import(self, file):
        with connect() as conn:
            return import_acs(conn, file)

    def acs(self):
        with connect() as conn:
            return {r["tag"]: dict(r) for r in conn.execute("SELECT * FROM acs ORDER BY id")}

    def headers(self, username):
        res = self.client.post("/api/login", json={"username": username, "password": "1234"})
        return {"Authorization": f"Bearer {res.json()['token']}"}

    def get(self, username, path):
        return self.client.get(path, headers=self.headers(username))

    def upload(self, username, file):
        return self.client.post("/api/acs/import", files={"file": ("acs.xlsx", file)},
                                headers=self.headers(username))


class TestImport(AcTestCase):
    def errors(self, *rows):
        """מייבאת, מוודאת ששום דבר לא השתנה, ומחזירה [(שורה, הודעה)]."""
        before = self.acs()
        with self.assertRaises(ImportFailed) as caught:
            self.run_import(excel(*rows))
        self.assertEqual(self.acs(), before)
        return [(e["row"], e["message"]) for e in caught.exception.errors]

    def test_sample_creates_a_card_for_every_ac(self):
        demo = self.acs()
        self.empty_acs()
        summary = self.run_import(SAMPLE_FILE)
        self.assertEqual(summary, {"created": len(demo), "updated": 0, "missing": []})

        # אותם מזגנים כמו בנתוני הדמה, כולל המספר הפנימי והראשי. השעות נספרות מיום הייבוא
        imported = self.acs()
        for tag, ac in demo.items():
            expected = {**ac, "work_hours": 0, "hours_since_cleaning": 0, "added_at": imported[tag]["added_at"]}
            self.assertEqual(imported[tag], expected)
            self.assertTrue(imported[tag]["added_at"].startswith(date.today().isoformat()))

        # כל תג מחזיר את הכרטיס הנכון
        headers = self.headers("caretaker")
        for tag, ac in imported.items():
            card = self.client.get(f"/api/acs/{tag}", headers=headers).json()
            self.assertEqual((card["tag"], card["id"], card["room_id"]), (tag, ac["id"], ac["room_id"]))

    def test_sample_file_matches_the_demo_data(self):
        sheet = load_workbook(SAMPLE_FILE).active
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0], COLUMNS)
        self.assertEqual({r[0] for r in rows[1:]}, set(self.acs()))

    def test_existing_ac_updates_only_the_file_details(self):
        with connect() as conn:
            conn.execute("UPDATE acs SET work_hours = 50, status = 'faulty', added_at = '2025-01-01T08:00:00' "
                         "WHERE tag = 'AC-101-1'")
        before = self.acs()["AC-101-1"]
        summary = self.run_import(excel(row(model="דגם חדש", year=None, age="ישן", control="שלט")))
        self.assertEqual((summary["created"], summary["updated"]), (0, 1))
        self.assertEqual(len(summary["missing"]), len(self.acs()) - 1)

        after = self.acs()["AC-101-1"]
        self.assertEqual(after["model"], "דגם חדש")
        self.assertEqual((after["is_new"], after["control_method"]), (0, "ir"))
        self.assertEqual((after["can_remote_power"], after["has_current_sensor"]), (0, 0))
        for same in ("id", "year", "work_hours", "status", "is_main", "added_at"):
            self.assertEqual(after[same], before[same], same)

    def test_main_ac_of_a_new_room(self):
        self.empty_acs()
        self.run_import(excel(
            row(tag="AC-101-1", age="ישן"), row(tag="AC-101-2", age="חדש"),                       # החדש
            row(tag="AC-102-1", room=102, year=2020), row(tag="AC-102-2", room=102, year=2023),   # השנה
            row(tag="AC-103-1", room=103), row(tag="AC-103-2", room=103)))                        # המספר בתג
        mains = [tag for tag, ac in self.acs().items() if ac["is_main"]]
        self.assertEqual(mains, ["AC-101-2", "AC-102-2", "AC-103-1"])

        self.run_import(excel(row(tag="AC-103-3", room=103, year=2026)))
        self.assertEqual(self.acs()["AC-103-3"]["is_main"], 0)  # לחדר כבר יש ראשי

    def test_one_bad_row_and_nothing_is_saved(self):
        self.empty_acs()
        errors = self.errors(row(), row(tag="AC-102-1", room=102, year="אתמול"))
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0][0], 3)  # שורה 1 היא הכותרות
        self.assertIn("אתמול", errors[0][1])
        self.assertEqual(self.acs(), {})

    def test_every_kind_of_bad_cell(self):
        cases = [
            (row(tag=None), "חסר תג"),
            (row(tag="101-1"), "לא תקין"),
            (row(tag="AC-101-27"), "לא תקין"),
            (row(room=None), "חסר חדר"),
            (row(tag="AC-999-1", room=999), "החדר 999 לא קיים"),
            (row(room=102), "לא מתאים לחדר 102"),
            (row(year=1900), "השנה"),
            (row(year=2020.5), "השנה"),
            (row(power="חזק"), "ההספק"),
            (row(power="nan"), "ההספק"),
            (row(power=-1), "ההספק"),
            (row(age=None), "חדש או ישן"),
            (row(control="אפליקציה"), "שיטת שליטה"),
        ]
        for bad, message in cases:
            with self.subTest(message=message, tag=bad[TAG]):
                errors = self.errors(bad)
                self.assertEqual([r for r, _ in errors], [2])
                self.assertIn(message, errors[0][1])

    def test_all_errors_are_reported_together(self):
        errors = self.errors(row(year="x", power="y"), row(), row(age="?"))
        self.assertEqual([r for r, _ in errors], [2, 2, 3, 4, 4])
        self.assertIn("כבר מופיע בשורה 2", errors[2][1])

    def test_tag_is_read_without_spaces_and_case(self):
        self.empty_acs()
        self.run_import(excel(row(tag=" ac-101-1\u200f", room="101 ")))
        self.assertEqual(list(self.acs()), ["AC-101-1"])

    def test_excel_error_does_not_replace_a_value(self):
        self.assertEqual(self.errors(row(model="#N/A")), [(2, 'בעמודה "דגם" יש שגיאת Excel: #N/A')])

    def test_disconnected_ac_cannot_lose_its_relay(self):
        """אחרי ניתוק של כיבוי הלילה, בלי ממסר בכרטיס אף אחד לא היה מחבר את המזגן בבוקר."""
        with connect() as conn:
            record_decision(conn, "101-A", "relay_off", "כיבוי לילה", "system")
        self.assertIn("מנותק עכשיו", self.errors(row(control="שלט"))[0][1])
        with connect() as conn:
            record_decision(conn, "101-A", "relay_on", "בוקר", "system")
        self.assertEqual(self.run_import(excel(row(control="שלט")))["updated"], 1)

    def test_empty_formatted_rows_are_not_counted(self):
        book = load_workbook(excel(row()))
        book.active.cell(row=6000, column=1).font = Font(bold=True)
        file = io.BytesIO()
        book.save(file)
        self.assertEqual(self.run_import(file)["updated"], 1)

    def test_limits(self):
        with mock.patch("ac_import.MAX_ROWS", 1), self.assertRaises(ImportFailed):
            self.run_import(excel(row(), row(tag="AC-101-2")))
        with mock.patch("ac_import.MAX_UNZIPPED_BYTES", 100), self.assertRaises(ImportFailed) as caught:
            self.run_import(excel(row()))
        self.assertIn("גדול מדי", caught.exception.errors[0]["message"])

    def test_files_that_cannot_be_read(self):
        no_year = [c for c in COLUMNS if c != YEAR]
        for file, message in ((io.BytesIO(b"not excel"), "xlsx"), ("no-such-file.xlsx", "לא נמצא"),
                              (excel(row(), columns=no_year), "חסרות העמודות: שנה"), (excel(), "אין מזגנים")):
            with self.subTest(message=message), self.assertRaises(ImportFailed) as caught:
                self.run_import(file)
            self.assertIn(message, caught.exception.errors[0]["message"])


class TestApi(AcTestCase):
    def test_card_with_history_newest_first(self):
        with connect() as conn:
            admin = conn.execute("SELECT * FROM users WHERE username = 'caretaker'").fetchone()
            first = create_fault(conn, kind="ac", source="auto", ac_id="101-A", description="לא מקרר")["id"]
            apply_action(conn, first, "false_alarm", user=admin)
            second = create_fault(conn, kind="ac", source="auto", ac_id="101-A", description="מרעיש")["id"]
            other = create_fault(conn, kind="ac", source="auto", ac_id="101-B", description="אחר")["id"]
            conn.execute("UPDATE faults SET opened_at = '2026-01-01T08:00:00' WHERE id = ?", (first,))
            for day, cost in (("2026-02-01", 300), ("2026-03-01", 450)):
                conn.execute("INSERT INTO repairs (fault_id, ac_id, work_done, cost, technician, date) "
                             "VALUES (?, '101-A', 'מילוי גז', ?, 'טכנאי', ?)", (first, cost, day))
                conn.execute("INSERT INTO cleanings (ac_id, date, work_hours_at_cleaning, recorded_by) "
                             "VALUES ('101-A', ?, 100, ?)", (day, admin["id"]))
            conn.execute("UPDATE acs SET work_hours = 120.5 WHERE id = '101-A'")

        res = self.get("caretaker", "/api/acs/ac-101-1")  # גם באותיות קטנות
        self.assertEqual(res.status_code, 200, res.text)
        card = res.json()
        self.assertEqual((card["tag"], card["room_id"], card["is_main"]), ("AC-101-1", "101", True))
        self.assertEqual((card["status"], card["work_hours"]), ("suspect", 120.5))
        self.assertEqual([f["id"] for f in card["faults"]], [second, first])
        self.assertNotIn(other, [f["id"] for f in card["faults"]])
        self.assertEqual([h["to_status"] for h in card["faults"][1]["history"]], ["closed", "suspect"])
        self.assertEqual([r["cost"] for r in card["repairs"]], [450, 300])
        self.assertEqual([c["date"] for c in card["cleanings"]], ["2026-03-01", "2026-02-01"])
        self.assertEqual(card["cleanings"][0]["recorded_by"], admin["name"])
        self.assertEqual(card["last_cleaning"], "2026-03-01")

    def test_card_permissions(self):
        for username, status in (("caretaker", 200), ("management", 200), ("secretary_d", 200), ("secretary_h", 403)):
            self.assertEqual(self.get(username, "/api/acs/AC-101-1").status_code, status, username)
        self.assertEqual(self.get("caretaker", "/api/acs/AC-999-1").status_code, 404)
        self.assertEqual(self.client.get("/api/acs/AC-101-1").status_code, 401)

    def test_list_shows_only_visible_acs(self):
        everything = self.get("management", "/api/acs").json()
        self.assertEqual(len(everything), len(self.acs()))
        self.assertEqual(everything[0], {"id": "101-A", "tag": "AC-101-1", "room_id": "101", "floor": 1,
                                         "is_main": True, "status": "ok"})
        mine = self.get("secretary_d", "/api/acs").json()
        self.assertEqual({ac["floor"] for ac in mine}, {1})
        self.assertEqual(len(mine), 20)
        self.assertEqual(self.client.get("/api/acs").status_code, 401)

    def test_upload(self):
        self.empty_acs()
        res = self.upload("caretaker", SAMPLE_FILE.read_bytes())
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"created": 76, "updated": 0, "missing": []})

    def test_upload_with_errors(self):
        before = self.acs()
        res = self.upload("caretaker", excel(row(model="אחר"), row(tag="AC-102-1", room=102, age="?")))
        self.assertEqual(res.status_code, 400)
        self.assertEqual([e["row"] for e in res.json()["errors"]], [3])
        self.assertEqual(self.acs(), before)

    def test_upload_of_a_big_or_missing_file(self):
        with mock.patch("api.acs.MAX_FILE_BYTES", 100):
            self.assertEqual(self.upload("caretaker", excel(row())).status_code, 413)
        res = self.client.post("/api/acs/import", data={"file": "text"}, headers=self.headers("caretaker"))
        self.assertEqual(res.status_code, 422)

    def test_only_the_caretaker_imports(self):
        before = self.acs()
        for username in ("secretary_d", "management"):
            self.assertEqual(self.upload(username, excel(row(model="אחר"))).status_code, 403, username)
        res = self.client.post("/api/acs/import", files={"file": ("acs.xlsx", excel(row()))})
        self.assertEqual(res.status_code, 401)
        self.assertEqual(self.acs(), before)


if __name__ == "__main__":
    unittest.main()
