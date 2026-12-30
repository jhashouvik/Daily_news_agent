"""MongoDB persistence for articles, issues, locks, and email deliveries."""
from contextlib import contextmanager
from datetime import date, datetime, timezone, timedelta
import hashlib
import uuid

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError


def utc_naive(stamp: datetime) -> datetime:
    return stamp.astimezone(timezone.utc).replace(tzinfo=None)


class Repository:
    def __init__(self, database):
        self.db = database

    def _document(self, document):
        if not document:
            return None
        result = dict(document)
        result["id"] = str(result["_id"])
        result.pop("_id", None)
        return result

    @contextmanager
    def workflow_lock(self, name="ai_daily_newspaper_workflow"):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        expires = now + timedelta(minutes=10)
        row = self.db.workflow_locks.find_one_and_update(
            {"_id": name, "$or": [
                {"expires_at": {"$lte": now}},
                {"locked": {"$ne": True}},
            ]},
            {"$set": {"locked": True, "expires_at": expires, "acquired_at": now}},
            upsert=False,
            return_document=ReturnDocument.AFTER,
        )
        if not row:
            try:
                self.db.workflow_locks.insert_one({
                    "_id": name,
                    "locked": True,
                    "expires_at": expires,
                    "acquired_at": now,
                })
                row = True
            except DuplicateKeyError:
                row = None
        acquired = bool(row)
        try:
            yield acquired
        finally:
            if acquired:
                self.db.workflow_locks.delete_one({"_id": name})

    def prior_articles(self, now, days=30):
        since = utc_naive(now - timedelta(days=days))
        deliveries = list(self.db.email_deliveries.find(
            {"status": "accepted", "accepted_at": {"$gte": since}},
            {"newspaper_id": 1},
        ))
        newspaper_ids = [delivery["newspaper_id"] for delivery in deliveries]
        links = list(self.db.newspaper_articles.find(
            {"newspaper_id": {"$in": newspaper_ids}},
            {"article_id": 1},
        ))
        article_ids = [link["article_id"] for link in links]
        articles = list(self.db.articles.find(
            {"_id": {"$in": article_ids}},
        ).limit(800))
        return [{
            "id": str(article["_id"]),
            "url": article["url"],
            "title": article["title"],
            "headline": article["title"],
        } for article in articles]

    def upsert_articles(self, articles):
        result = []
        for article in articles:
            url_hash = hashlib.sha256(article.url.encode()).hexdigest()
            stored = self.db.articles.find_one_and_update(
                {"url_hash": url_hash},
                {"$set": {
                    "url_hash": url_hash,
                    "url": article.url,
                    "source": article.source,
                    "title": article.title,
                    "excerpt": article.excerpt,
                    "published_at": utc_naive(article.published_at),
                }},
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
            result.append({
                "id": str(stored["_id"]),
                "url": article.url,
                "source": article.source,
                "title": article.title,
                "excerpt": article.excerpt,
                "published_at": article.published_at,
                "coverage": article.coverage,
            })
        return result

    def delete_expired_data(self, cutoff_issue_date: date, cutoff_published_at: datetime):
        old_issues = list(self.db.newspapers.find(
            {"issue_date": {"$lt": cutoff_issue_date.isoformat()}},
            {"_id": 1},
        ))
        old_issue_ids = [issue["_id"] for issue in old_issues]

        deleted_links = 0
        deleted_newspapers = 0
        if old_issue_ids:
            deleted_links = self.db.newspaper_articles.delete_many(
                {"newspaper_id": {"$in": old_issue_ids}}
            ).deleted_count
            deleted_newspapers = self.db.newspapers.delete_many(
                {"_id": {"$in": old_issue_ids}}
            ).deleted_count

        retained_article_ids = self.db.newspaper_articles.distinct("article_id")
        deleted_articles = self.db.articles.delete_many({
            "published_at": {"$lt": utc_naive(cutoff_published_at)},
            "_id": {"$nin": retained_article_ids},
        }).deleted_count

        return {
            "newspaper_articles": deleted_links,
            "newspapers": deleted_newspapers,
            "articles": deleted_articles,
        }

    def issue_for_date(self, issue_date: date):
        document = self.db.newspapers.find_one({"issue_date": issue_date.isoformat()})
        return self._document(document)

    def save_issue(self, issue_date, subject, html, text, stories):
        issue_id = ObjectId()
        self.db.newspapers.insert_one({
            "_id": issue_id,
            "issue_date": issue_date.isoformat(),
            "issue_key": str(uuid.uuid4()),
            "subject": subject,
            "html_content": html,
            "text_content": text,
            "story_count": len(stories),
            "generated_at": datetime.now(timezone.utc).replace(tzinfo=None),
        })
        for index, story in enumerate(stories, start=1):
            for source in story.sources:
                self.db.newspaper_articles.insert_one({
                    "newspaper_id": issue_id,
                    "article_id": ObjectId(source.article_id),
                    "story_number": index,
                    "category": story.category.value,
                    "headline": story.headline,
                    "summary": story.summary,
                    "why_it_matters": story.why_it_matters,
                    "importance_score": story.importance_score,
                })
        return self.issue_for_date(issue_date)

    def find_delivery(self, issue_id, recipient):
        document = self.db.email_deliveries.find_one({
            "newspaper_id": ObjectId(issue_id),
            "recipient": recipient,
        })
        return self._document(document)

    def get_or_create_delivery(self, issue, recipient, sender):
        existing = self.find_delivery(issue["id"], recipient)
        if existing:
            return existing
        key = hashlib.sha256(f'{issue["issue_key"]}:{recipient.casefold()}'.encode()).hexdigest()
        self.db.email_deliveries.update_one(
            {"newspaper_id": ObjectId(issue["id"]), "recipient": recipient},
            {"$setOnInsert": {
                "newspaper_id": ObjectId(issue["id"]),
                "recipient": recipient,
                "sender": sender,
                "idempotency_key": key,
                "status": "pending",
                "attempts": 0,
                "first_attempt_at": None,
                "last_attempt_at": None,
                "accepted_at": None,
                "last_error": None,
                "provider_message_id": None,
            }},
            upsert=True,
        )
        return self.find_delivery(issue["id"], recipient)

    def record_attempt(self, delivery_id):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        delivery = self.db.email_deliveries.find_one({"_id": ObjectId(delivery_id)})
        first_attempt = delivery["first_attempt_at"] if delivery else None
        self.db.email_deliveries.update_one(
            {"_id": ObjectId(delivery_id)},
            {"$set": {
                "status": "pending",
                "first_attempt_at": first_attempt or now,
                "last_attempt_at": now,
                "last_error": None,
            }, "$inc": {"attempts": 1}},
        )

    def record_accepted(self, delivery_id, provider_id):
        self.db.email_deliveries.update_one(
            {"_id": ObjectId(delivery_id)},
            {"$set": {
                "status": "accepted",
                "provider_message_id": provider_id,
                "accepted_at": datetime.now(timezone.utc).replace(tzinfo=None),
                "last_error": None,
            }},
        )

    def record_failed(self, delivery_id, error):
        self.db.email_deliveries.update_one(
            {"_id": ObjectId(delivery_id)},
            {"$set": {"status": "failed", "last_error": error[:255]}},
        )

    def require_review(self, delivery_id):
        self.db.email_deliveries.update_one(
            {"_id": ObjectId(delivery_id)},
            {"$set": {
                "status": "review_required",
                "last_error": "Idempotency retry window expired; manually check provider dashboard",
            }},
        )
