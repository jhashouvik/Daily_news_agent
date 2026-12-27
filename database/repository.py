"""Plain parameterised SQL. One connection owns the workflow advisory lock."""
from contextlib import contextmanager
from datetime import date, datetime, timezone, timedelta
import hashlib
import uuid

from models import Article, Story


def utc_naive(stamp: datetime) -> datetime:
    return stamp.astimezone(timezone.utc).replace(tzinfo=None)


class Repository:
    def __init__(self, connection):
        self.conn = connection

    def one(self, sql, params=()):
        with self.conn.cursor(dictionary=True, buffered=True) as cursor:
            cursor.execute(sql, params)
            return cursor.fetchone()

    def all(self, sql, params=()):
        with self.conn.cursor(dictionary=True, buffered=True) as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()

    def execute(self, sql, params=()):
        with self.conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.lastrowid

    @contextmanager
    def workflow_lock(self, name="ai_daily_newspaper_workflow"):
        row = self.one("SELECT GET_LOCK(%s, 0) AS acquired", (name,))
        acquired = row and row["acquired"] == 1
        try:
            yield acquired
        finally:
            if acquired:
                self.one("SELECT RELEASE_LOCK(%s) AS released", (name,))

    @contextmanager
    def transaction(self):
        self.conn.start_transaction()
        try:
            yield
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def prior_articles(self, now: datetime, days=30):
        since = utc_naive(now - timedelta(days=days))
        return self.all("""
            SELECT DISTINCT a.id, a.url, a.title, na.headline
            FROM articles a
            JOIN newspaper_articles na ON a.id = na.article_id
            JOIN email_deliveries ed ON ed.newspaper_id = na.newspaper_id
            WHERE ed.status = 'accepted' AND ed.accepted_at >= %s
            ORDER BY a.id DESC LIMIT 800
            """, (since,))

    def upsert_articles(self, articles: list[Article]) -> list[dict]:
        result = []
        with self.transaction():
            for a in articles:
                url_hash = hashlib.sha256(a.url.encode()).hexdigest()
                article_id = self.execute("""
                    INSERT INTO articles (url_hash, url, source, title, excerpt, published_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id),
                        source = %s, title = %s, excerpt = %s, published_at = %s
                    """, (url_hash, a.url, a.source, a.title, a.excerpt, utc_naive(a.published_at),
                          a.source, a.title, a.excerpt, utc_naive(a.published_at)))
                if not article_id:
                    article_id = self.one("SELECT id FROM articles WHERE url_hash=%s", (url_hash,))["id"]
                result.append(dict(id=int(article_id), url=a.url, source=a.source, title=a.title,
                                   excerpt=a.excerpt, published_at=a.published_at))
        return result

    def issue_for_date(self, issue_date: date):
        return self.one("SELECT * FROM newspapers WHERE issue_date = %s", (issue_date,))

    def save_issue(self, issue_date: date, subject: str, html: str, text: str, stories: list[Story]):
        with self.transaction():
            issue_id = self.execute("""
                INSERT INTO newspapers (issue_date, issue_key, subject, html_content, text_content, story_count)
                VALUES (%s, %s, %s, %s, %s, %s)
                """, (issue_date, str(uuid.uuid4()), subject, html, text, len(stories)))
            for index, story in enumerate(stories, start=1):
                for source in story.sources:
                    self.execute("""
                        INSERT INTO newspaper_articles (newspaper_id, article_id, story_number, category,
                            headline, summary, why_it_matters, importance_score)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """, (issue_id, source.article_id, index, story.category.value, story.headline,
                              story.summary, story.why_it_matters, story.importance_score))
        return self.issue_for_date(issue_date)

    def find_delivery(self, issue_id: int, recipient: str):
        return self.one("""
            SELECT * FROM email_deliveries WHERE newspaper_id = %s AND recipient = %s
            """, (issue_id, recipient))

    def get_or_create_delivery(self, issue: dict, recipient: str, sender: str):
        existing = self.find_delivery(issue["id"], recipient)
        if existing:
            # Keep original sender and key, making an ambiguous send retry identical.
            return existing
        key = hashlib.sha256(f'{issue["issue_key"]}:{recipient.casefold()}'.encode()).hexdigest()
        self.execute("""
            INSERT INTO email_deliveries (newspaper_id, recipient, sender, idempotency_key)
            VALUES (%s, %s, %s, %s)
            """, (issue["id"], recipient, sender, key))
        return self.find_delivery(issue["id"], recipient)

    def record_attempt(self, delivery_id: int):
        self.execute("""
            UPDATE email_deliveries SET status='pending', attempts=attempts+1,
                first_attempt_at=COALESCE(first_attempt_at, UTC_TIMESTAMP()),
                last_attempt_at=UTC_TIMESTAMP(), last_error=NULL WHERE id=%s
            """, (delivery_id,))

    def record_accepted(self, delivery_id: int, provider_id: str):
        self.execute("""
            UPDATE email_deliveries SET status='accepted', provider_message_id=%s,
                accepted_at=UTC_TIMESTAMP(), last_error=NULL WHERE id=%s
            """, (provider_id, delivery_id))

    def record_failed(self, delivery_id: int, error: str):
        self.execute("UPDATE email_deliveries SET status='failed', last_error=%s WHERE id=%s",
                     (error[:255], delivery_id))

    def require_review(self, delivery_id: int):
        self.execute("""
            UPDATE email_deliveries SET status='review_required',
            last_error='Idempotency retry window expired; manually check provider dashboard' WHERE id=%s
            """, (delivery_id,))
