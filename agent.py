"""Orchestrate the whole collect -> edit -> render -> persist -> send workflow."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
import logging
import uuid

from config import Settings
from database.connection import database_session, initialise_schema
from database.repository import Repository
from services.news_collector import collect_articles
from services.news_filter import select_candidates
from services.ai_editor import edit_news
from services.newspaper_generator import render_newspaper, write_preview
from services.email_service import send_email, EmailError

log = logging.getLogger(__name__)
TEST_SEND_WINDOW_HOURS = 72
DATA_RETENTION_DAYS = 7

def send_saved_issue(settings: Settings, repository: Repository, issue: dict, now: datetime) -> str:
    delivery = repository.get_or_create_delivery(issue, settings.email_to, settings.email_from)
    if delivery["status"] == "accepted":
        log.info("Today's issue has already been accepted by the email provider; skipping duplicate")
        return "already_sent"
    if delivery["status"] == "review_required":
        log.error("Delivery requires manual review in the Resend dashboard")
        return "review_required"
    first = delivery["first_attempt_at"]
    if first is not None:
        # Provider keys last 24h. A safety margin prevents uncertain duplicate sends.
        if first.tzinfo is None:
            first = first.replace(tzinfo=timezone.utc)
        if now.astimezone(timezone.utc) >= first + timedelta(hours=23):
            repository.require_review(delivery["id"])
            log.error("Retry window expired; check the Resend dashboard before manually resending")
            return "review_required"
    repository.record_attempt(delivery["id"])
    try:
        provider_id = send_email(settings.resend_api_key, delivery, issue)
    except EmailError as exc:
        repository.record_failed(delivery["id"], str(exc))
        raise
    # If the process stops before this write, retrying uses the same provider key.
    repository.record_accepted(delivery["id"], provider_id)
    log.info("Newspaper status stored in MongoDB")
    return "sent"


def run_pipeline(settings: Settings, repository: Repository, now: datetime, send: bool) -> str:
    issue_date = now.astimezone(settings.timezone).date()
    with repository.workflow_lock() as acquired:
        if not acquired:
            log.info("Another manual or scheduled run is already active; skipping")
            return "busy"
        issue = repository.issue_for_date(issue_date)
        if issue and send:
            existing = repository.find_delivery(issue["id"], settings.email_to)
            if existing and existing["status"] == "accepted":
                log.info("Today's edition is already sent; no collection, AI call or email needed")
                return "already_sent"
            if existing and existing["status"] == "review_required":
                log.error("Today's delivery requires manual review")
                return "review_required"

        if issue is None:
            log.info("Generating edition for %s", issue_date)
            fetched = collect_articles(settings, now)
            prior = repository.prior_articles(now)
            candidates = select_candidates(fetched, prior, now,
                                           settings.lookback_hours, settings.min_candidates,
                                           settings.max_candidates)
            log.info("Filtered to %d new candidate articles (from %d)", len(candidates), len(fetched))
            if not candidates:
                log.info("No new qualifying stories; no empty edition sent")
                return "no_news"

            # Persist raw candidates first. Only accepted issues count as delivered.
            stored = repository.upsert_articles(candidates)
            log.info("Stored %d article records in MongoDB", len(stored))
            previous_titles = list(dict.fromkeys(row["headline"] for row in prior))
            stories = edit_news(settings, stored, previous_titles)
            if not stories:
                log.info("The AI editor found no suitable stories; no empty edition sent")
                return "no_news"
            subject, html, text = render_newspaper(issue_date, stories)
            issue = repository.save_issue(issue_date, subject, html, text, stories)
            log.info("Saved newspaper %s containing %d stories", issue["id"], issue["story_count"])
        else:
            log.info("Reusing saved newspaper %s (no repeated LLM call)", issue["id"])

        try:
            write_preview(settings.preview_path, issue["html_content"])
            log.info("HTML preview: %s", settings.preview_path)
        except OSError:
            if not send:
                raise
            log.warning("Could not write preview; saved email remains in MongoDB")

        if not send:
            log.info("Preview mode — no email sent")
            return "preview"
        return send_saved_issue(settings, repository, issue, datetime.now(timezone.utc))


def run_test_pipeline(settings: Settings, repository: Repository, now: datetime) -> str:
    issue_date = now.astimezone(settings.timezone).date()
    with repository.workflow_lock() as acquired:
        if not acquired:
            log.info("Another manual or scheduled run is already active; skipping test send")
            return "busy"

        log.info("Generating a fresh test edition for %s (last %d hours)",
                 issue_date, TEST_SEND_WINDOW_HOURS)
        feed_settings = replace(settings, fallback_hours=TEST_SEND_WINDOW_HOURS)
        fetched = collect_articles(feed_settings, now)
        candidates = select_candidates(fetched, [], now,
                                       TEST_SEND_WINDOW_HOURS, settings.min_candidates,
                                       settings.max_candidates)
        log.info("Filtered to %d test candidates (from %d)", len(candidates), len(fetched))
        if not candidates:
            log.info("No new qualifying stories; no test email sent")
            return "no_news"

        stored = repository.upsert_articles(candidates)
        log.info("Stored %d article records in MongoDB", len(stored))
        stories = edit_news(settings, stored, [])
        if not stories:
            log.info("The AI editor found no suitable stories; no test email sent")
            return "no_news"

        subject, html, text = render_newspaper(issue_date, stories)
        delivery = {
            "idempotency_key": str(uuid.uuid4()),
            "sender": settings.email_from,
            "recipient": settings.email_to,
        }
        issue = {"subject": subject, "html_content": html, "text_content": text}
        send_email(settings.resend_api_key, delivery, issue)
        log.info("Fresh test email accepted by Resend")
        return "test_sent"


def run_test_send(settings: Settings, now: datetime | None = None) -> str:
    settings.validate_live(send=True)
    now = now or datetime.now(timezone.utc)
    with database_session(settings) as connection:
        initialise_schema(connection)
        status = run_test_pipeline(settings, Repository(connection), now)
    log.info("Test workflow finished: %s", status)
    return status


def run_retention_cleanup(settings: Settings, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    cutoff_issue_date = (
        now.astimezone(settings.timezone).date() - timedelta(days=DATA_RETENTION_DAYS)
    )
    cutoff_published_at = now - timedelta(days=DATA_RETENTION_DAYS)
    with database_session(settings) as connection:
        initialise_schema(connection)
        repository = Repository(connection)
        with repository.workflow_lock() as acquired:
            if not acquired:
                log.info("Another workflow is active; skipping retention cleanup")
                return "busy"
            deleted = repository.delete_expired_data(cutoff_issue_date, cutoff_published_at)
    log.info(
        "Retention cleanup deleted %d newspaper links, %d newspapers, "
        "and %d unreferenced articles",
        deleted["newspaper_articles"], deleted["newspapers"],
        deleted["articles"],
    )
    return "cleanup_complete"


def run_agent(settings: Settings, send: bool = True, now: datetime | None = None) -> str:
    settings.validate_live(send)
    now = now or datetime.now(timezone.utc)
    with database_session(settings) as connection:
        initialise_schema(connection)
        status = run_pipeline(settings, Repository(connection), now, send)
    log.info("Workflow finished: %s", status)
    return status
