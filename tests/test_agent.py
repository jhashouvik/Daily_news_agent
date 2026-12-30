from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, MagicMock
from zoneinfo import ZoneInfo

import pytest

import agent
import scheduler as scheduler_module
from config import Settings
from database.repository import Repository
from models import Article, EditorialSelection, Category
from sample import sample_stories, SAMPLE_DATE
from scheduler import is_due
from services.ai_editor import validate_selection
from services.email_service import EmailError
from services.news_collector import AI_TERMS, canonical_url, parse_feed
from services.news_filter import select_candidates
from services.newspaper_generator import render_newspaper

NOW = datetime(2026, 12, 20, 8, tzinfo=timezone.utc)


def make_settings(tmp_path):
    return replace(Settings.load(), timezone=ZoneInfo("Asia/Kolkata"),
                   schedule_hour=7, schedule_minute=0, catchup_hours=8,
                   email_to="reader@example.com", email_from="sender@example.com",
                   resend_api_key="fake", openai_api_key="fake",
                   max_articles=12, max_candidates=45, min_candidates=2,
                   preview_path=tmp_path / "preview.html")


def test_url_normalisation():
    assert canonical_url("https://Example.COM/news?id=2&utm_source=feed#x") == "https://example.com/news?id=2"
    assert canonical_url("javascript:alert(1)") is None
    assert canonical_url("https://a:b@example.com/x") is None


def test_rss_parser_drops_old_and_missing_dates():
    feed = b"""<?xml version="1.0"?>
    <rss version="2.0"><channel><title>Sample</title>
    <item><title>New AI development</title><link>https://example.com/new</link>
    <description>&lt;p&gt;Useful summary&lt;/p&gt;&lt;script&gt;evil()&lt;/script&gt;</description>
    <pubDate>Sat, 19 Dec 2026 20:00:00 GMT</pubDate></item>
    <item><title>Old article</title><link>https://example.com/old</link>
    <pubDate>Fri, 18 Dec 2026 09:00:00 GMT</pubDate></item>
    <item><title>No date</title><link>https://example.com/undated</link></item>
    </channel></rss>"""
    results = parse_feed(feed, "Fixture", NOW, 24)
    assert len(results) == 1
    assert results[0].excerpt == "Useful summary"
    assert results[0].published_at.tzinfo == timezone.utc


def test_dedup_and_quiet_day_fallback():
    a = Article("a", "A new framework to build AI agents", "https://a.com/1", "description", NOW)
    b = Article("b", "A new framework to build AI agents!", "https://b.com/1", "description", NOW)
    c = Article("c", "A separate new release", "https://c.com/1", "description", NOW - timedelta(hours=30))
    d = Article("d", "Already sent", "https://d.com/1", "description", NOW)
    results = select_candidates([a, b, c, d], [{"url": d.url, "title": d.title}], NOW, 24, 2, 12)
    assert results == [a, c]


def test_no_fallback_when_recent_articles_sufficient():
    a = Article("a", "New story", "https://a.com/1", "", NOW)
    b = Article("b", "Old story", "https://b.com/1", "", NOW - timedelta(hours=48))
    assert select_candidates([a, b], [], NOW, 24, 1, 12) == [a]


def test_editor_grounding_and_invalid_ids():
    item = dict(id="6b32a1ef3970c418542c80b5", source="Source", title="Title", url="https://example.com/story",
                excerpt="Description", published_at=NOW)
    draft = dict(article_ids=[1], category=Category.RESEARCH.value, headline="A study",
                 summary="Summary", why_it_matters="Useful", importance_score=9)
    stories = validate_selection(EditorialSelection.model_validate({"stories": [draft]}), [item], 12)
    assert stories[0].sources[0].url == item["url"]
    assert stories[0].sources[0].article_id == item["id"]
    with pytest.raises(ValueError):
        validate_selection(EditorialSelection.model_validate({"stories": [dict(draft, article_ids=[2])]}),
                           [item], 12)
    with pytest.raises(ValueError):
        validate_selection(EditorialSelection.model_validate({"stories": [draft, draft]}), [item], 12)
    with pytest.raises(ValueError):
        validate_selection(EditorialSelection.model_validate({"stories": [dict(draft, importance_score=99)]}),
                           [item], 12)


def test_html_template_and_plain_text():
    subject, html, text = render_newspaper(SAMPLE_DATE, sample_stories(), sample=True)
    assert "[SAMPLE]" in subject
    assert "Sample edition" in html
    assert "Research Spotlight" in html
    assert "https://arxiv.org/" in text
    assert "https://arxiv.org/" in html
    # All model-supplied markup is escaped by Jinja.
    stories = [replace(sample_stories()[0], headline='<script>alert(1)</script>')]
    _, html, _ = render_newspaper(SAMPLE_DATE, stories)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_local_scheduler_and_catch_up(tmp_path):
    settings = make_settings(tmp_path)
    assert is_due(settings, datetime(2026, 12, 20, 1, 30, tzinfo=timezone.utc))  # 7 IST
    assert not is_due(settings, datetime(2026, 12, 20, 1, 29, tzinfo=timezone.utc))
    assert not is_due(settings, datetime(2026, 12, 20, 10, tzinfo=timezone.utc))  # 15:30 IST


def test_weekly_retention_job_is_scheduled(monkeypatch, tmp_path):
    jobs = []

    class FakeScheduler:
        running = False

        def __init__(self, timezone):
            pass

        def add_job(self, function, trigger, **kwargs):
            jobs.append((function, trigger, kwargs))

        def start(self):
            raise KeyboardInterrupt

    monkeypatch.setattr(scheduler_module, "BlockingScheduler", FakeScheduler)
    monkeypatch.setattr(scheduler_module, "is_due", lambda settings, now: False)

    settings = replace(
        make_settings(tmp_path),
        retention_cleanup_day_of_week="fri",
        retention_cleanup_hour=4,
    )
    scheduler_module.start_scheduler(settings)

    cleanup_job = next(job for job in jobs if job[2]["id"] == "weekly_retention_cleanup")
    assert cleanup_job[1] == "cron"
    assert cleanup_job[2]["day_of_week"] == "fri"
    assert cleanup_job[2]["hour"] == 4
    assert cleanup_job[2]["minute"] == 0


def test_retention_schedule_environment_values(monkeypatch):
    monkeypatch.setenv("RETENTION_CLEANUP_DAY_OF_WEEK", "fri")
    monkeypatch.setenv("RETENTION_CLEANUP_HOUR", "4")
    settings = Settings.load()
    assert settings.retention_cleanup_day_of_week == "fri"
    assert settings.retention_cleanup_hour == 4


def test_invalid_retention_cleanup_day_is_rejected(monkeypatch):
    monkeypatch.setenv("RETENTION_CLEANUP_DAY_OF_WEEK", "funday")
    with pytest.raises(ValueError, match="RETENTION_CLEANUP_DAY_OF_WEEK"):
        Settings.load()


class MemoryRepository:
    """A test double for the repository contract; not a production datastore."""
    def __init__(self):
        self.issue = None
        self.delivery = None
        self.can_lock = True

    @contextmanager
    def workflow_lock(self):
        yield self.can_lock

    def issue_for_date(self, issue_date):
        return self.issue

    def prior_articles(self, now):
        return []

    def upsert_articles(self, articles):
        return [dict(id=i+1, source=a.source, title=a.title, url=a.url, excerpt=a.excerpt,
                     published_at=a.published_at) for i, a in enumerate(articles)]

    def save_issue(self, issue_date, subject, html, text, stories):
        self.issue = dict(id=1, issue_date=issue_date, issue_key="unique-test-issue",
                          subject=subject, html_content=html, text_content=text, story_count=len(stories))
        return self.issue

    def find_delivery(self, issue_id, recipient):
        return self.delivery

    def get_or_create_delivery(self, issue, recipient, sender):
        if not self.delivery:
            self.delivery = dict(id=1, recipient=recipient, sender=sender, status="pending",
                                 first_attempt_at=None, idempotency_key="stable-test-key", attempts=0)
        return self.delivery

    def record_attempt(self, delivery_id):
        self.delivery["attempts"] += 1
        self.delivery["status"] = "pending"
        self.delivery["first_attempt_at"] = self.delivery["first_attempt_at"] or datetime.now(timezone.utc)

    def record_failed(self, delivery_id, error):
        self.delivery["status"] = "failed"

    def record_accepted(self, delivery_id, provider_id):
        self.delivery.update(status="accepted", provider_message_id=provider_id)

    def require_review(self, delivery_id):
        self.delivery["status"] = "review_required"


@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    settings = make_settings(tmp_path)
    repo = MemoryRepository()
    collector = Mock(return_value=[Article("a", "New AI research", "https://example.com/a", "summary", NOW)])
    editor = Mock(return_value=sample_stories()[:1])
    sender = Mock(return_value="email-1")
    monkeypatch.setattr(agent, "collect_articles", collector)
    monkeypatch.setattr(agent, "edit_news", editor)
    monkeypatch.setattr(agent, "send_email", sender)
    return settings, repo, collector, editor, sender


def test_preview_then_send_then_no_duplicate(pipeline):
    settings, repo, collector, editor, sender = pipeline
    assert agent.run_pipeline(settings, repo, NOW, send=False) == "preview"
    assert settings.preview_path.exists()
    sender.assert_not_called()
    assert agent.run_pipeline(settings, repo, NOW, send=True) == "sent"
    assert agent.run_pipeline(settings, repo, NOW, send=True) == "already_sent"
    collector.assert_called_once()
    editor.assert_called_once()
    sender.assert_called_once()


def test_test_send_fetches_and_emails_fresh_issue_each_time(pipeline):
    settings, repo, collector, editor, sender = pipeline
    collector.return_value = [
        Article("slow source", "A recent source update", "https://example.com/slow",
                "summary", NOW - timedelta(days=2))
    ]
    daily_issue = dict(id=1, issue_date=NOW.date(), issue_key="daily-issue",
                       subject="Daily", html_content="<p>Daily</p>", text_content="Daily",
                       story_count=1)
    daily_delivery = dict(id=1, recipient=settings.email_to, sender=settings.email_from,
                          status="accepted", idempotency_key="daily-key")
    repo.issue = daily_issue
    repo.delivery = daily_delivery

    assert agent.run_test_pipeline(settings, repo, NOW) == "test_sent"
    assert agent.run_test_pipeline(settings, repo, NOW) == "test_sent"

    assert collector.call_count == 2
    assert all(call.args[0].fallback_hours == 72 for call in collector.call_args_list)
    assert editor.call_count == 2
    assert sender.call_count == 2
    assert repo.issue is daily_issue
    assert repo.delivery is daily_delivery
    first_delivery = sender.call_args_list[0].args[1]
    second_delivery = sender.call_args_list[1].args[1]
    assert first_delivery["idempotency_key"] != second_delivery["idempotency_key"]


def test_failed_delivery_reuses_saved_issue_and_key(pipeline):
    settings, repo, collector, editor, sender = pipeline
    sender.side_effect = [EmailError("simulated timeout"), "email-2"]
    with pytest.raises(EmailError):
        agent.run_pipeline(settings, repo, NOW, send=True)
    assert repo.delivery["status"] == "failed"
    saved = repo.issue
    assert agent.run_pipeline(settings, repo, NOW, send=True) == "sent"
    assert repo.issue is saved
    assert repo.delivery["attempts"] == 2
    assert repo.delivery["idempotency_key"] == "stable-test-key"
    editor.assert_called_once()


def test_expired_ambiguous_send_requires_review(pipeline):
    settings, repo, collector, editor, sender = pipeline
    assert agent.run_pipeline(settings, repo, NOW, send=False) == "preview"
    delivery = repo.get_or_create_delivery(repo.issue, settings.email_to, settings.email_from)
    delivery["first_attempt_at"] = datetime.now(timezone.utc) - timedelta(hours=24)
    assert agent.run_pipeline(settings, repo, NOW, send=True) == "review_required"
    sender.assert_not_called()


def test_concurrent_run_skips_and_no_news_skips(pipeline):
    settings, repo, collector, editor, sender = pipeline
    repo.can_lock = False
    assert agent.run_pipeline(settings, repo, NOW, send=True) == "busy"
    collector.assert_not_called()
    repo.can_lock = True
    collector.return_value = []
    assert agent.run_pipeline(settings, repo, NOW, send=True) == "no_news"
    sender.assert_not_called()


def test_database_index_initialisation_creates_expected_indexes():
    from database.connection import initialise_schema
    database = MagicMock()
    initialise_schema(database)
    assert database.articles.create_index.call_count == 2
    database.newspapers.create_index.assert_called_once()
    assert database.newspaper_articles.create_index.call_count == 2
    assert database.email_deliveries.create_index.call_count == 2


def test_retention_cleanup_removes_expired_issue_data_and_keeps_referenced_articles():
    from bson import ObjectId

    database = MagicMock()
    old_issue_id = ObjectId()
    retained_article_id = ObjectId()
    database.newspapers.find.return_value = [{"_id": old_issue_id}]
    database.newspaper_articles.distinct.return_value = [retained_article_id]
    database.newspaper_articles.delete_many.return_value.deleted_count = 3
    database.newspapers.delete_many.return_value.deleted_count = 1
    database.articles.delete_many.return_value.deleted_count = 4
    repository = Repository(database)
    cutoff_date = NOW.date() - timedelta(days=7)
    cutoff_timestamp = NOW - timedelta(days=7)

    deleted = repository.delete_expired_data(cutoff_date, cutoff_timestamp)

    assert deleted == {
        "newspaper_articles": 3,
        "newspapers": 1,
        "articles": 4,
    }
    database.email_deliveries.delete_many.assert_not_called()
    database.newspaper_articles.delete_many.assert_called_once_with(
        {"newspaper_id": {"$in": [old_issue_id]}}
    )
    database.articles.delete_many.assert_called_once_with({
        "published_at": {"$lt": cutoff_timestamp.replace(tzinfo=None)},
        "_id": {"$nin": [retained_article_id]},
    })


def test_email_request_uses_saved_body_and_idempotency(monkeypatch):
    import httpx
    from services import email_service
    request = Mock(return_value=httpx.Response(200, json={"id":"accepted-1"}))
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    client.post = request
    monkeypatch.setattr(email_service.httpx, "Client", lambda **kwargs: client)
    delivery = {"idempotency_key":"stable","sender":"sender@example.com","recipient":"reader@example.com"}
    issue = {"subject":"Daily","html_content":"<p>News</p>","text_content":"News"}
    assert email_service.send_email("test-key", delivery, issue) == "accepted-1"
    assert request.call_args.kwargs["headers"]["Idempotency-Key"] == "stable"
    assert request.call_args.kwargs["json"]["html"] == issue["html_content"]
    request.return_value = httpx.Response(403, json={"message":"bad sender"})
    with pytest.raises(EmailError):
        email_service.send_email("test-key", delivery, issue)


def test_widely_reported_story_survives_the_candidate_cap():
    topics = ["Tuning vector indexes", "Prompt caching explained", "Robotics simulation basics",
              "Edge inference guide", "Speech synthesis tutorial"]
    filler = [Article("blog", title, f"https://x.com/{i}", "", NOW) for i, title in enumerate(topics)]
    reports = [
        Article("NDTV", "Google says hacker stole code of Gemini 4 Hydrogen and Carbon", "https://n.com/1", "", NOW),
        Article("THN", "Google Confirms Hackers Stole Gemini 4 AI Model Code", "https://t.com/1", "", NOW),
        Article("CBC", "Google says hacker stole code of 2 Gemini AI models in breach", "https://c.com/1", "", NOW),
    ]
    results = select_candidates(filler + reports, [], NOW, 36, 1, 3)
    assert results[0].source == "NDTV" and results[0].coverage == 3
    assert results[1].source == "THN"


def test_aggregator_entries_use_real_publisher():
    feed = b"""<rss version="2.0"><channel><title>News</title>
    <item><title>Model code stolen - NDTV</title><link>https://news.google.com/rss/articles/abc</link>
    <source url="https://www.ndtv.com">NDTV</source>
    <pubDate>Sat, 19 Dec 2026 20:00:00 GMT</pubDate></item></channel></rss>"""
    result = parse_feed(feed, "Google News - AI", NOW, 24)[0]
    assert (result.source, result.title) == ("NDTV", "Model code stolen")


def test_ai_keyword_filter():
    assert AI_TERMS.search("Hackers stole Gemini code")
    assert not AI_TERMS.search("Maintainers said the router is vulnerable")


@pytest.mark.parametrize("status, expected_runs", [("sent", 1), ("no_news", 4), ("busy", 10)])
def test_scheduler_limits_runs_per_day(monkeypatch, tmp_path, status, expected_runs):
    jobs = {}

    class FakeScheduler:
        running = False

        def __init__(self, timezone):
            pass

        def add_job(self, function, trigger, **kwargs):
            jobs[kwargs["id"]] = function

        def start(self):
            for _ in range(9):
                jobs["recover_today"]()

    run = Mock(return_value=status)
    monkeypatch.setattr(scheduler_module, "BlockingScheduler", FakeScheduler)
    monkeypatch.setattr(scheduler_module, "is_due", lambda settings, now: True)
    monkeypatch.setattr(scheduler_module, "run_agent", run)

    scheduler_module.start_scheduler(make_settings(tmp_path))

    assert run.call_count == expected_runs
