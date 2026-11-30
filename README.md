# ButWhyGarmin

[![CI](https://github.com/Brieden/ButWhyGarmin/actions/workflows/ci.yml/badge.svg)](https://github.com/Brieden/ButWhyGarmin/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)

**Garmin tells you *what* to train today. This bot tells you *why*.**

ButWhyGarmin is a self-hosted Telegram bot that syncs your data from Garmin Connect into a local
SQLite database and lets an LLM (Google Gemini) explain it: why your watch suggests today's
workout, what an equivalent session in another sport would look like, or anything else you want to
ask about your own training history.

```
You:  /dsw
Bot:  📊 Metrics for 2026-03-02:
      ✅ RHR: 48 bpm
      ✅ HRV Status: BALANCED
      ✅ Sleep Score: 81
      ✅ Training Readiness: 62
      ...
      🤖 Your readiness is moderate because ...

You:  /swap cycling
Bot:  An equivalent bike session: 60 min at ...

You:  /ask how has my resting heart rate trended this month?
```

> **Unofficial.** This project is not affiliated with or endorsed by Garmin. It talks to Garmin
> Connect through the unofficial [`python-garminconnect`](https://github.com/cyberjunky/python-garminconnect)
> library, which can break whenever Garmin changes its web API. The LLM output is **not medical
> advice**.

## Features

| Command | What it does |
| --- | --- |
| `/dataupdate` | Delta-syncs activities, daily wellness metrics (RHR, HRV, sleep, readiness, body battery, stress, steps, intensity minutes), race predictions, personal records and calendar events. Streams progress live into the chat. |
| `/dsw` | Explains the physiology behind today's training readiness / suggested workout. |
| `/swap <activity>` | Calculates an equivalent workout for a different sport (e.g. `/swap HIIT`). |
| `/ask <question>` | Free-form questions answered from the last 30 days of metrics, recent activities, PRs, race predictions and upcoming races. |

Also in the box:

- **Fallback to the last real data.** Garmin only computes HRV/sleep/readiness after you wake up, so
  "today" is often empty early in the day. The bot automatically uses the most recent day that has data
  and tells you so.
- **Grounded answers.** Data is passed to the LLM as labelled plain text and the system prompt forbids
  inventing missing values.
- `export_garmin.py` – bulk-export (almost) everything the Garmin API exposes into JSON files, handy as
  raw material for your own analysis or training-plan work.
- `push_workouts.py` – example script that builds structured workouts with heart-rate targets and
  schedules them on your watch.

## Quick start

You need Python **3.12 or newer** (a requirement of `garminconnect`).

```bash
git clone https://github.com/Brieden/ButWhyGarmin.git
cd ButWhyGarmin

python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edit .env (see below)

python main.py
```

Then open your bot in Telegram, send `/start`, then `/dataupdate`.

### Configuration

Everything is configured via environment variables (a `.env` file is loaded automatically).

| Variable | Required | Description |
| --- | --- | --- |
| `GARMIN_EMAIL`, `GARMIN_PASSWORD` | yes | Your Garmin Connect login. |
| `GARMIN_TOKEN_STORE` | no | Where the session tokens are cached (default `~/.garminconnect`). After the first login you are not asked for credentials/MFA again until the tokens expire. |
| `GARMIN_MFA_CODE` | no | Only for a non-interactive first login with MFA enabled. Otherwise you are prompted on stdin. |
| `TELEGRAM_BOT_TOKEN` | yes | Create a bot with [@BotFather](https://t.me/BotFather). |
| `TELEGRAM_ALLOWED_CHAT_IDS` | **strongly recommended** | Comma-separated Telegram chat IDs that may use the bot. |
| `GEMINI_API_KEY` | yes | Get one at [Google AI Studio](https://aistudio.google.com/apikey). |
| `GEMINI_MODEL` | no | Default `gemini-2.5-flash`. |
| `DATABASE_PATH` | no | Default `garmin_data.db`. |
| `LOG_LEVEL`, `LOG_FILE` | no | Default `INFO` and `bot.log` (rotating, 5 MB × 3). Empty `LOG_FILE` = console only. |

**First login:** run `python garmin_sync.py` once in a terminal. If your account uses MFA you can enter the
code interactively; the tokens are then cached so the bot can run unattended.

**Finding your chat ID:** message [@userinfobot](https://t.me/userinfobot) on Telegram – it replies with your numeric ID. Alternatively, send your bot a message while the allowlist is set to something else: the rejection is logged with the sender's `chat_id`.

## Privacy and security

This bot handles personal health data. Please read this before exposing it:

- **Set `TELEGRAM_ALLOWED_CHAT_IDS`.** If it's empty, *anyone* who finds your bot can read your Garmin
  data and spend your Gemini quota. The bot logs a warning at startup in that case.
- **Your data goes to Google.** For `/dsw`, `/swap` and `/ask` a text summary of your metrics and
  activities is sent to the Gemini API. If that's not acceptable, don't use the bot (or swap the LLM
  backend in `llm_engine.py` – `ask_llm()` is the single place that talks to it).
- **Local files stay local.** `.env`, `*.db`, `*.log` and `garmin_export/` are git-ignored. Never commit
  them – they contain credentials and health data. Garmin session tokens live outside the repo in
  `GARMIN_TOKEN_STORE`.
- Your Garmin password is only used for the initial login; afterwards cached tokens are used.

## Architecture

```
main.py          Telegram handlers, allowlist, progress/status formatting
garmin_sync.py   Garmin Connect -> SQLite (delta sync, defensive parsing)
db_setup.py      SQLite schema, migrations, connection helper
llm_engine.py    SQLite -> plain-text context -> Gemini
export_garmin.py Standalone bulk JSON export (independent of the DB)
push_workouts.py Standalone example: create + schedule structured workouts
```

Design notes:

- Garmin's API is unofficial and undocumented. Every field extraction in `garmin_sync.py` is defensive: a
  failure to parse one metric stores `NULL` and logs a warning instead of aborting the sync.
- Garmin's actual "Daily Suggested Workout" text has no known API endpoint. `/dsw` therefore reasons
  from the *readiness feedback* Garmin exposes (level, score, feedback code, recovery time) – the signal
  the suggestion is generated from – and the prompt says so explicitly.
- Personal-record `type_id`s are undocumented; only the confirmed running ones are labelled, the rest
  are kept raw and flagged to the LLM as "unlabeled".

## Optional scripts

### Bulk export

```bash
python export_garmin.py                         # everything, resumable
python export_garmin.py --stages static,range   # only some stages
python export_garmin.py --range-days 730 --activity-days 365
```

Writes JSON files to `garmin_export/` (git-ignored). Existing results are kept, so an interrupted run
can simply be restarted. Menstrual/pregnancy, ECG, nutrition log and challenges are deliberately not
exported.

### Push workouts to your watch

`push_workouts.py` is a template: edit `plan()` and the `HR_*` constants, then

```bash
python push_workouts.py            # dry run – validates and writes JSON to workouts_out/
python push_workouts.py --upload   # upload + schedule in Garmin Connect
python push_workouts.py --remove   # delete everything named "<PREFIX> ..."
```

## Running it permanently

The bot uses long polling, so it needs no public URL – a Raspberry Pi, a small VPS or an always-on
machine is enough. Example systemd unit:

```ini
[Unit]
Description=ButWhyGarmin Telegram bot
After=network-online.target

[Service]
WorkingDirectory=/opt/ButWhyGarmin
ExecStart=/opt/ButWhyGarmin/.venv/bin/python main.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

## Development

```bash
pip install -r requirements.txt -r requirements-dev.txt
ruff check .
pytest
```

Tests cover the database layer, the context building / fallback logic and the Garmin payload parsing –
none of them need network access or credentials. Issues and pull requests are welcome.

## License

[MIT](LICENSE)
