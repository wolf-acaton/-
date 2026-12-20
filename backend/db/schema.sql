-- מסד הנתונים של אקלימה (אישיו #2)
-- הטבלאות לפי סעיף 6.3 באפיון, כולל התוספות של חלק א'.
-- כל הזמנים נשמרים כטקסט בפורמט ISO:  "2026-12-17T09:05:00", תאריך "2026-12-17", שעה "13:30".

PRAGMA foreign_keys = ON;

-- שנתון: שעת סיום הלימודים והמזכירה שלו (חלק א': תחילת הערב, BR-20)
CREATE TABLE grades (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,          -- ד׳ / ה׳ / ו׳
    floor           INTEGER NOT NULL,
    day_end_time    TEXT NOT NULL,                 -- "13:30"
    secretary_id    INTEGER REFERENCES users(id)
);

-- חדר
CREATE TABLE rooms (
    id                TEXT PRIMARY KEY,            -- "101" (קומה + מספר), כמו בסימולטור. חדר בלי מספר: "2C03" (מהתג)
    name              TEXT,                        -- שם לחדר בלי מספר: "תפוח", "מזכירות ו'"
    floor             INTEGER NOT NULL,
    grade_id          INTEGER REFERENCES grades(id),   -- NULL בחדרי מחשבים
    is_computer_room  INTEGER NOT NULL DEFAULT 0 CHECK (is_computer_room IN (0, 1)),
    command_url       TEXT                         -- לאן שולחים פקודות ללוח של החדר (מגיע בהודעות של הלוח)
);

-- מזגן
CREATE TABLE acs (
    id                    TEXT PRIMARY KEY,        -- "101-A", כמו בסימולטור ובהודעות החיישנים
    tag                   TEXT NOT NULL UNIQUE,    -- התג שעל המדבקה: "AC-101-1"
    room_id               TEXT NOT NULL REFERENCES rooms(id),
    position_in_room      TEXT,                    -- "קיר חלונות" וכו'
    manufacturer          TEXT,
    model                 TEXT,
    year                  INTEGER,
    is_new                INTEGER CHECK (is_new IN (0, 1)),          -- NULL = לא ידוע
    age_label             TEXT,                    -- כמו בסקר: "חדש" / "ישן" / "ישן מאוד"
    power_kw              REAL,
    control_method        TEXT NOT NULL DEFAULT 'ir' CHECK (control_method IN ('ir', 'ir_relay')),
    can_remote_power      INTEGER NOT NULL DEFAULT 0 CHECK (can_remote_power IN (0, 1)),  -- הפעלה וכיבוי מרחוק דרך קונטקטור
    has_current_sensor    INTEGER NOT NULL DEFAULT 0 CHECK (has_current_sensor IN (0, 1)),
    is_main               INTEGER CHECK (is_main IN (0, 1)),   -- חלק א': ראשי או משני. NULL = עוד לא נקבע
    status                TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'suspect', 'faulty')),
    work_hours            REAL NOT NULL DEFAULT 0,
    hours_since_cleaning  REAL NOT NULL DEFAULT 0,
    is_on                 INTEGER NOT NULL DEFAULT 0 CHECK (is_on IN (0, 1)),  -- לפי היומן (אישיו #7)
    on_since              TEXT,                    -- מתי נדלק, כדי לספור שעות עבודה
    has_wifi              INTEGER CHECK (has_wifi IN (0, 1)),
    last_checked          TEXT,                    -- הבדיקה האחרונה לפי הסקר (תאריך)
    notes                 TEXT,                    -- הערות מהסקר
    needs_check           INTEGER NOT NULL DEFAULT 0 CHECK (needs_check IN (0, 1)),  -- חסרים פרטים או "לבדוק"
    added_at              TEXT NOT NULL            -- ההיסטוריה מתחילה מיום הייבוא
);

-- שיעור (מתקבל ממערכת השעות)
CREATE TABLE lessons (
    id            INTEGER PRIMARY KEY,
    room_id       TEXT NOT NULL REFERENCES rooms(id),
    date          TEXT NOT NULL,
    start_time    TEXT NOT NULL,
    end_time      TEXT NOT NULL,
    subject       TEXT,
    is_cancelled  INTEGER NOT NULL DEFAULT 0 CHECK (is_cancelled IN (0, 1))
);
CREATE INDEX idx_lessons_room_date ON lessons(room_id, date);

-- משתמש
CREATE TABLE users (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    username       TEXT NOT NULL UNIQUE,
    password_hash  TEXT NOT NULL,
    role           TEXT NOT NULL CHECK (role IN ('caretaker', 'secretary', 'management')),  -- אב בית / מזכירה / הנהלה
    grade_id       INTEGER REFERENCES grades(id),  -- למזכירה: השנתון שלה
    email          TEXT,                            -- לאן נשלח מייל על התראה דחופה (#121). ריק = בלי מייל
    is_active      INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

-- קריאת חיישן (כל 5 דקות, נשמר שנה)
-- שורה לחדר: נוכחות + טמפרטורת חדר (ac_id ריק).
-- שורה למזגן: טמפרטורה ליד המזגן + זרם.
-- חיישן שלא שלח: הערך שלו NULL.
CREATE TABLE sensor_readings (
    id            INTEGER PRIMARY KEY,
    timestamp     TEXT NOT NULL,
    room_id       TEXT NOT NULL REFERENCES rooms(id),
    ac_id         TEXT REFERENCES acs(id),
    presence      INTEGER CHECK (presence IN (0, 1)),
    temperature   REAL,
    current_amps  REAL
);
CREATE INDEX idx_readings_room_time ON sensor_readings(room_id, timestamp);
CREATE INDEX idx_readings_ac_time ON sensor_readings(ac_id, timestamp);

-- החלטה ביומן
CREATE TABLE decisions (
    id         INTEGER PRIMARY KEY,
    timestamp  TEXT NOT NULL,
    ac_id      TEXT NOT NULL REFERENCES acs(id),
    action     TEXT NOT NULL CHECK (action IN ('on', 'off', 'set', 'relay_on', 'relay_off')),
    reason     TEXT NOT NULL CHECK (length(trim(reason)) > 0),   -- תמיד סיבה כתובה (אישיו #7)
    -- חלק א': auto = החלטה אוטומטית, remote = שינוי בשלט, dashboard = פקודה מהלוח, system = המערכת (למשל כיבוי לילה)
    source     TEXT NOT NULL CHECK (source IN ('auto', 'remote', 'dashboard', 'system')),
    rule_code  TEXT REFERENCES rules(code),
    user_id    INTEGER REFERENCES users(id),
    -- מצב "מעקב בלבד" (אישיו #23): 1 = "הייתי עושה...", הפקודה לא נשלחה והמזגן לא השתנה
    would_do   INTEGER NOT NULL DEFAULT 0 CHECK (would_do IN (0, 1))
);
CREATE INDEX idx_decisions_ac_time ON decisions(ac_id, timestamp);

CREATE TABLE commands (
    id           INTEGER PRIMARY KEY,
    ac_id        TEXT NOT NULL REFERENCES acs(id),
    action       TEXT NOT NULL CHECK (action IN ('on', 'off', 'set', 'relay_on', 'relay_off')),
    channel      TEXT NOT NULL CHECK (channel IN ('ir', 'relay')),
    setpoint     REAL,
    mode         TEXT CHECK (mode IN ('cool', 'heat')),
    decision_id  INTEGER REFERENCES decisions(id),
    sent_at      TEXT NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 1,
    -- cancelled: לא בוצעה, ולא נשלחה שוב כי עברנו למצב "מעקב בלבד" (אישיו #23)
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'verified', 'failed', 'sent', 'replaced', 'cancelled')),
    checked_at   TEXT
);
CREATE INDEX idx_commands_ac_status ON commands(ac_id, status);

-- התראה (נשמרת 30 יום)
CREATE TABLE alerts (
    id                 INTEGER PRIMARY KEY,
    timestamp          TEXT NOT NULL,
    type               TEXT NOT NULL,
    room_id            TEXT REFERENCES rooms(id),
    ac_id              TEXT REFERENCES acs(id),
    recipient_role     TEXT CHECK (recipient_role IN ('caretaker', 'secretary', 'management')),
    recipient_user_id  INTEGER REFERENCES users(id),
    message            TEXT NOT NULL,
    outcome            TEXT,                       -- מה קרה בסוף
    is_read            INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    is_evening         INTEGER NOT NULL DEFAULT 0 CHECK (is_evening IN (0, 1)),  -- "התראות הערב"
    is_urgent          INTEGER NOT NULL DEFAULT 0 CHECK (is_urgent IN (0, 1))    -- התראה דחופה (#46, FR-32)
);
CREATE INDEX idx_alerts_time ON alerts(timestamp);

-- תקלה: תקלת מזגן או תקלת חיישן
CREATE TABLE faults (
    id            INTEGER PRIMARY KEY,
    kind          TEXT NOT NULL CHECK (kind IN ('ac', 'sensor')),
    ac_id         TEXT REFERENCES acs(id),         -- בתקלת מזגן
    room_id       TEXT NOT NULL REFERENCES rooms(id),
    sensor        TEXT,                            -- בתקלת חיישן: presence / room_temp / temp:101-A ...
    source        TEXT NOT NULL CHECK (source IN ('auto', 'caretaker')),
    description   TEXT NOT NULL CHECK (length(trim(description)) > 0),  -- מה זוהה, או התיאור של אב הבית
    -- חשד / פתוחה / בטיפול / תוקן ובבדיקה / נסגרה (אישיו #19). המעברים המותרים: backend/faults.py
    status        TEXT NOT NULL DEFAULT 'suspect'
                  CHECK (status IN ('suspect', 'open', 'in_progress', 'fixed_testing', 'closed')),
    close_reason  TEXT CHECK (close_reason IN ('fixed', 'false_alarm')),
    reopened      INTEGER NOT NULL DEFAULT 0 CHECK (reopened IN (0, 1)),
    opened_by     INTEGER REFERENCES users(id),    -- אב הבית שהוסיף (NULL בזיהוי אוטומטי)
    opened_at     TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    closed_at     TEXT,
    CHECK (kind = 'sensor' OR ac_id IS NOT NULL),
    CHECK ((status = 'closed') = (close_reason IS NOT NULL AND closed_at IS NOT NULL))
);
CREATE INDEX idx_faults_status ON faults(status);
CREATE INDEX idx_faults_ac ON faults(ac_id);
CREATE INDEX idx_faults_room ON faults(room_id);

-- היסטוריית סטטוסים של תקלה: כל מעבר נשמר עם תאריך, מי עשה אותו ולמה (אישיו #19)
CREATE TABLE fault_status_history (
    id           INTEGER PRIMARY KEY,
    fault_id     INTEGER NOT NULL REFERENCES faults(id),
    timestamp    TEXT NOT NULL,
    from_status  TEXT,                             -- NULL בפתיחת התקלה
    to_status    TEXT NOT NULL
                 CHECK (to_status IN ('suspect', 'open', 'in_progress', 'fixed_testing', 'closed')),
    action       TEXT NOT NULL,                    -- create / confirm / false_alarm / start_work / mark_fixed / fix_verified / fix_failed
    note         TEXT,
    user_id      INTEGER REFERENCES users(id)      -- NULL כשהמערכת עשתה את המעבר
);
CREATE INDEX idx_fault_history_fault ON fault_status_history(fault_id, id);

-- תיקון
CREATE TABLE repairs (
    id          INTEGER PRIMARY KEY,
    fault_id    INTEGER NOT NULL REFERENCES faults(id),
    ac_id       TEXT REFERENCES acs(id),           -- ריק בתיקון של חיישן חדר
    work_done   TEXT NOT NULL,
    cost        REAL,
    technician  TEXT,
    date        TEXT NOT NULL,
    check_from  TEXT                               -- הבדיקה אחרי התיקון (#45) מסתכלת על קריאות מאחרי הזמן הזה (שעון הקריאות)
);

-- ניקוי
CREATE TABLE cleanings (
    id                     INTEGER PRIMARY KEY,
    ac_id                  TEXT NOT NULL REFERENCES acs(id),
    date                   TEXT NOT NULL,
    work_hours_at_cleaning REAL NOT NULL,
    recorded_by            INTEGER REFERENCES users(id)
);

-- תזכורת ניקוי (אישיו #36, BR-15): מזגן שכבר קיבל התראה מאז הניקוי האחרון. "נוקה" מוחק את השורה.
-- לא נשמר בטבלת alerts, כי שם התראות נמחקות אחרי 30 יום. backend/cleaning.py יוצר את הטבלה גם במסד ישן.
CREATE TABLE IF NOT EXISTS cleaning_alerts (
    ac_id       TEXT PRIMARY KEY REFERENCES acs(id),
    alerted_at  TEXT NOT NULL
);

-- כלל ("המוח"). הערכים שמורים כ-JSON, ואב הבית יכול לשנות אותם ולהפעיל או לכבות כל כלל.
-- בחלק א' ובחלק ב' יש מספרים כפולים (BR-18 עד BR-20), לכן יש סיומת: BR-18a (חלק א'), BR-18b (חלק ב').
CREATE TABLE rules (
    code       TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    part       TEXT NOT NULL CHECK (part IN ('A', 'B')),
    params     TEXT NOT NULL DEFAULT '{}',   -- JSON
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    note       TEXT
);

-- הגדרות (חלק א'): שעת הסגירה, מחיר קוט"ש, מצב "מעקב בלבד"
CREATE TABLE settings (
    key          TEXT PRIMARY KEY,
    value        TEXT NOT NULL,
    description  TEXT
);

-- מתי מצב "מעקב בלבד" היה פעיל (אישיו #31). דוח החיסכון משווה את הימים האלה לימים שאחריהם.
-- נרשם לבד כשמשנים את monitoring_only בהגדרות. ended_at ריק = המעקב עדיין פעיל.
CREATE TABLE monitoring_periods (
    id          INTEGER PRIMARY KEY,
    started_at  TEXT NOT NULL,
    ended_at    TEXT
);

-- חריג לשעת הסגירה ביום מיוחד (אישיו #22). בלי חריג: closing_time מההגדרות.
-- שעה לפני שעת החיבור בבוקר היא אחרי חצות של אותו ערב: "00:30" ב-2026-12-18 = הלילה שבין 18.12 ל-19.12.
CREATE TABLE closing_exceptions (
    date          TEXT PRIMARY KEY,                -- "2026-12-18"
    closing_time  TEXT NOT NULL,                   -- "23:30"
    note          TEXT                             -- למשל "מסיבה"
);

-- כל ניסיון לקבל את מערכת השעות (אישיו #9, FR-03, BR-19a): בבוקר ואז כל 15 דקות.
-- status: ok = התקבלה ועודכנה, failed = המקור לא זמין או החזיר נתונים לא תקינים (ממשיכים לפי הגרסה האחרונה).
-- כשעוד לא הוגדר מקור לא נרשם כלום.
CREATE TABLE timetable_syncs (
    id         INTEGER PRIMARY KEY,
    timestamp  TEXT NOT NULL,
    date       TEXT NOT NULL,                      -- היום שהמערכת שלו התבקשה
    status     TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
    added      INTEGER NOT NULL DEFAULT 0,
    changed    INTEGER NOT NULL DEFAULT 0,
    cancelled  INTEGER NOT NULL DEFAULT 0,         -- שיעורים שבוטלו או שנעלמו מהמקור
    restored   INTEGER NOT NULL DEFAULT 0,         -- שיעורים שבוטלו וחזרו
    skipped    TEXT,                               -- JSON: שורות שלא נקלטו (למשל חדר לא מוכר) וסיבה
    error      TEXT
);
CREATE INDEX idx_timetable_syncs_time ON timetable_syncs(timestamp);

-- תחזית מזג אוויר לפי שעות לבני ברק (אישיו #20, FR-04). נמשכת פעם בשעה.
-- כשהמשיכה נכשלת נשארת התחזית הקודמת. manual = ערך שהוכנס ידנית להדגמה, המשיכה לא דורסת אותו.
CREATE TABLE weather_forecast (
    hour         TEXT PRIMARY KEY,                 -- "2026-12-18T08:00", שעון ישראל
    temperature  REAL NOT NULL,
    source       TEXT NOT NULL DEFAULT 'api' CHECK (source IN ('api', 'manual')),
    fetched_at   TEXT NOT NULL
);

-- כל ניסיון למשוך תחזית (לפי השעון האמיתי), כדי למשוך פעם בשעה ולהראות מתי עודכן לאחרונה.
CREATE TABLE weather_fetches (
    id            INTEGER PRIMARY KEY,
    attempted_at  TEXT NOT NULL,
    ok            INTEGER NOT NULL CHECK (ok IN (0, 1)),
    message       TEXT
);
