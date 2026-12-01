"""
llm_engine.py

LLM orchestration layer. Reads structured data out of SQLite, formats it
into a plain-text prompt (never raw JSON), and sends it to Google Gemini
for physiological interpretation.

Uses the `google-genai` SDK: a `genai.Client(api_key=...)` constructed once
and reused, and `GenerateContentConfig` for the system instruction /
sampling params.
"""

import datetime as dt
import logging
import os

from google import genai
from google.genai import errors, types

import secrets_store
from db_setup import DB_PATH, get_connection
from garmin_sync import PR_TYPE_LABELS

logger = logging.getLogger(__name__)

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")

SYSTEM_PROMPT = (
    "You are an expert exercise physiologist. Use the provided metrics to "
    "evaluate the training load. Do not hallucinate data. If data is "
    "missing, state it."
)

_client = None


def _get_client() -> genai.Client:
    """Lazily construct a single shared client (reads GEMINI_API_KEY from env or Keychain)."""
    global _client
    if _client is None:
        api_key = secrets_store.get_secret("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError(
                "GEMINI_API_KEY not found in OS Keychain or environment. "
                "Run `python secrets_store.py setup` to configure it securely."
            )
        _client = genai.Client(api_key=api_key)
    return _client


def _fmt(value, unit: str = "") -> str:
    if value is None:
        return "Not available"
    return f"{value}{unit}"


def _format_seconds(value) -> str:
    """Render a duration in seconds as H:MM:SS / M:SS -- precomputed here so
    the LLM isn't left doing unit-conversion arithmetic on raw seconds."""
    if value is None:
        return "Not available"
    total_seconds = int(round(value))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def _format_body_battery(charged, drained) -> str:
    if charged is None and drained is None:
        return "Not available"
    return f"+{_fmt(charged)} charged / -{_fmt(drained)} drained"


# Kept in sync with garmin_sync._METRIC_COLUMNS -- excludes steps_goal and
# intensity_minutes_weekly_goal (static weekly targets, populated even on
# an otherwise-empty day; see the comment there).
_METRIC_COLUMNS = (
    "rhr",
    "hrv_status",
    "sleep_score",
    "training_readiness",
    "acute_load",
    "dsw_prompt",
    "body_battery_charged",
    "body_battery_drained",
    "stress_avg",
    "stress_max",
    "steps",
    "intensity_minutes_weekly",
)


def get_metrics_row(date_str: str, db_path: str = DB_PATH):
    """
    Return the raw daily_metrics row for date_str (a sqlite3.Row, column
    order: date, rhr, hrv_status, sleep_score, training_readiness,
    acute_load, dsw_prompt), or None if nothing has been synced yet.
    Exposed separately from build_daily_context so callers (e.g. the
    Telegram bot) can show a quick data-availability checklist without
    building the full LLM prompt.
    """
    with get_connection(db_path) as conn:
        return conn.execute(
            "SELECT * FROM daily_metrics WHERE date = ?", (date_str,)
        ).fetchone()


def resolve_metrics_date(requested_date: str, db_path: str = DB_PATH):
    """
    Return the date whose data should actually be used: requested_date
    itself if it has at least one populated metric, otherwise the most
    recent earlier date that does, otherwise None if nothing has ever
    synced.

    Garmin only computes RHR/HRV/sleep/readiness for a day *after* that
    night's sleep ends -- querying "today" before the watch has synced
    (e.g. just after midnight, or before waking up) legitimately returns
    an all-NULL row. Falling back to the last real reading (usually
    yesterday's) is far more useful than a wall of "not available".
    """
    row = get_metrics_row(requested_date, db_path)
    if row is not None and any(row[col] is not None for col in _METRIC_COLUMNS):
        return requested_date

    with get_connection(db_path) as conn:
        fallback = conn.execute(
            f"""
            SELECT * FROM daily_metrics
            WHERE date <= ?
              AND ({" OR ".join(f"{col} IS NOT NULL" for col in _METRIC_COLUMNS)})
            ORDER BY date DESC
            LIMIT 1
            """,
            (requested_date,),
        ).fetchone()
    return fallback["date"] if fallback else None


def get_upcoming_races(db_path: str = DB_PATH, as_of: str = None):
    """Return future is_race=1 events on or after as_of (default: today), soonest first."""
    as_of = as_of or dt.date.today().isoformat()
    with get_connection(db_path) as conn:
        return conn.execute(
            "SELECT * FROM events WHERE is_race = 1 AND date >= ? ORDER BY date ASC",
            (as_of,),
        ).fetchall()


def build_daily_context(date_str: str, db_path: str = DB_PATH) -> str:
    """
    Query the most recent daily_metrics row available on or before
    date_str (see resolve_metrics_date) plus recent activity history, and
    format it into a structured text block for the LLM. Deliberately not
    JSON -- the system prompt asks Gemini to reason over the data, and
    plain labeled text keeps that reasoning grounded and auditable.
    """
    effective_date = resolve_metrics_date(date_str, db_path)
    if effective_date is None:
        return (
            "No daily metrics have ever been synced. Data is missing -- "
            "run /dataupdate first."
        )

    metrics = get_metrics_row(effective_date, db_path)
    with get_connection(db_path) as conn:
        recent_activities = conn.execute(
            """
            SELECT date, type, duration_mins, aerobic_te, anaerobic_te
            FROM activities
            ORDER BY date DESC
            LIMIT 7
            """
        ).fetchall()

    date_note = (
        ""
        if effective_date == date_str
        else f" (most recent available -- {date_str} hasn't synced yet)"
    )
    lines = [
        f"Date: {metrics['date']}{date_note}",
        f"Resting Heart Rate: {_fmt(metrics['rhr'], ' bpm')}",
        f"HRV Status: {_fmt(metrics['hrv_status'])}",
        f"Sleep Score: {_fmt(metrics['sleep_score'])}",
        f"Training Readiness: {_fmt(metrics['training_readiness'])}",
        f"Acute Training Load: {_fmt(metrics['acute_load'])}",
        f"Garmin Readiness Feedback: {_fmt(metrics['dsw_prompt'])}",
        f"Body Battery: {_format_body_battery(metrics['body_battery_charged'], metrics['body_battery_drained'])}",
        f"Stress (0-100 scale): avg {_fmt(metrics['stress_avg'])}, max {_fmt(metrics['stress_max'])}",
        f"Steps: {_fmt(metrics['steps'])} / {_fmt(metrics['steps_goal'], ' goal')}",
        f"Intensity Minutes (week-to-date): {_fmt(metrics['intensity_minutes_weekly'])} / "
        f"{_fmt(metrics['intensity_minutes_weekly_goal'], ' goal')}",
        "",
        "Last 7 logged activities (most recent first):",
    ]

    if recent_activities:
        for act in recent_activities:
            lines.append(
                f"  - {act['date']} | {_fmt(act['type'])} | "
                f"{_fmt(act['duration_mins'], ' min')} | "
                f"Aerobic TE: {_fmt(act['aerobic_te'])} | "
                f"Anaerobic TE: {_fmt(act['anaerobic_te'])}"
            )
    else:
        lines.append("  Not available")

    return "\n".join(lines)


def build_full_context(db_path: str = DB_PATH, days: int = 30, activity_limit: int = 30) -> str:
    """
    Broader history for open-ended questions ("how has my sleep trended",
    "what's my running PR") -- build_daily_context only covers one day
    plus 7 activities, which isn't enough to answer questions about
    trends or the athlete's full training picture.
    """
    with get_connection(db_path) as conn:
        metrics_rows = conn.execute(
            "SELECT * FROM daily_metrics ORDER BY date DESC LIMIT ?", (days,)
        ).fetchall()
        activity_rows = conn.execute(
            "SELECT * FROM activities ORDER BY date DESC LIMIT ?", (activity_limit,)
        ).fetchall()
        race_row = conn.execute(
            "SELECT * FROM race_predictions ORDER BY date DESC LIMIT 1"
        ).fetchone()
        pr_rows = conn.execute("SELECT * FROM personal_records ORDER BY type_id").fetchall()
        event_rows = conn.execute("SELECT * FROM events ORDER BY date ASC").fetchall()

    if not metrics_rows and not activity_rows:
        return "No data has been synced yet. Data is missing -- run /dataupdate first."

    lines = [f"Daily wellness metrics, last {len(metrics_rows)} days (most recent first):"]
    for m in metrics_rows:
        lines.append(
            f"  {m['date']}: RHR {_fmt(m['rhr'], ' bpm')}, HRV {_fmt(m['hrv_status'])}, "
            f"Sleep {_fmt(m['sleep_score'])}, Readiness {_fmt(m['training_readiness'])}, "
            f"Acute Load {_fmt(m['acute_load'])}, Body Battery "
            f"{_format_body_battery(m['body_battery_charged'], m['body_battery_drained'])}, "
            f"Stress avg {_fmt(m['stress_avg'])}, Steps {_fmt(m['steps'])}, "
            f"Readiness Feedback: {_fmt(m['dsw_prompt'])}"
        )

    lines.append("")
    lines.append(f"Logged activities, last {len(activity_rows)} (most recent first):")
    for a in activity_rows:
        lines.append(
            f"  {a['date']} | {_fmt(a['type'])} | {_fmt(a['duration_mins'], ' min')} | "
            f"Aerobic TE {_fmt(a['aerobic_te'])} | Anaerobic TE {_fmt(a['anaerobic_te'])}"
        )

    lines.append("")
    if race_row:
        lines.append(f"Garmin race time predictions (as of {race_row['date']}):")
        lines.append(f"  5K: {_format_seconds(race_row['time_5k_sec'])}")
        lines.append(f"  10K: {_format_seconds(race_row['time_10k_sec'])}")
        lines.append(f"  Half Marathon: {_format_seconds(race_row['time_half_marathon_sec'])}")
        lines.append(f"  Marathon: {_format_seconds(race_row['time_marathon_sec'])}")
    else:
        lines.append("Garmin race time predictions: Not available")

    lines.append("")
    if pr_rows:
        lines.append(
            "Personal records (note: the unit for 'Unlabeled Garmin record "
            "type' entries is unknown -- don't assume seconds/meters/steps):"
        )
        for pr in pr_rows:
            is_known_time_pr = pr["type_id"] in PR_TYPE_LABELS
            label = PR_TYPE_LABELS.get(
                pr["type_id"], f"Unlabeled Garmin record type {pr['type_id']}"
            )
            raw_value = pr["value"]
            value_str = (
                _format_seconds(raw_value)
                if is_known_time_pr
                else _fmt(round(raw_value, 2) if raw_value is not None else None)
            )
            lines.append(
                f"  {label}: {value_str} -- {_fmt(pr['activity_type'])} on {_fmt(pr['pr_date'])}"
            )
    else:
        lines.append("Personal records: Not available")

    lines.append("")
    if event_rows:
        today = dt.date.today().isoformat()
        lines.append("Calendar events (from Garmin Connect):")
        for e in event_rows:
            tag = "RACE" if e["is_race"] else "event"
            when = "past" if e["date"] < today else "upcoming"
            lines.append(
                f"  {e['date']} [{tag}, {when}] {_fmt(e['title'])} -- "
                f"{_fmt(e['distance_km'], ' km')}, {_fmt(e['location'])}, "
                f"start {_fmt(e['start_time'])} {_fmt(e['timezone'])}"
            )
    else:
        lines.append("Calendar events: Not available")

    return "\n".join(lines)


def answer_question(question: str, db_path: str = DB_PATH) -> str:
    """Answer an open-ended question grounded in everything the bot has stored."""
    context = build_full_context(db_path)
    prompt = (
        f"{context}\n\n"
        f"The athlete asks: {question}\n\n"
        "Answer using only the data above. If something needed to answer "
        "isn't present in the data, say so explicitly rather than guessing."
    )
    return ask_llm(prompt)


def ask_llm(user_prompt: str, system_prompt: str = SYSTEM_PROMPT) -> str:
    """Send a structured prompt to Gemini and return its plain-text reply."""
    client = _get_client()
    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.3,
            ),
        )
    except errors.ClientError as exc:
        if exc.code == 429:
            logger.exception("Gemini rate limit hit")
            return "The coaching model is rate-limited right now -- try again shortly."
        logger.exception("Gemini client error")
        return f"Sorry, the coaching model rejected the request ({exc.code})."
    except errors.ServerError as exc:
        logger.exception("Gemini server error")
        return f"Sorry, the coaching model is having issues right now ({exc.code})."
    except errors.APIError as exc:
        logger.exception("Gemini API error")
        return f"Sorry, the coaching model returned an error ({exc.code})."

    text = (response.text or "").strip()
    return text or "The model didn't return a text response."


def explain_dsw(date_str: str, db_path: str = DB_PATH) -> str:
    """
    Ask Gemini to explain the physiological reasoning behind today's Garmin
    Daily Suggested Workout. Garmin doesn't expose the DSW text itself via
    API, so the prompt is explicit that "Garmin Readiness Feedback" is the
    underlying signal DSW is generated from, not the DSW prescription
    itself -- keeps the model from claiming it read a workout it didn't.
    """
    context = build_daily_context(date_str, db_path)
    prompt = (
        f"{context}\n\n"
        "Explain the physiological reasoning behind today's Daily Suggested "
        "Workout. Note: the exact DSW text isn't available here -- reason "
        "from the 'Garmin Readiness Feedback' line and the other metrics "
        "above, which is the underlying signal Garmin's suggestion is based on."
    )
    return ask_llm(prompt)


def swap_workout(requested_activity: str, date_str: str, db_path: str = DB_PATH) -> str:
    """Ask Gemini for an equivalent workout in a different activity/discipline."""
    context = build_daily_context(date_str, db_path)
    prompt = (
        f"{context}\n\n"
        f"The athlete wants to substitute today's plan with: {requested_activity}. "
        "Using the training status above, calculate an equivalent workout for "
        f"'{requested_activity}' that matches the intended training stimulus "
        "(duration, intensity, and target training effect)."
    )
    return ask_llm(prompt)
