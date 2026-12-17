"""Connection to the SQLite database.

Usage from other parts of the server:

    from db.database import connect

    with connect() as conn:
        rooms = conn.execute("SELECT * FROM rooms WHERE floor = ?", (1,)).fetchall()
        for room in rooms:
            print(room["id"], room["floor"])

Inside "with connect()" changes are saved (commit) at the end,
and if there was an error nothing is saved.
"""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_DIR = Path(__file__).resolve().parent
SCHEMA_FILE = DB_DIR / "schema.sql"
# The database file is backend/aklima.db (ignored by git, every member has her own copy).
# The AKLIMA_DB environment variable can point somewhere else (the tests use it).
DEFAULT_DB_PATH = DB_DIR.parent / "aklima.db"


def db_path():
    return Path(os.environ.get("AKLIMA_DB", DEFAULT_DB_PATH))


def get_connection(path=None):
    """Open a connection. Rows can be read by column name: row["id"]. Remember to close it."""
    conn = sqlite3.connect(path or db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def connect(path=None):
    """Open a connection, save at the end (or undo on error), and always close it."""
    conn = get_connection(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_tables(path=None):
    """Delete the database file (if it exists) and create all the tables, empty."""
    path = Path(path or db_path())
    if path.exists():
        path.unlink()
    with connect(path) as conn:
        conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
    return path
