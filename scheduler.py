"""One daily cron job plus a bounded recovery check for today's missed/failed run."""
from datetime import datetime, timedelta, timezone
import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from agent import run_agent, run_retention_cleanup
from config import Settings

log = logging.getLogger(__name__)
# Attempts per day, first run included. Failed or empty runs may call the AI, so keep it bounded.
MAX_DAILY_ATTEMPTS = 4
FINISHED = {"sent", "already_sent", "review_required"}


def is_due(settings: Settings, now: datetime) -> bool:
    local = now.astimezone(settings.timezone)
    scheduled = local.replace(hour=settings.schedule_hour, minute=settings.schedule_minute, second=0, microsecond=0)
    # Stay on the same local calendar day; never generate yesterday's edition.
    return scheduled <= local < scheduled + timedelta(hours=settings.catchup_hours)


def start_scheduler(settings: Settings) -> None:
    # Held in memory only; after a restart MongoDB still prevents a duplicate send.
    today = {"date": None, "finished": False, "attempts": 0}

    def check_today():
        now = datetime.now(timezone.utc)
        if not is_due(settings, now):
            return
        date = now.astimezone(settings.timezone).date()
        if today["date"] != date:
            today.update(date=date, finished=False, attempts=0)
        if today["finished"] or today["attempts"] >= MAX_DAILY_ATTEMPTS:
            return
        today["attempts"] += 1
        try:
            status = run_agent(settings, send=True, now=now)
            today["finished"] = status in FINISHED
            if status == "busy":
                today["attempts"] -= 1
        except Exception:
            # A failed API/DB call must not terminate the long-running scheduler.
            log.exception("Scheduled workflow failed; recovery check will retry within today's catch-up window")

    def cleanup_weekly():
        try:
            run_retention_cleanup(settings)
        except Exception:
            log.exception("Weekly MongoDB retention cleanup failed")

    scheduler = BlockingScheduler(timezone=settings.timezone)
    scheduler.add_job(check_today, "cron", hour=settings.schedule_hour,
                      minute=settings.schedule_minute, id="daily_edition",
                      coalesce=True, max_instances=1, misfire_grace_time=300)
    scheduler.add_job(check_today, "interval", minutes=settings.retry_minutes,
                      id="recover_today", coalesce=True, max_instances=1)
    scheduler.add_job(
        cleanup_weekly,
        "cron",
        day_of_week=settings.retention_cleanup_day_of_week,
        hour=settings.retention_cleanup_hour,
        minute=0,
        id="weekly_retention_cleanup",
        coalesce=True,
        max_instances=1,
    )
    log.info("Daily scheduler active: %02d:%02d %s; retry check every %d minutes",
             settings.schedule_hour, settings.schedule_minute, settings.timezone, settings.retry_minutes)
    log.info("Weekly MongoDB retention cleanup scheduled for %s at %02d:00 %s",
             settings.retention_cleanup_day_of_week,
             settings.retention_cleanup_hour, settings.timezone)
    # A restart after the scheduled time should not lose today's issue.
    check_today()
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        if scheduler.running:
            scheduler.shutdown(wait=True)
        log.info("Scheduler stopped")
