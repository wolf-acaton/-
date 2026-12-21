"""כל הגיליונות של מערכת השעות: קודש (לפי צלצולים), שופרא, תפוסה כללית וסדר העדיפות. בלי רשת."""

import json
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from bells import REGULAR, WINTER, is_winter
from db.database import connect
from db.seed import seed
from sheet_parsers import (class_key, computer_tab_title, parse_computer_grid, parse_kodesh, parse_rooms_grid,
                           parse_shufra, room_id, tab_for_day)
from timetable import TimetableUnavailable, sync_timetable
from timetable_sheets import all_sheets_source, combine

SUNDAY = date(2026, 12, 20)    # ראשון י טבת תשפ"ז
SATURDAY = date(2026, 12, 26)

ROOMS_GRID = [
    ["", "108", "109", "מעבר", "קראוון 150"],
    ["", "ד/12", "ד/11", "", "הקבצה גדולה"],
    ["1", "ד12", "ד11", "", "אנגלית"],
    ["2", "ד12", "", "", "אנגלית"],
    ["3", "", "שיפוצים", "", ""],
    ["15:00", "", "", "", ""],
    ["17:00", "השתלמויות", "", "", ""],
    ["18:00", "השתלמויות", "", "", ""],
    ["", "בתאום מראש בלבד!!!"],
    ["", "אולם חצר", "ספריה"],
    ["1", "", "ספריה"],
    ["", "407"],
    ["", "חדרי סימולציות"],
    ["1", "חדרי סימולציות - בתאום עם המורה בלבד"],
    ["", "206", "302ד"],
    ["0", "ה/1", "ו'3"],
    ["1", "ה1", ""],
]

KODESH_YB = [
    ["מערכת שעות יומית - שכבת י\"ב", "", ""],
    ["שעה", "יב 11", "יב 12"],
    ["1", "כהן רחל", "לוי לאה"],
    ["2", "", "לוי לאה"],
    ["6", "כהן רחל", ""],
]

SHUFRA = [
    ["ימי הקורסים"],
    ["ראשון", "", "", "שני", "", ""],
    ["קורס", "שעה", "", "קורס", "שעה", "חדר"],
    ["תכנות שנה א", "16:30-22:30", "מחשבים אגוז+401", "תובנות", "19:15-22:15", "415"],
    ["פאנות", "17:30-21:30", "", "", "", ""],
    ["שימור מקצועי", "", "", "", "", ""],
]


class ParsersTest(unittest.TestCase):
    def test_room_and_class_cells(self):
        self.assertEqual(room_id("302ד"), "302")
        self.assertEqual(room_id("קראוון 150"), "150")
        self.assertEqual(room_id("אננס 412"), "412")
        self.assertIsNone(room_id("מעבר"))
        self.assertEqual(class_key("ד/12"), "ד12")
        self.assertEqual(class_key("ו'3"), "ו3")
        self.assertIsNone(class_key("הקבצה גדולה"))

    def test_rooms_grid(self):
        lessons, classes = parse_rooms_grid(ROOMS_GRID)
        self.assertEqual(classes, {"ד12": "108", "ד11": "109", "ה1": "206", "ו3": "302"})
        by = {(x["room"], x["start"]): x for x in lessons}
        self.assertEqual(by[("108", "08:30")]["end"], "10:10")      # שיעורים 1-2 רצופים מתאחדים
        self.assertEqual(by[("108", "17:00")]["end"], "19:00")      # השתלמויות 17:00-19:00
        self.assertEqual(by[("150", "08:30")]["end"], "10:10")
        self.assertNotIn(("109", "10:10"), by)                      # "שיפוצים" = לא בשימוש
        self.assertIn(("206", "08:30"), by)                         # הקומה השנייה, שורת "0" היא שורת הכיתות
        self.assertNotIn(("109", "08:30"), [(k[0], k[1]) for k, v in by.items() if v["subject"] == "ספריה"])
        self.assertNotIn("407", [x["room"] for x in lessons])          # הערה בתוך הטבלה, לא שיעור

    def test_kodesh_uses_bells_and_class_rooms(self):
        lessons = parse_kodesh(KODESH_YB, {"ד11": "109", "ד12": "108"})
        got = sorted((x["room"], x["start"], x["end"]) for x in lessons)
        self.assertEqual(got, [("108", "08:30", "09:10"), ("108", "09:25", "10:10"),
                               ("109", "08:30", "09:10"), ("109", "12:45", "13:25")])
        winter = parse_kodesh(KODESH_YB, {"ד11": "109", "ד12": "108"}, winter=True)
        self.assertIn(("109", "12:50", "13:35"), [(x["room"], x["start"], x["end"]) for x in winter])

    def test_kodesh_class_without_room_is_reported(self):
        lessons = parse_kodesh(KODESH_YB, {"ד12": "108"})
        self.assertTrue(any("אין לה חדר" in x["room"] for x in lessons))

    def test_kodesh_demo_file_has_the_same_shape(self):
        demo = json.loads((Path(__file__).resolve().parents[1] / "samples" / "kodesh_yd_demo.json").read_text(encoding="utf-8"))
        classes = {f"ו{i}": str(300 + i) for i in range(1, 13)}
        lessons = parse_kodesh(demo, classes)
        self.assertGreater(len(lessons), 60)
        self.assertTrue(all(x["subject"].startswith("קודש יד") for x in lessons))

    def test_shufra_by_weekday(self):
        lessons = parse_shufra(SHUFRA, SUNDAY, {"אגוז": "4C02"})
        got = sorted((x["room"], x["start"], x["end"]) for x in lessons)
        self.assertEqual(got[:2], [("401", "16:30", "22:30"), ("4C02", "16:30", "22:30")])
        self.assertTrue(any("אין חדר" in x["room"] for x in lessons))   # פאנות בלי חדר – נרשם ב-skipped
        monday = parse_shufra(SHUFRA, date(2026, 12, 21), {})
        self.assertEqual([(x["room"], x["start"]) for x in monday], [("415", "19:15")])

    def test_tab_of_the_day(self):
        tabs = [(11, "ראשון י טבת"), (12, "שני יא טבת"), (17, "ראשון יז טבת")]
        self.assertEqual(tab_for_day(tabs, SUNDAY), 11)
        self.assertEqual(tab_for_day(tabs, date(2026, 12, 27)), 17)
        self.assertIsNone(tab_for_day(tabs, date(2027, 1, 3)))
        self.assertEqual(tab_for_day(tabs, date(2027, 1, 3), fallback=True), 17)   # הטבלה לא עודכנה: ראשון האחרון
        self.assertIsNone(tab_for_day(tabs, date(2027, 1, 5), fallback=True))      # אין בכלל שלישי

    def test_bells(self):
        self.assertEqual(REGULAR[1], ("08:30", "09:10"))
        self.assertEqual(REGULAR[8], ("14:20", "15:00"))
        self.assertNotEqual(REGULAR[6], WINTER[6])


ROOMS_HEADER = ["", "מנגו 224", "תות 223", "גפן 222", "אפרסק 419", "אגוז 406", "", "הערות"]
COMPUTER = [
    ["יום ראשון"],
    ROOMS_HEADER,
    ["", "תוכנות גרפיקה"],                       # לפני השעה הראשונה: תיאור החדר
    ["09:00", "", "", "", "", "", "", "בהוראת ההנהלה"],
    ["", "עשרה בטבת"],                          # ממוזג על כמה חדרים: הערה
    ["", "", "", "", "תכנות ו'3"],              # 09:30, ממוזג עד 10:44
    [""],
    ["0.4166666666666667", "", "", "", "", "ה12"],   # 10:00 כשבר של יום, לא ממוזג
    [""], [""], [""],
    ["11:00"],
    [""],
    ROOMS_HEADER,                                # הטבלה השנייה (תבנית) – לא נקראת
    ["09:00", "לא לקרוא"],
]
COMPUTER_MERGES = [(4, 1, 8, 3), (5, 4, 9, 4)]


class ComputerGridTest(unittest.TestCase):
    def test_merged_cells_are_the_length(self):
        got = [(x["room"], x["start"], x["end"], x["subject"]) for x in parse_computer_grid(COMPUTER, COMPUTER_MERGES)]
        self.assertEqual(got, [("אפרסק 419", "09:30", "10:45", "תכנות ו'3"),
                               ("אגוז 406", "10:00", "10:45", "ה12")])

    def test_no_rooms_header(self):
        with self.assertRaises(ValueError):
            parse_computer_grid([["09:00", "x"]], [])

    def test_tab_of_the_weekday(self):
        tabs = [(1, "עותק של יום ראשון  1"), (2, " יום שני "), (3, "יום ראשון "), (4, "יום רביעי עם מבחני האיגוד")]
        self.assertEqual(computer_tab_title(tabs, SUNDAY), "יום ראשון ")
        self.assertEqual(computer_tab_title(tabs, date(2026, 12, 21)), " יום שני ")
        self.assertIsNone(computer_tab_title(tabs, date(2026, 12, 23)))   # רביעי: רק "עם מבחני האיגוד"

    def test_through_the_source(self):
        from timetable_sheets import computer_sheet_source

        class Grid:
            def list_tabs(self, spreadsheet_id):
                return [(0, "יום ראשון ")]

            def fetch_grid(self, spreadsheet_id, gid):
                return COMPUTER, COMPUTER_MERGES

        source = all_sheets_source(FakeReader({}), names=lambda: {"אפרסק": "4C06", "אגוז": "4C02"},
                                   winter=lambda: False, computer=computer_sheet_source("abc", Grid()))
        with mock.patch.dict("os.environ", {"AKLIMA_SHEET_ROOMS": "", "AKLIMA_SHEET_KODESH_YB": "",
                                            "AKLIMA_SHEET_SHUFRA": ""}):
            got = {(x["room"], x["start"]) for x in source(SUNDAY)}
        self.assertEqual(got, {("4C06", "09:30"), ("4C02", "10:00")})


class CombineTest(unittest.TestCase):
    def test_specific_sheets_win_over_general(self):
        first = [{"room": "108", "start": "08:30", "end": "09:10", "subject": "קודש"}]
        last = [{"room": "108", "start": "08:30", "end": "10:10", "subject": "ד12"},
                {"room": "108", "start": "17:00", "end": "19:00", "subject": "השתלמויות"},
                {"room": "109", "start": "08:30", "end": "09:10", "subject": "ד11"}]
        got = sorted((x["room"], x["start"], x["subject"]) for x in combine(first, last))
        self.assertEqual(got, [("108", "08:30", "קודש"), ("108", "17:00", "השתלמויות"), ("109", "08:30", "ד11")])


class FakeReader:
    def __init__(self, sheets, fail=None):
        self.sheets, self.fail = sheets, fail

    def values(self, value):
        if value == self.fail:
            raise TimetableUnavailable("אין גישה")
        return self.sheets[value]

    def day_values(self, value, day):
        if value == self.fail:
            raise TimetableUnavailable("אין גישה")
        return None if day == SATURDAY else self.sheets[value]


ENV = {"AKLIMA_SHEET_ROOMS": "rooms", "AKLIMA_SHEET_KODESH_YB": "yb", "AKLIMA_SHEET_SHUFRA": "shufra"}


class AllSheetsSourceTest(unittest.TestCase):
    def source(self, fail=None, winter=False):
        reader = FakeReader({"rooms": ROOMS_GRID, "yb": KODESH_YB, "shufra": SHUFRA}, fail)
        return all_sheets_source(reader, names=lambda: {"אגוז": "4C02"}, winter=lambda: winter)

    def test_all_sources_together(self):
        with mock.patch.dict("os.environ", ENV):
            lessons = self.source()(SUNDAY)
        keys = {(x["room"], x["start"], x["end"]) for x in lessons}
        self.assertIn(("108", "08:30", "09:10"), keys)     # קודש, לפי הצלצולים
        self.assertNotIn(("108", "08:30", "10:10"), keys)  # התפוסה הכללית לא דורסת
        self.assertIn(("108", "17:00", "19:00"), keys)     # השתלמויות מהתפוסה הכללית
        self.assertIn(("4C02", "16:30", "22:30"), keys)    # שופרא

    def test_old_numbers_and_names_are_resolved(self):
        reader = FakeReader({"rooms": ROOMS_GRID, "yb": KODESH_YB, "shufra": SHUFRA})
        source = all_sheets_source(reader, names=lambda: {"אגוז": "4C02", "415": "4C06"}, winter=lambda: False)
        with mock.patch.dict("os.environ", ENV):
            monday = source(date(2026, 12, 21))
        self.assertIn(("4C06", "19:15"), [(x["room"], x["start"]) for x in monday])   # "415" בשופרא = אפרסק

    def test_one_sheet_down_keeps_the_last_version(self):
        with mock.patch.dict("os.environ", ENV):
            with self.assertRaises(TimetableUnavailable) as e:
                self.source(fail="shufra")(SUNDAY)
        self.assertIn("שופרא", str(e.exception))

    def test_computer_sheet_failure_does_not_stop_the_others(self):
        def broken(day):
            raise TimetableUnavailable("לא מצאתי בגיליון שורת כותרות")
        reader = FakeReader({"rooms": ROOMS_GRID, "yb": KODESH_YB, "shufra": SHUFRA})
        source = all_sheets_source(reader, names=lambda: {"אגוז": "4C02"}, winter=lambda: False, computer=broken,
                                   rooms=lambda: ({"108", "109", "4C02"}, {"4C02"}))
        with mock.patch.dict("os.environ", ENV):
            lessons = source(SUNDAY)
        self.assertEqual(source.rooms, {"108", "109"})              # חדרי המחשבים נשארים כמו שהם
        self.assertIn(("108", "08:30"), [(x["room"], x["start"]) for x in lessons])
        self.assertTrue(any("חדרי מחשבים" in x["room"] for x in lessons))   # התקלה נראית ב-skipped

        ok = all_sheets_source(reader, names=dict, winter=lambda: False, computer=lambda day: [],
                               rooms=lambda: (set(), set()))
        with mock.patch.dict("os.environ", ENV):
            ok(SUNDAY)
        self.assertIsNone(ok.rooms)

    def test_kodesh_needs_the_rooms_sheet(self):
        env = {"AKLIMA_SHEET_KODESH_YB": "yb"}
        with mock.patch.dict("os.environ", env, clear=False), \
                mock.patch.dict("os.environ", {"AKLIMA_SHEET_ROOMS": ""}):
            with self.assertRaises(TimetableUnavailable):
                self.source()(SUNDAY)

    def test_no_kodesh_on_saturday(self):
        with mock.patch.dict("os.environ", ENV):
            self.assertEqual(self.source()(SATURDAY), [])


class SyncTest(unittest.TestCase):
    """מקצה לקצה עם מסד הדמו: השיעורים נכנסים לטבלת lessons."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path, _ = seed(Path(self.tmp) / "test.db", data="demo", lessons_date=SUNDAY.isoformat())
        with connect(self.path) as conn:
            self.rooms = sorted(r["id"] for r in conn.execute("SELECT id FROM rooms"))
            conn.execute("DELETE FROM lessons")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sync_and_winter_setting(self):
        a, b = self.rooms[0], self.rooms[1]
        grid = [["", a, b, "999"], ["", "ד/1", "ד/2", "ד/3"], ["5", "x", "", "y"]]
        kodesh = [["שעה", "יב 1", "יב 2"], ["6", "מורה", "מורה"]]
        reader = FakeReader({"rooms": grid, "yb": kodesh, "shufra": [["ראשון"]]})
        env = {"AKLIMA_SHEET_ROOMS": "rooms", "AKLIMA_SHEET_KODESH_YB": "yb"}
        with connect(self.path) as conn:
            self.assertFalse(is_winter(conn))
            conn.execute("UPDATE settings SET value = '1' WHERE key = 'winter_bells'")
            self.assertTrue(is_winter(conn))
        with mock.patch.dict("os.environ", env), mock.patch.dict("os.environ", {"AKLIMA_SHEET_SHUFRA": ""}):
            source = all_sheets_source(reader, names=dict, winter=lambda: True)
            with connect(self.path) as conn:
                result = sync_timetable(conn, f"{SUNDAY}T07:00:00", source)
                rows = conn.execute("SELECT room_id, start_time, end_time FROM lessons ORDER BY room_id, start_time").fetchall()
        self.assertEqual(result["status"], "ok")
        got = [tuple(r) for r in rows]
        self.assertIn((a, "11:50", "12:35"), got)   # שיעור חמישי מהתפוסה
        self.assertIn((a, "12:50", "13:35"), got)   # שיעור שישי של קודש, שעון חורף
        self.assertTrue(any("999" in str(s["row"]) for s in result["skipped"]))  # חדר שלא במסד


if __name__ == "__main__":
    unittest.main()


class FetchGridTest(unittest.TestCase):
    """fetch_grid: בקשת getByDataFilter לפי gid, והמרה של התשובה לתאים ולמיזוגים (בלי רשת)."""

    def test_request_and_answer(self):
        import google_timetable

        answer = {"sheets": [{"properties": {"sheetId": 7},
                              "merges": [{"startRowIndex": 4, "endRowIndex": 9, "startColumnIndex": 3, "endColumnIndex": 4}],
                              "data": [{"rowData": [{"values": [{"formattedValue": "יום שני"}]}, {},
                                                    {"values": [{}, {"formattedValue": "מנגו 224"}]}]}]}]}
        calls = []

        class Resp:
            status = 200
            data = json.dumps(answer).encode("utf-8")

        class Http:
            def __init__(self, *a, **k):
                pass

            def request(self, method, url, body=None, headers=None):
                calls.append((method, url, json.loads(body)))
                return Resp()

        with mock.patch.object(google_timetable, "_credentials", lambda: None), \
                mock.patch.object(google_timetable, "_http", lambda: None), \
                mock.patch("google.auth.transport.urllib3.AuthorizedHttp", Http):
            values, merges = google_timetable.fetch_grid("abc", 7)
        self.assertEqual(values, [["יום שני"], [], ["", "מנגו 224"]])
        self.assertEqual(merges, [(4, 3, 8, 3)])
        method, url, body = calls[0]
        self.assertEqual(method, "POST")
        self.assertIn("abc:getByDataFilter", url)
        self.assertEqual(body["dataFilters"][0]["gridRange"]["sheetId"], 7)

    def test_google_error_message_is_shown(self):
        import google_timetable

        class Resp:
            status = 400
            data = json.dumps({"error": {"message": "Unable to parse range"}}).encode("utf-8")

        class Http:
            def __init__(self, *a, **k):
                pass

            def request(self, *a, **k):
                return Resp()

        with mock.patch.object(google_timetable, "_credentials", lambda: None), \
                mock.patch.object(google_timetable, "_http", lambda: None), \
                mock.patch("google.auth.transport.urllib3.AuthorizedHttp", Http):
            with self.assertRaises(TimetableUnavailable) as e:
                google_timetable.fetch_grid("abc", 7)
        self.assertIn("Unable to parse range", str(e.exception))
