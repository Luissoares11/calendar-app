import sqlite3
import os
from contextlib import contextmanager
from pathlib import Path

DATABASE_PATH = os.getenv("DATABASE_PATH")
if not DATABASE_PATH:
    raise ValueError("DATABASE_PATH environment variable is not set. Check your .env file.")


def init_db():
    """Initialize the SQLite database with the events table."""
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DATABASE_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")

        # Create events table
        con.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                type TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                notes TEXT DEFAULT '',
                recurrence TEXT DEFAULT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # University classes, kept apart from events so they stay off the calendar page
        con.execute("""
            CREATE TABLE IF NOT EXISTS schedule_classes (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                course_code TEXT NOT NULL,
                start TEXT NOT NULL,
                end TEXT NOT NULL,
                day TEXT NOT NULL,
                location TEXT DEFAULT '',
                teacher TEXT DEFAULT ''
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_schedule_day ON schedule_classes (day)")

        # Calendar feeds (e.g. VLR match schedules) that are re-fetched on a timer
        con.execute("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                url TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL DEFAULT 'valorant',
                last_fetched_at TEXT,
                last_status TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Added after the first release: add missing columns to existing databases
        columns = {row[1] for row in con.execute("PRAGMA table_info(events)")}
        if "is_task" not in columns:
            con.execute("ALTER TABLE events ADD COLUMN is_task INTEGER NOT NULL DEFAULT 0")
        if "completed" not in columns:
            con.execute("ALTER TABLE events ADD COLUMN completed INTEGER NOT NULL DEFAULT 0")
        if "subscription_id" not in columns:
            con.execute("ALTER TABLE events ADD COLUMN subscription_id INTEGER REFERENCES subscriptions(id)")
        if "external_uid" not in columns:
            con.execute("ALTER TABLE events ADD COLUMN external_uid TEXT")
        # One row per imported match per subscription; manual events (NULL uid) are unaffected
        con.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_events_external "
            "ON events (subscription_id, external_uid) WHERE external_uid IS NOT NULL"
        )

        con.commit()


@contextmanager
def _conn():
    """Context manager for database connections with row factory."""
    con = sqlite3.connect(DATABASE_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
