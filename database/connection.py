"""MongoDB bootstrap and bounded retry while the database starts."""
from contextlib import contextmanager
import logging
import time
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from config import ROOT, Settings

log = logging.getLogger(__name__)


def connect(settings: Settings, attempts: int = 6):
    for attempt in range(1, attempts + 1):
        try:
            client = MongoClient(
                settings.mongo_uri,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
                socketTimeoutMS=20000,
                retryWrites=True,
            )
            client.admin.command("ping")
            database = client[settings.db_name]
            log.info("Connected to MongoDB database %s", settings.db_name)
            return client, database
        except PyMongoError as exc:
            log.warning("MongoDB connection failed (database=%s, error=%s, attempt=%d/%d)",
                        settings.db_name, type(exc).__name__, attempt, attempts)
            if attempt == attempts:
                raise
            time.sleep(3)


@contextmanager
def database_session(settings: Settings, attempts: int = 6):
    client, database = connect(settings, attempts)
    try:
        yield database
    finally:
        client.close()


def initialise_schema(database) -> None:
    database.articles.create_index("url_hash", unique=True)
    database.articles.create_index([("published_at", -1)])
    database.newspapers.create_index("issue_date", unique=True)
    database.newspaper_articles.create_index("newspaper_id")
    database.newspaper_articles.create_index("article_id")
    database.email_deliveries.create_index(
        [("newspaper_id", 1), ("recipient", 1)], unique=True)
    database.email_deliveries.create_index("idempotency_key", unique=True)
    log.info("MongoDB indexes ready")
