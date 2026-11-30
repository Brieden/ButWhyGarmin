"""
db_setup.py

Owns the local SQLite schema for the Garmin coaching bot: table
definitions, a shared connection helper, and the one-time init routine.
Every other module reads/writes through `get_connection()` so connection
settings (row factory, commit/rollback behavior) live in exactly one place.

Run directly to (re)create the database:

    python db_setup.py
"""

import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.getenv("DATABASE_PATH", "garmin_data.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_metrics (
    date                          TEXT PRIMARY KEY,  -- YYYY-MM-DD
    rhr                           INTEGER,            -- resting heart rate (bpm)
    hrv_status                    TEXT,               -- e.g. BALANCED / UNBALANCED / LOW
    sleep_score                   INTEGER,
    training_readiness            INTEGER,
    acute_load                    REAL,
    dsw_prompt                    TEXT,               -- Garmin readiness-feedback summary (see garmin_sync.py)
    body_battery_charged          INTEGER,            -- energy gained (0-100 scale points)
    body_battery_drained          INTEGER,            -- energy spent
    stress_avg                    INTEGER,            -- avg all-day stress level (0-100)
    stress_max                    INTEGER,            -- max all-day stress level (0-100)
    steps                         INTEGER,
    steps_goal                    INTEGER,
    intensity_minutes_weekly      INTEGER,            -- weighted moderate+2x vigorous, week-to-date
    intensity_minutes_weekly_goal INTEGER
);

CREATE TABLE IF NOT EXISTS activities (
    activity_id     INTEGER PRIMARY KEY,
    date            TEXT NOT NULL,              -- YYYY-MM-DD, derived from startTimeLocal
    type            TEXT,
    duration_mins   REAL,
    aerobic_te      REAL,
    anaerobic_te    REAL
);

CREATE INDEX IF NOT EXISTS idx_activities_date ON activities (date);

-- Garmin's rolling race time predictions (5K/10K/half/full marathon),
-- refreshed on every sync. One row per date they were computed on.
CREATE TABLE IF NOT EXISTS race_predictions (
    date                    TEXT PRIMARY KEY,
    time_5k_sec             REAL,
    time_10k_sec            REAL,
    time_half_marathon_sec  REAL,
    time_marathon_sec       REAL
);

-- Garmin Connect's own personal records. type_id is Garmin's internal,
-- undocumented category code (see garmin_sync.py PR_TYPE_LABELS for the
-- subset we can confidently label -- running race-time PRs -- everything
-- else is kept with its raw type_id rather than a guessed label).
CREATE TABLE IF NOT EXISTS personal_records (
    id             INTEGER PRIMARY KEY,   -- Garmin's own PR id
    type_id        INTEGER NOT NULL,
    activity_id    INTEGER,
    activity_name  TEXT,
    activity_type  TEXT,
    value          REAL,                  -- unit depends on type_id (seconds, meters, steps, ...)
    pr_date        TEXT                   -- YYYY-MM-DD the record was set
);

-- Garmin Connect calendar events (races entered manually, or via a
-- training plan) pulled from the scheduled-workouts calendar.
-- activity_type is resolved via Garmin's own get_activity_types()
-- reference list -- safe to trust, unlike personal_records.type_id.
CREATE TABLE IF NOT EXISTS events (
    id             INTEGER PRIMARY KEY,  -- Garmin's own calendar item id
    title          TEXT,
    date           TEXT,                 -- YYYY-MM-DD
    start_time     TEXT,                 -- e.g. "10:00", local to timezone below
    timezone       TEXT,
    location       TEXT,
    activity_type  TEXT,
    distance_km    REAL,
    is_race        INTEGER               -- 0/1
);
"""

# Columns added after the initial release. SQLite's ALTER TABLE has no
# "ADD COLUMN IF NOT EXISTS" (only newer Postgres/MySQL do) -- so existing
# databases are migrated by checking PRAGMA table_info() in Python and
# only adding what's actually missing. No-ops on a fresh DB (CREATE TABLE
# above already includes these columns).
_NEW_DAILY_METRICS_COLUMNS = {
    "body_battery_charged": "INTEGER",
    "body_battery_drained": "INTEGER",
    "stress_avg": "INTEGER",
    "stress_max": "INTEGER",
    "steps": "INTEGER",
    "steps_goal": "INTEGER",
    "intensity_minutes_weekly": "INTEGER",
    "intensity_minutes_weekly_goal": "INTEGER",
}


def _migrate_daily_metrics(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(daily_metrics)")}
    for column, col_type in _NEW_DAILY_METRICS_COLUMNS.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE daily_metrics ADD COLUMN {column} {col_type}")


@contextmanager
def get_connection(db_path: str = DB_PATH):
    """
    Yield a SQLite connection configured with a Row factory (dict-like
    column access). Commits on clean exit, rolls back and re-raises on
    error, always closes. Every module should go through this instead of
    calling sqlite3.connect() directly.
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str = DB_PATH) -> None:
    """Create all tables if they don't exist yet, and migrate older databases."""
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA)
        _migrate_daily_metrics(conn)


if __name__ == "__main__":
    init_db()
    print(f"Database initialized at {DB_PATH}")
