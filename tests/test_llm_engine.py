import db_setup
import llm_engine


def _insert_metrics(db_path, date, **values):
    columns = ["date", *values]
    placeholders = ", ".join("?" for _ in columns)
    with db_setup.get_connection(db_path) as conn:
        conn.execute(
            f"INSERT INTO daily_metrics ({', '.join(columns)}) VALUES ({placeholders})",
            [date, *values.values()],
        )


def test_format_seconds():
    assert llm_engine._format_seconds(None) == "Not available"
    assert llm_engine._format_seconds(59.6) == "1:00"
    assert llm_engine._format_seconds(1500) == "25:00"
    assert llm_engine._format_seconds(3725) == "1:02:05"


def test_resolve_date_uses_requested_day_when_it_has_data(db_path):
    _insert_metrics(db_path, "2026-03-02", rhr=48)
    assert llm_engine.resolve_metrics_date("2026-03-02", db_path) == "2026-03-02"


def test_resolve_date_falls_back_to_last_day_with_data(db_path):
    _insert_metrics(db_path, "2026-03-01", rhr=48)
    # Today exists but only has static goals -> counts as "not synced yet".
    _insert_metrics(db_path, "2026-03-02", steps_goal=10000)
    assert llm_engine.resolve_metrics_date("2026-03-02", db_path) == "2026-03-01"


def test_resolve_date_returns_none_for_empty_db(db_path):
    assert llm_engine.resolve_metrics_date("2026-03-02", db_path) is None


def test_daily_context_marks_missing_data(db_path):
    _insert_metrics(db_path, "2026-03-01", rhr=48)
    context = llm_engine.build_daily_context("2026-03-02", db_path)
    assert "Resting Heart Rate: 48 bpm" in context
    assert "hasn't synced yet" in context
    assert "Sleep Score: Not available" in context


def test_daily_context_on_empty_db(db_path):
    assert "run /dataupdate" in llm_engine.build_daily_context("2026-03-02", db_path)


def test_upcoming_races_only_returns_future_races(db_path):
    with db_setup.get_connection(db_path) as conn:
        conn.executemany(
            "INSERT INTO events (id, title, date, is_race) VALUES (?, ?, ?, ?)",
            [
                (1, "Past race", "2026-01-01", 1),
                (2, "Future workout", "2026-06-01", 0),
                (3, "Later race", "2026-09-01", 1),
                (4, "Next race", "2026-05-01", 1),
            ],
        )
    races = llm_engine.get_upcoming_races(db_path, as_of="2026-03-01")
    assert [r["title"] for r in races] == ["Next race", "Later race"]
