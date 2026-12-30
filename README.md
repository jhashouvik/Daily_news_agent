# AI Daily Newspaper

An automated, personalized AI news digest. The app collects recent articles from RSS/Atom feeds, filters and edits them into a newspaper, stores issues in MongoDB, and can deliver them by email through Resend.

## Features

- Configurable RSS and Atom feeds in [`sources.yaml`](./sources.yaml).
- Article filtering, duplicate detection, and AI-assisted summaries.
- MongoDB persistence for articles, daily issues, and email delivery status.
- Immediate generation, preview, database-check, and scheduled modes.
- Daily scheduling with a bounded retry window for missed or failed runs.
- Weekly MongoDB cleanup of old issues, article links, and unreferenced articles; email delivery history is retained.

## Requirements

- Docker Desktop with Docker Compose v2.
- An OpenAI API key and a model available to your account.
- A Resend API key and an allowed sender address for email delivery.

## Configure

Create a local `.env` from the placeholder template, then edit it:

```powershell
Copy-Item .env.example .env
notepad .env
```

If `.env` already exists, edit it instead of overwriting it. Set at least:

```dotenv
OPENAI_API_KEY=your_openai_api_key
OPENAI_MODEL=your_available_openai_model
RESEND_API_KEY=your_resend_api_key
EMAIL_FROM=onboarding@resend.dev
EMAIL_TO=you@example.com

MONGODB_URI=mongodb://mongo:27017
DB_NAME=ai_newspaper
```

`onboarding@resend.dev` is suitable only for Resend's permitted test recipients. For other recipients, verify a domain with Resend and use a sender on that domain. `EMAIL_TO` must be a single address.

For MongoDB Atlas, set `MONGODB_URI` to the Atlas `mongodb+srv://` connection string. The local Compose setup uses `mongodb://mongo:27017` and persists data in the `mongo_data` volume.

Keep `.env` private and never commit API keys or passwords. The `.env.example` file contains placeholders only.

## Run with Docker Compose

From the project directory:

```powershell
docker compose config --quiet
docker compose build agent
docker compose up -d mongo
docker compose run --rm agent python main.py --check-db
```

To generate and send one issue immediately:

```powershell
docker compose run --build --rm agent python main.py --run-now
```

This uses OpenAI and sends a real email to `EMAIL_TO`. Check the command output and the recipient's inbox (including spam).

To generate a fresh issue from the current feeds and send a test email, even if today's regular issue was already sent:

```powershell
docker compose run --build --rm agent python main.py --test-send
```

Test-send checks up to 72 hours of feed history. Each invocation attempts to send a new real email to `EMAIL_TO`, calls OpenAI, and may incur API costs. It does not replace or mark the regular daily issue as sent. No email is sent if there are no qualifying stories or another workflow is active. If the send reports an ambiguous timeout, check Resend before running it again.

To run the daily scheduler in the background:

```powershell
docker compose up --build -d
docker compose logs -f agent
```

The scheduler uses `TIMEZONE`, `SCHEDULE_HOUR`, and `SCHEDULE_MINUTE`. On startup it also checks whether today's scheduled run is due or needs recovery. It deletes records older than seven days on `RETENTION_CLEANUP_DAY_OF_WEEK` at `RETENTION_CLEANUP_HOUR` (minute 0) in `TIMEZONE`: old issues and their article links are removed, while old article records are removed only when no retained issue references them. Email delivery records are kept as send history, though their referenced issue may have been removed. Stories from issues older than seven days may be selected again. Stop the services with:

```powershell
docker compose down
```

This keeps the MongoDB data volume. `docker compose down -v` deletes it.

## CLI modes

Run a mode in a one-off container with `docker compose run --rm agent python main.py <mode>`:

| Mode | Behavior |
| --- | --- |
| `--check-feeds` | Fetches every feed and logs entry counts and failures. No OpenAI, MongoDB or email. |
| `--check-db` | Connects to MongoDB and initializes indexes. |
| `--preview` | Generates a live issue without sending email. Requires OpenAI and MongoDB. |
| `--run-now` | Generates and sends today's issue immediately. |
| `--cron` | Sends today's issue, runs cleanup on the configured day, then exits. |
| `--test-send` | Checks up to 72 hours of feed history and sends a fresh test issue on every invocation. |
| `--sample` | Renders fictional sample content without API or database access. |

The regular app intentionally stores at most one issue per configured local calendar day and prevents duplicate deliveries. If an issue has already been generated or sent today, `--run-now` may reuse it or skip sending; it will not force a fresh issue from changed feeds. Use `--test-send` for deliberate repeatable tests; its 72-hour window does not change the regular schedule's configured freshness limits. A fresh regular daily issue is generated on the next local date.

The scheduler stops checking once today's issue is sent, and makes at most four attempts a day.

### Run as a cron job (cheaper on usage-billed hosts)

Instead of keeping the scheduler running, set the service's start command to `python main.py --cron` and its cron schedule to `30 1 * * *` (07:00 IST; Railway cron uses UTC). The process exits after each run. There are no automatic retries in this mode, so check the logs if an email does not arrive. MongoDB must be reachable when the job runs.

## Update and check news feeds

Edit [`sources.yaml`](./sources.yaml). To check the configured feeds without calling OpenAI or sending email, rebuild the image and run:

```powershell
docker compose run --build --rm --no-deps agent python -c "from datetime import datetime, timezone; from config import Settings; from services.news_collector import collect_articles; articles = collect_articles(Settings.load(), datetime.now(timezone.utc)); print('Fetched articles:', len(articles))"
```

The output reports matching entry counts per source. A source may be reachable but have no entries inside the configured time window. This check does not create or send a newspaper.

Per-source options: `ai_only: true` keeps only AI-related entries from a broad feed, and `limit` overrides `MAX_PER_SOURCE`. The Google News entries are a catch-all for publishers without their own feed; their links go through news.google.com and their excerpts are little more than the headline.

## Configuration

The main settings are in `.env`; values not shown there use defaults from [`config.py`](./config.py) and [`docker-compose.yml`](./docker-compose.yml).

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | OpenAI API credential for live editing. |
| `OPENAI_MODEL` | Model name available to your OpenAI account. |
| `RESEND_API_KEY` | Resend API credential for email. |
| `EMAIL_FROM` / `EMAIL_TO` | Sender and single recipient address. |
| `MONGODB_URI` | Local MongoDB URI or MongoDB Atlas `mongodb+srv://` connection string. |
| `DB_NAME` | MongoDB database name; defaults to `ai_newspaper`. |
| `TIMEZONE` | Local timezone used for the issue date and schedule. |
| `SCHEDULE_HOUR` / `SCHEDULE_MINUTE` | Daily send time in that timezone. |
| `RETENTION_CLEANUP_DAY_OF_WEEK` | Weekly cleanup day: `mon`, `tue`, `wed`, `thu`, `fri`, `sat`, or `sun` (default `sun`). |
| `RETENTION_CLEANUP_HOUR` | Weekly cleanup hour from 0 to 23 in `TIMEZONE` (default `2`; runs at minute 0). |
| `NEWS_INTERESTS` | Topics used to personalize article selection. |
| `SOURCES_FILE` | RSS/Atom source configuration; defaults to `sources.yaml`. |

Local Docker MongoDB persists under the `mongo_data` volume. MongoDB Atlas credentials should be stored only in Railway variables or a secret environment file, never in Git.

## Development

Install development dependencies and run the test suite:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pytest
```
