"""קירור מראש שלומד לבד (אישיו #103)."""

from datetime import datetime, timedelta

from db.database import connect
from precool_learning import (LAST_SAMPLES, MAX_MINUTES, MIN_MINUTES, MIN_SAMPLES, learned_minutes,
                              minutes_before, room_comparison)
from tests.test_precooling import DAY, ROOM, PrecoolingBase

HOT = 28.0  # בחוץ: יום חם, BR-02, קבוע 10 דקות לפני השיעור
AC = f"{ROOM}-A"


class PrecoolLearningBase(PrecoolingBase):
    def learning(self, on=True):
        self.sql("UPDATE settings SET value = ? WHERE key = 'precool_learning'", "1" if on else "0")

    def history(self, minutes, days_ago=1, start_temp=28.0, room=ROOM, reaches=True):
        """הדלקה של קירור מראש לפני days_ago ימים, והחדר מגיע ל-24° אחרי minutes דקות."""
        on = datetime.fromisoformat(DAY + "T07:40:00") - timedelta(days=days_ago)
        ac = f"{room}-A"
        self.sql("INSERT INTO decisions (timestamp, ac_id, action, reason, source, rule_code) "
                 "VALUES (?, ?, 'on', 'קירור מראש', 'auto', 'BR-02')", on.isoformat(), ac)
        self.reading(room, on, start_temp)
        if reaches:
            self.reading(room, on + timedelta(minutes=minutes), 23.9)

    def reading(self, room, moment, temperature):
        self.sql("INSERT INTO sensor_readings (timestamp, room_id, ac_id, presence, temperature) "
                 "VALUES (?, ?, NULL, 1, ?)", moment.isoformat(), room, temperature)

    def learned(self, room=ROOM):
        with connect(self.path) as conn:
            return learned_minutes(conn, room)

    def start_times(self, first, last):
        """בכל דקה בין first ל-last (שעות HH:MM): האם הקירור מראש הדליק. מחזירה את הדקה הראשונה, או None."""
        moment = datetime.fromisoformat(f"{DAY}T{first}:00")
        end = datetime.fromisoformat(f"{DAY}T{last}:00")
        while moment <= end:
            if self.run_at(moment.strftime("%H:%M"), room_temp=28.0):
                return moment.strftime("%H:%M")
            moment += timedelta(minutes=1)
        return None


class LearnedTimeTest(PrecoolLearningBase):
    def test_median_of_the_samples(self):
        for i, minutes in enumerate((20, 25, 30), start=1):
            self.history(minutes, days_ago=i)
        self.assertEqual(self.learned(), 25)

    def test_not_enough_history_gives_nothing(self):
        for i in range(1, MIN_SAMPLES):
            self.history(20, days_ago=i)
        self.assertIsNone(self.learned())

    def test_only_the_last_samples_count(self):
        for i in range(1, LAST_SAMPLES + 1):
            self.history(20, days_ago=i)
        for i in range(LAST_SAMPLES + 1, LAST_SAMPLES + 8):
            self.history(35, days_ago=i)  # ישן יותר: לא נכנס
        self.assertEqual(self.learned(), 20)

    def test_never_below_the_minimum(self):
        for i in range(1, 4):
            self.history(1, days_ago=i)
        self.assertEqual(self.learned(), MIN_MINUTES)

    def test_never_above_the_maximum(self):
        for i in range(1, 4):
            self.history(55, days_ago=i)
        self.assertEqual(self.learned(), MAX_MINUTES)

    def test_runs_that_teach_nothing_are_skipped(self):
        self.history(20, days_ago=1)
        self.history(20, days_ago=2)
        self.history(20, days_ago=3, start_temp=23.0)  # כבר היה ביעד
        self.history(20, days_ago=4, reaches=False)    # לא הגיע ליעד
        self.assertIsNone(self.learned())

    def test_other_rooms_history_is_not_used(self):
        for i in range(1, 4):
            self.history(20, days_ago=i, room="102")
        self.assertIsNone(self.learned())


class MinutesBeforeTest(PrecoolLearningBase):
    def setUp(self):
        super().setUp()
        for i in range(1, 4):
            self.history(30, days_ago=i)

    def minutes(self, fixed=10):
        with connect(self.path) as conn:
            return minutes_before(conn, ROOM, fixed)

    def test_switch_off_is_the_fixed_time(self):
        self.assertEqual(self.minutes(), 10)

    def test_switch_on_is_the_learned_time(self):
        self.learning()
        self.assertEqual(self.minutes(), 30)

    def test_room_without_history_keeps_the_fixed_time(self):
        self.learning()
        with connect(self.path) as conn:
            self.assertEqual(minutes_before(conn, "102", 10), 10)


class PrecoolingWithLearningTest(PrecoolLearningBase):
    def setUp(self):
        super().setUp()
        self.outside(HOT)

    def test_switch_off_starts_at_the_fixed_time(self):
        for i in range(1, 4):
            self.history(30, days_ago=i)
        self.assertEqual(self.start_times("07:20", "07:59"), "07:50")

    def test_switch_on_starts_by_the_learned_time(self):
        self.learning()
        for i in range(1, 4):
            self.history(30, days_ago=i)
        self.assertEqual(self.start_times("07:20", "07:59"), "07:30")

    def test_switch_on_without_history_starts_at_the_fixed_time(self):
        self.learning()
        self.assertEqual(self.start_times("07:20", "07:59"), "07:50")

    def test_learned_precooling_is_not_cancelled_while_the_lesson_is_planned(self):
        self.learning()
        for i in range(1, 4):
            self.history(30, days_ago=i)
        self.assertEqual(self.start_times("07:20", "07:35"), "07:30")
        self.assertEqual(self.run_at("07:45", room_temp=26.0), [])
        self.assertEqual(self.rows("SELECT COUNT(*) AS n FROM decisions WHERE action = 'off' AND ac_id = ?", AC)[0]["n"], 0)


class ComparisonTest(PrecoolLearningBase):
    def test_every_room_against_the_fixed_time(self):
        for i, minutes in enumerate((20, 20, 20), start=1):
            self.history(minutes, days_ago=i)
        with connect(self.path) as conn:
            rooms = {r["room_id"]: r for r in room_comparison(conn, 10)}
        self.assertEqual(rooms[ROOM]["learned_min"], 20)
        self.assertEqual(rooms[ROOM]["fixed_min"], 10)
        self.assertEqual(rooms[ROOM]["diff_min"], 10)
        self.assertEqual(rooms[ROOM]["samples"], 3)
        self.assertIsNone(rooms["102"]["learned_min"])
        self.assertIsNone(rooms["102"]["diff_min"])
        self.assertEqual(len(rooms), len(self.rows("SELECT id FROM rooms")))


class SwitchAndTableApiTest(PrecoolLearningBase):
    def setUp(self):
        super().setUp()
        from tests.device_auth import DeviceClient as TestClient
        from main import app
        self.client = TestClient(app)
        res = self.client.post("/api/login", json={"username": "caretaker", "password": "1234"})
        self.headers = {"Authorization": f"Bearer {res.json()['token']}"}

    def test_switch_is_off_by_default_and_the_caretaker_can_turn_it_on(self):
        settings = {s["key"]: s["value"] for s in self.client.get("/api/settings", headers=self.headers).json()["settings"]}
        self.assertIs(settings["precool_learning"], False)
        res = self.client.put("/api/settings/precool_learning", json={"value": True}, headers=self.headers)
        self.assertEqual((res.status_code, res.json()["value"]), (200, True))

    def test_table_compares_every_room_to_the_fixed_time(self):
        for i in range(1, 4):
            self.history(30, days_ago=i)
        data = self.client.get("/api/precool-learning", headers=self.headers).json()
        self.assertFalse(data["enabled"])
        room = next(r for r in data["rooms"] if r["room_id"] == ROOM)
        self.assertEqual((room["learned_min"], room["fixed_min"], room["diff_min"]), (30, 10, 20))
        self.assertEqual(len(data["rooms"]), len(self.rows("SELECT id FROM rooms")))
