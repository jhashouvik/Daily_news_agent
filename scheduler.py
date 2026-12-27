"""One daily cron job plus a bounded recovery check for today's missed/failed run."""
from datetime import datetime, timedelta, timezone
import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from agent import run_agent
from config import Settings

log = logging.getLogger(__name__)


def is_due(settings: Settings, now: datetime) -> bool:
    local = now.astimezone(settings.timezone)
    scheduled = local.replace(hour=settings.schedule_hour, minute=settings.schedule_minute, second=0, microsecond=0)
    # Stay on the same local calendar day; never generate yesterday's edition.
    return scheduled <= local < scheduled + timedelta(hours=settings.catchup_hours)


def start_scheduler(settings: Settings) -> None:
    def check_today():
        now = datetime.now(timezone.utc)
        if not is_due(settings, now):
            return
        try:
            run_agent(settings, send=True, now=now)
        except Exception:
            # A failed API/DB call must not terminate the long-running scheduler.
            log.exception("Scheduled workflow failed; recovery check will retry within today's catch-up window")

    scheduler = BlockingScheduler(timezone=settings.timezone)
    scheduler.add_job(check_today, "cron", hour=settings.schedule_hour,
                      minute=settings.schedule_minute, id="daily_edition",
                      coalesce=True, max_instances=1, misfire_grace_time=300)
    scheduler.add_job(check_today, "interval", minutes=settings.retry_minutes,
                      id="recover_today", coalesce=True, max_instances=1)
    log.info("Daily scheduler active: %02d:%02d %s; retry check every %d minutes",
             settings.schedule_hour, settings.schedule_minute, settings.timezone, settings.retry_minutes)
    # A restart after the scheduled time should not lose today's issue.
    check_today()
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        if scheduler.running:
            scheduler.shutdown(wait=True)
        log.info("Scheduler stopped")
