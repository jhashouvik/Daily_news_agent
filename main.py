"""Command-line entrypoint for the AI Daily Newspaper Agent."""
import argparse
from datetime import datetime, timezone
import logging

from agent import run_agent, run_retention_cleanup, run_test_send
from config import Settings
from database.connection import database_session, initialise_schema
from sample import SAMPLE_DATE, sample_stories
from scheduler import start_scheduler
from services.news_collector import collect_articles
from services.newspaper_generator import render_newspaper, write_preview

log = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description="AI Daily Newspaper Agent")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--run-now", action="store_true", help="Generate and send today's issue immediately")
    modes.add_argument("--cron", action="store_true",
                       help="Send today's issue, clean up on the configured day, then exit (for cron jobs)")
    modes.add_argument("--test-send", action="store_true",
                       help="Generate a fresh issue from current feeds and send a test email")
    modes.add_argument("--preview", action="store_true", help="Generate and save today's live issue without emailing")
    modes.add_argument("--sample", action="store_true", help="Render fictional sample without API or database access")
    modes.add_argument("--check-feeds", action="store_true", help="Fetch every feed and report counts; no AI, database or email")
    modes.add_argument("--check-db", action="store_true", help="Connect to MongoDB and initialise indexes")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    # Avoid logging request headers and URLs from SDK internals.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    try:
        settings = Settings.load()
        if args.sample:
            _, html, _ = render_newspaper(SAMPLE_DATE, sample_stories(), sample=True)
            write_preview(settings.preview_path, html)
            log.info("Offline sample saved: %s", settings.preview_path)
            return 0
        if args.check_feeds:
            collect_articles(settings, datetime.now(timezone.utc))
            return 0
        if args.test_send:
            status = run_test_send(settings)
            return 0 if status == "test_sent" else 1
        if args.cron:
            status = run_agent(settings, send=True)
            local = datetime.now(settings.timezone)
            if local.strftime("%a").lower() == settings.retention_cleanup_day_of_week:
                run_retention_cleanup(settings)
            return 1 if status == "review_required" else 0
        if args.run_now or args.preview:
            status = run_agent(settings, send=not args.preview)
            return 1 if status == "review_required" else 0
        if not args.check_db:
            settings.validate_live(send=True)
        with database_session(settings) as conn:
            initialise_schema(conn)
        if args.check_db:
            return 0
        start_scheduler(settings)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception:
        log.exception("Application failed; inspect the configuration and logs")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
