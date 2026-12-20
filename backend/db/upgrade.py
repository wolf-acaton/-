"""עדכון מסד קיים לגרסה של הקוד, בלי למחוק נתונים.

השרת מריץ את זה בכל עלייה (main.py), ולכן אחרי git pull לא צריך להריץ python -m db.seed
רק בגלל שמשימה הוסיפה טבלה, עמודה, כלל או הגדרה. db.seed עדיין בונה מסד חדש מאפס.

מה מתעדכן (רק תוספות, אף פעם לא מחיקה):
- טבלאות ואינדקסים מ-schema.sql שחסרים במסד.
- עמודות שחסרות בטבלה קיימת. עמודה NOT NULL בלי ערך ברירת מחדל אי אפשר להוסיף לטבלה
  שכבר יש בה שורות: היא מדווחת, ואז צריך db.seed.
- כללים והגדרות מ-db/seed.py שחסרים, ופרמטרים חדשים בכלל קיים. ערכים שאב הבית שינה במסך נשארים.
- פרמטר לקריאה בלבד שהמשמעות שלו השתנתה בקוד (למשל תחילת הערב, BR-20a). אב הבית לא יכול
  לשנות פרמטרים כאלה במסך, אז אין מה לשמור.

ידנית, מתוך backend:
    python -m db.upgrade
"""

import json
import sqlite3
from pathlib import Path

from db.database import SCHEMA_FILE, connect, db_path


def _expected_schema():
    """המסד כמו שהוא צריך להיות לפי schema.sql, בזיכרון."""
    mem = sqlite3.connect(":memory:")
    mem.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
    return mem


def _column_sql(column):
    """הגדרת עמודה ל-ALTER TABLE ADD COLUMN, מתוך PRAGMA table_info."""
    _, name, kind, notnull, default, _ = column
    sql = f'"{name}" {kind}'.rstrip()
    if notnull:
        sql += " NOT NULL"
    if default is not None:
        sql += f" DEFAULT {default}"
    return sql


def _add_schema(conn, mem, changes):
    have = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master")}
    objects = mem.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL "
        "ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END, rowid"
    ).fetchall()
    for kind, name, sql in objects:
        if name not in have:
            conn.execute(sql)
            changes.append(f"נוספה {'טבלה' if kind == 'table' else 'אינדקס'}: {name}")

    tables = [row[0] for row in mem.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in tables:
        existing = {row["name"] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        for column in mem.execute(f'PRAGMA table_info("{table}")'):
            if column[1] in existing:
                continue
            not_null_without_default = column[3] and column[4] is None
            if not_null_without_default and conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                changes.append(f"אי אפשר להוסיף את {table}.{column[1]} (חובה, בלי ברירת מחדל): "
                               "צריך python -m db.seed")
                continue
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {_column_sql(column)}')
            changes.append(f"נוספה עמודה: {table}.{column[1]}")


def _add_rules_and_settings(conn, changes):
    from db.seed import RULES, SETTINGS  # כאן ולא למעלה: seed מייבא את database

    for code, name, part, params, active, note in RULES:
        row = conn.execute("SELECT params FROM rules WHERE code = ?", (code,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO rules (code, name, part, params, is_active, note) VALUES (?, ?, ?, ?, ?, ?)",
                (code, name, part, json.dumps(params, ensure_ascii=False), active, note),
            )
            changes.append(f"נוסף כלל: {code}")
            continue
        current = json.loads(row["params"] or "{}")
        missing = {key: value for key, value in params.items() if key not in current}
        if missing:
            conn.execute("UPDATE rules SET params = ? WHERE code = ?",
                         (json.dumps({**current, **missing}, ensure_ascii=False), code))
            changes.append(f"נוספו פרמטרים לכלל {code}: {', '.join(missing)}")

    for key, value, description in SETTINGS:
        cur = conn.execute("INSERT OR IGNORE INTO settings (key, value, description) VALUES (?, ?, ?)",
                           (key, value, description))
        if cur.rowcount:
            changes.append(f"נוספה הגדרה: {key}")


# פרמטרים לקריאה בלבד שהוחלפו: (כלל, פרמטר, ערך ישן, ערך חדש, הערה חדשה)
REPLACED_PARAMS = [
    ("BR-20a", "from", "grade_day_end_time", "last_lesson", "אחרי השיעור האחרון באותו יום, לפי מערכת השעות"),
]


def _replace_params(conn, changes):
    for code, key, old, new, note in REPLACED_PARAMS:
        row = conn.execute("SELECT params FROM rules WHERE code = ?", (code,)).fetchone()
        if row is None:
            continue
        params = json.loads(row["params"] or "{}")
        if params.get(key) != old:
            continue
        params[key] = new
        conn.execute("UPDATE rules SET params = ?, note = ? WHERE code = ?",
                     (json.dumps(params, ensure_ascii=False), note, code))
        changes.append(f"עודכן כלל {code}: {key} = {new}")


def upgrade(path=None):
    """מעדכן את המסד בנתיב (ברירת מחדל: המסד של השרת). מחזיר רשימה של מה שהשתנה.
    כשאין קובץ מסד לא עושים כלום: את המסד הראשון בונה python -m db.seed."""
    path = Path(path or db_path())
    if not path.exists():
        return []
    changes = []
    mem = _expected_schema()
    try:
        with connect(path) as conn:
            _add_schema(conn, mem, changes)
            _add_rules_and_settings(conn, changes)
            _replace_params(conn, changes)
    finally:
        mem.close()
    return changes


def main():
    changes = upgrade()
    print("\n".join(changes) if changes else "המסד כבר מעודכן.")


if __name__ == "__main__":
    main()
