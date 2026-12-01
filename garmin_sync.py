"""
garmin_sync.py

Ingestion module: authenticates against Garmin Connect and performs a
delta sync into the local SQLite database.

  * Activities are synced by walking the activity feed newest-first and
    stopping as soon as an already-known activity_id is seen.
  * Daily wellness metrics (RHR, HRV status, sleep score, training
    readiness, acute load, readiness feedback) are refreshed for today's
    date on every sync. Note: Garmin's actual "Daily Suggested Workout"
    text has no documented API endpoint (confirmed by probing several
    candidate paths -- all 404), so the `dsw_prompt` column stores a
    readiness-feedback summary (level, score, feedback code, recovery
    time) instead -- the real signal DSW is generated from.

All Garmin field extraction is defensive: python-garminconnect wraps an
unofficial, undocumented API, and Garmin is free to reshape any response
at any time. A failure to parse one metric logs a warning and stores NULL
for that field rather than aborting the whole sync.
"""

import datetime as dt
import logging
import os

from garminconnect import Garmin

try:
    from garminconnect import (
        GarminConnectAuthenticationError,
        GarminConnectConnectionError,
        GarminConnectTooManyRequestsError,
    )
except ImportError:  # pragma: no cover - defensive import for older/newer versions
    GarminConnectAuthenticationError = GarminConnectConnectionError = (
        GarminConnectTooManyRequestsError
    ) = Exception

import secrets_store
from db_setup import DB_PATH, get_connection

logger = logging.getLogger(__name__)

TOKEN_STORE = os.path.expanduser(os.getenv("GARMIN_TOKEN_STORE", "~/.garminconnect"))
BATCH_SIZE = 25
# Safety cap on activities pulled in a single run so an empty database
# (first-ever sync) can't turn into an unbounded loop against Garmin's API.
MAX_ACTIVITIES_PER_SYNC = 500
# How many recent days to check for missing daily_metrics on every sync.
# Garmin only computes RHR/HRV/sleep/readiness for "today" *after* that
# night's sleep ends, so a same-day sync legitimately gets an all-NULL
# row -- without this, there'd be no real historical data to fall back to
# (see llm_engine.resolve_metrics_date) until a day later. Each day is
# only re-fetched if it's still missing real data, so this costs nothing
# once the backlog is filled in.
BACKFILL_DAYS = 7

# Used to decide "does this day have real data" (skip re-fetching /
# fall back to an earlier day). Deliberately excludes steps_goal and
# intensity_minutes_weekly_goal: those are static weekly targets from the
# user's Garmin settings, populated even on a day with zero actual
# measurements -- including them would make an all-empty day look synced.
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


class GarminSyncError(Exception):
    """Raised for any unrecoverable failure talking to Garmin Connect."""


def _prompt_mfa() -> str:
    code = os.getenv("GARMIN_MFA_CODE")
    if code:
        return code
    return input("Enter Garmin Connect MFA code: ")


def _resolve_token_store() -> str:
    return os.path.expanduser(os.getenv("GARMIN_TOKEN_STORE") or TOKEN_STORE)


def get_client() -> Garmin:
    """Authenticate against Garmin Connect, resuming a cached session if possible."""
    email = secrets_store.get_secret("GARMIN_EMAIL")
    password = secrets_store.get_secret("GARMIN_PASSWORD")
    token_store = _resolve_token_store()

    client = Garmin(email=email, password=password, prompt_mfa=_prompt_mfa)
    try:
        # login() tries to resume tokens from token_store first without needing
        # email/password; only falls back to a full credential (+ MFA) login if
        # cached tokens are missing or rejected.
        client.login(token_store)
    except (GarminConnectAuthenticationError, GarminConnectConnectionError) as exc:
        if not email or not password:
            raise GarminSyncError(
                "Garmin Connect session is missing or expired and no credentials are stored. "
                "Run `python secrets_store.py garmin-login` to authenticate interactively."
            ) from exc
        raise GarminSyncError(f"Garmin Connect login failed: {exc}") from exc
    return client


# --------------------------------------------------------------------------
# Activities
# --------------------------------------------------------------------------


def _get_last_known_activity_id(db_path: str):
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT MAX(activity_id) AS max_id FROM activities").fetchone()
    return row["max_id"] if row else None


def _extract_activity_row(activity: dict):
    activity_id = activity.get("activityId")
    start_time = activity.get("startTimeLocal") or ""
    date = start_time.split(" ")[0] if start_time else None
    activity_type = (activity.get("activityType") or {}).get("typeKey")
    duration_seconds = activity.get("duration")
    duration_mins = round(duration_seconds / 60.0, 2) if duration_seconds is not None else None
    aerobic_te = activity.get("aerobicTrainingEffect")
    anaerobic_te = activity.get("anaerobicTrainingEffect")
    return (activity_id, date, activity_type, duration_mins, aerobic_te, anaerobic_te)


def sync_activities(client: Garmin, db_path: str = DB_PATH) -> int:
    """
    Pull new activities newest-first, stopping at the most recent
    activity_id already stored. Returns the number of new rows inserted.
    """
    last_id = _get_last_known_activity_id(db_path)
    logger.info("Activity delta sync starting. Last known activity_id=%s", last_id)

    new_rows = []
    start = 0
    found_existing = False

    while not found_existing and start < MAX_ACTIVITIES_PER_SYNC:
        try:
            batch = client.get_activities(start, BATCH_SIZE)
        except GarminConnectTooManyRequestsError as exc:
            logger.warning("Rate limited while paging activities: %s", exc)
            break
        if not batch:
            break

        for activity in batch:
            activity_id = activity.get("activityId")
            if activity_id is None:
                continue
            if last_id is not None and activity_id == last_id:
                found_existing = True
                break
            new_rows.append(_extract_activity_row(activity))

        start += BATCH_SIZE

    if not found_existing and last_id is not None:
        logger.warning(
            "Hit the %d-activity safety cap without finding activity_id %s; "
            "some older history may still be missing.",
            MAX_ACTIVITIES_PER_SYNC,
            last_id,
        )

    if new_rows:
        with get_connection(db_path) as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO activities
                    (activity_id, date, type, duration_mins, aerobic_te, anaerobic_te)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                new_rows,
            )

    logger.info("Activity delta sync complete: %d new activities stored.", len(new_rows))
    return len(new_rows)


# --------------------------------------------------------------------------
# Daily wellness metrics
# --------------------------------------------------------------------------


def _safe_fetch(fn, *args, label: str):
    try:
        return fn(*args)
    except Exception:
        logger.exception("Failed to fetch %s from Garmin Connect", label)
        return None


def _extract_rhr(client, date_str):
    data = _safe_fetch(client.get_heart_rates, date_str, label="resting heart rate")
    return data.get("restingHeartRate") if data else None


def _extract_hrv_status(client, date_str):
    data = _safe_fetch(client.get_hrv_data, date_str, label="HRV")
    if not data:
        return None
    return (data.get("hrvSummary") or {}).get("status")


def _extract_sleep_score(client, date_str):
    data = _safe_fetch(client.get_sleep_data, date_str, label="sleep")
    if not data:
        return None
    daily = data.get("dailySleepDTO") or {}
    overall = (daily.get("sleepScores") or {}).get("overall") or {}
    return overall.get("value")


def _none_if_negative(value):
    """
    Garmin uses -1/-2 sentinels for "not measured" on some fields (a
    well-documented quirk, most commonly seen on stress). Treat those as
    missing rather than storing a nonsensical negative reading.
    """
    return value if (value is None or value >= 0) else None


def _extract_body_battery(client, date_str):
    data = _safe_fetch(client.get_body_battery, date_str, date_str, label="body battery")
    if not data or not isinstance(data, list):
        return None, None
    entry = data[0]
    return entry.get("charged"), entry.get("drained")


def _extract_stress(client, date_str):
    data = _safe_fetch(client.get_stress_data, date_str, label="stress")
    if not data:
        return None, None
    return (
        _none_if_negative(data.get("avgStressLevel")),
        _none_if_negative(data.get("maxStressLevel")),
    )


def _extract_steps(client, date_str):
    data = _safe_fetch(client.get_daily_steps, date_str, date_str, label="steps")
    if not data or not isinstance(data, list):
        return None, None
    entry = data[0]
    return entry.get("totalSteps"), entry.get("stepGoal")


def _extract_intensity_minutes(client, date_str):
    data = _safe_fetch(client.get_intensity_minutes_data, date_str, label="intensity minutes")
    if not data:
        return None, None
    return data.get("weeklyTotal"), data.get("weekGoal")


def _extract_readiness_fields(readiness_data):
    """
    Pull training readiness score, acute training load, AND a readiness
    "why" summary out of a single get_training_readiness() call.

    Confirmed against real payloads: Garmin returns a *list* of same-day
    readings (recalculated on wake-up, after exercise, and periodically in
    real time) -- index 0 is the most recent. Both `score` and `acuteLoad`
    live on that same object; there is no separate acute-load endpoint.

    Garmin's actual "Daily Suggested Workout" text has no stable,
    documented endpoint in python-garminconnect (confirmed: every guessed
    path 404s), so rather than keep probing private URLs, we reconstruct
    the closest available proxy from Garmin's own readiness feedback codes
    -- this is literally the signal DSW is generated from.

    Returns (score, acute_load, readiness_summary), each None if the day
    has no reading yet (e.g. queried before the watch has synced).
    """
    if not isinstance(readiness_data, list) or not readiness_data:
        return None, None, None

    latest = readiness_data[0]
    score = latest.get("score")
    acute_load = latest.get("acuteLoad")

    level = latest.get("level")
    feedback_short = (latest.get("feedbackShort") or "").replace("_", " ").title()
    recovery_minutes = latest.get("recoveryTime")
    recovery_str = (
        f", {recovery_minutes / 60:.1f}h recovery remaining"
        if recovery_minutes is not None
        else ""
    )
    readiness_summary = (
        f"{level} readiness ({score}/100) -- {feedback_short}{recovery_str}"
        if level and feedback_short
        else None
    )
    return score, acute_load, readiness_summary


def sync_daily_metrics(client: Garmin, db_path: str = DB_PATH, date_str: str = None) -> tuple:
    """Fetch and upsert today's (or a given date's) wellness metrics."""
    date_str = date_str or dt.date.today().isoformat()

    readiness_data = _safe_fetch(
        client.get_training_readiness, date_str, label="training readiness"
    )
    training_readiness, acute_load, readiness_summary = _extract_readiness_fields(
        readiness_data
    )
    if training_readiness is None:
        logger.info("No training readiness reading available yet for %s", date_str)

    body_battery_charged, body_battery_drained = _extract_body_battery(client, date_str)
    stress_avg, stress_max = _extract_stress(client, date_str)
    steps, steps_goal = _extract_steps(client, date_str)
    im_weekly, im_weekly_goal = _extract_intensity_minutes(client, date_str)

    row = (
        date_str,
        _extract_rhr(client, date_str),
        _extract_hrv_status(client, date_str),
        _extract_sleep_score(client, date_str),
        training_readiness,
        acute_load,
        readiness_summary,
        body_battery_charged,
        body_battery_drained,
        stress_avg,
        stress_max,
        steps,
        steps_goal,
        im_weekly,
        im_weekly_goal,
    )

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO daily_metrics
                (date, rhr, hrv_status, sleep_score, training_readiness, acute_load, dsw_prompt,
                 body_battery_charged, body_battery_drained, stress_avg, stress_max,
                 steps, steps_goal, intensity_minutes_weekly, intensity_minutes_weekly_goal)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                rhr=excluded.rhr,
                hrv_status=excluded.hrv_status,
                sleep_score=excluded.sleep_score,
                training_readiness=excluded.training_readiness,
                acute_load=excluded.acute_load,
                dsw_prompt=excluded.dsw_prompt,
                body_battery_charged=excluded.body_battery_charged,
                body_battery_drained=excluded.body_battery_drained,
                stress_avg=excluded.stress_avg,
                stress_max=excluded.stress_max,
                steps=excluded.steps,
                steps_goal=excluded.steps_goal,
                intensity_minutes_weekly=excluded.intensity_minutes_weekly,
                intensity_minutes_weekly_goal=excluded.intensity_minutes_weekly_goal
            """,
            row,
        )

    logger.info("Daily metrics upserted for %s", date_str)
    return row


# --------------------------------------------------------------------------
# Race predictions & personal records
# --------------------------------------------------------------------------


def sync_race_predictions(client: Garmin, db_path: str = DB_PATH):
    """
    Upsert Garmin's current rolling race-time predictions (5K/10K/half/
    full marathon, in seconds), keyed by the date Garmin computed them on
    -- these refresh periodically, not necessarily daily.
    """
    data = _safe_fetch(client.get_race_predictions, label="race predictions")
    if not data:
        return None

    date_str = data.get("calendarDate") or dt.date.today().isoformat()
    row = (
        date_str,
        data.get("time5K"),
        data.get("time10K"),
        data.get("timeHalfMarathon"),
        data.get("timeMarathon"),
    )
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO race_predictions
                (date, time_5k_sec, time_10k_sec, time_half_marathon_sec, time_marathon_sec)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                time_5k_sec=excluded.time_5k_sec,
                time_10k_sec=excluded.time_10k_sec,
                time_half_marathon_sec=excluded.time_half_marathon_sec,
                time_marathon_sec=excluded.time_marathon_sec
            """,
            row,
        )
    logger.info("Race predictions upserted for %s", date_str)
    return row


# Garmin's PR type_id is an internal, undocumented category code -- these
# are the ones confirmed against this project's own account data (running
# activities whose `value` is a plausible time-in-seconds for the
# distance). Every other type_id is stored with its raw code rather than
# a guessed label, so nothing here claims more certainty than it has.
PR_TYPE_LABELS = {
    1: "Fastest 1km",
    2: "Fastest 1 mile",
    3: "Fastest 5K",
    4: "Fastest 10K",
}


def sync_personal_records(client: Garmin, db_path: str = DB_PATH) -> int:
    """Upsert Garmin Connect's personal-record list (small, changes rarely)."""
    records = _safe_fetch(client.get_personal_record, label="personal records")
    if not records:
        return 0

    rows = []
    for pr in records:
        date_source = (
            pr.get("activityStartDateTimeLocalFormatted")
            or pr.get("prStartTimeLocalFormatted")
            or pr.get("prStartTimeGmtFormatted")
            or ""
        )
        pr_date = date_source[:10] or None
        rows.append(
            (
                pr.get("id"),
                pr.get("typeId"),
                pr.get("activityId"),
                pr.get("activityName"),
                pr.get("activityType"),
                pr.get("value"),
                pr_date,
            )
        )

    with get_connection(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO personal_records
                (id, type_id, activity_id, activity_name, activity_type, value, pr_date)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                type_id=excluded.type_id,
                activity_id=excluded.activity_id,
                activity_name=excluded.activity_name,
                activity_type=excluded.activity_type,
                value=excluded.value,
                pr_date=excluded.pr_date
            """,
            rows,
        )
    logger.info("%d personal records upserted", len(rows))
    return len(rows)


# --------------------------------------------------------------------------
# Calendar events (races)
# --------------------------------------------------------------------------

# How many months ahead to scan the scheduled-workouts calendar for events.
# Small and bounded -- a race scheduled further out just gets picked up as
# this rolling window reaches it on a later sync.
EVENTS_MONTHS_AHEAD = 6

# meter/mile/yard -> kilometer. Anything else is left unconverted (None)
# rather than guessed, since a wrong distance is worse than a missing one.
_DISTANCE_TO_KM = {"kilometer": 1.0, "meter": 0.001, "mile": 1.609344, "yard": 0.0009144}


def _distance_km(completion_target: dict):
    if not completion_target:
        return None
    value = completion_target.get("value")
    unit = completion_target.get("unit")
    if value is None or unit not in _DISTANCE_TO_KM:
        return None
    return round(value * _DISTANCE_TO_KM[unit], 2)


def _fetch_activity_type_labels(client: Garmin) -> dict:
    """
    Garmin's own canonical activity-type reference list (id -> typeKey,
    e.g. 6 -> 'trail_running'). Safe to trust as a label source, unlike
    personal_records.type_id -- this is Garmin's own documented mapping,
    not something we're guessing at.
    """
    types = _safe_fetch(client.get_activity_types, label="activity types")
    if not types:
        return {}
    return {t.get("typeId"): t.get("typeKey") for t in types if t.get("typeId") is not None}


def sync_events(client: Garmin, db_path: str = DB_PATH, months_ahead: int = EVENTS_MONTHS_AHEAD) -> int:
    """
    Sync calendar events (races) from Garmin's scheduled-workouts
    calendar, scanning the current month plus `months_ahead` months
    forward. Only itemType == "event" entries are kept -- itemType ==
    "workout" entries are individual training-plan workouts, not
    competitions.
    """
    type_labels = _fetch_activity_type_labels(client)

    year, month = dt.date.today().year, dt.date.today().month
    rows = []
    for _ in range(months_ahead + 1):
        data = _safe_fetch(
            client.get_scheduled_workouts, year, month, label=f"scheduled workouts {year}-{month:02d}"
        )
        if data:
            for item in data.get("calendarItems", []):
                if item.get("itemType") != "event":
                    continue
                event_time = item.get("eventTimeLocal") or {}
                rows.append(
                    (
                        item.get("id"),
                        item.get("title"),
                        item.get("date"),
                        event_time.get("startTimeHhMm"),
                        event_time.get("timeZoneId"),
                        item.get("location"),
                        type_labels.get(item.get("activityTypeId"), f"type_{item.get('activityTypeId')}"),
                        _distance_km(item.get("completionTarget")),
                        1 if item.get("isRace") else 0,
                    )
                )
        month += 1
        if month > 12:
            month = 1
            year += 1

    if not rows:
        return 0

    with get_connection(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO events
                (id, title, date, start_time, timezone, location, activity_type, distance_km, is_race)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                date=excluded.date,
                start_time=excluded.start_time,
                timezone=excluded.timezone,
                location=excluded.location,
                activity_type=excluded.activity_type,
                distance_km=excluded.distance_km,
                is_race=excluded.is_race
            """,
            rows,
        )
    logger.info("%d calendar events upserted (races: %d)", len(rows), sum(r[8] for r in rows))
    return len(rows)


# --------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------


def _has_real_metrics(db_path: str, date_str: str) -> bool:
    """True if date_str already has at least one non-NULL metric stored."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM daily_metrics WHERE date = ?", (date_str,)
        ).fetchone()
    return row is not None and any(row[col] is not None for col in _METRIC_COLUMNS)


def run_full_sync(db_path: str = DB_PATH, progress_callback=None) -> dict:
    """
    Log in once, sync new activities, refresh today's daily metrics, then
    backfill any of the last BACKFILL_DAYS that are still missing real
    data (see BACKFILL_DAYS above for why).

    progress_callback, if given, is called with a short human-readable
    status string at each major step (always logged too) -- lets a caller
    like the Telegram bot surface live progress instead of going silent
    for the whole sync.
    """

    def notify(message: str) -> None:
        logger.info(message)
        if progress_callback:
            try:
                progress_callback(message)
            except Exception:
                logger.exception("progress_callback raised an exception")

    notify("Logging into Garmin Connect...")
    client = get_client()

    notify("Checking for new activities...")
    new_activities = sync_activities(client, db_path)
    notify(f"{new_activities} new activit{'y' if new_activities == 1 else 'ies'} found.")

    notify("Fetching today's wellness metrics (RHR, HRV, sleep, readiness)...")
    daily_row = sync_daily_metrics(client, db_path)

    backfilled_days = []
    for offset in range(1, BACKFILL_DAYS + 1):
        date_str = (dt.date.today() - dt.timedelta(days=offset)).isoformat()
        if _has_real_metrics(db_path, date_str):
            continue
        notify(f"Backfilling metrics for {date_str}...")
        sync_daily_metrics(client, db_path, date_str)
        backfilled_days.append(date_str)

    notify("Fetching race predictions and personal records...")
    sync_race_predictions(client, db_path)
    num_records = sync_personal_records(client, db_path)

    notify("Checking calendar for upcoming events...")
    num_events = sync_events(client, db_path)

    return {
        "new_activities": new_activities,
        "daily_metrics": daily_row,
        "backfilled_days": backfilled_days,
        "personal_records": num_records,
        "events": num_events,
    }


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    result = run_full_sync()
    print(result)
