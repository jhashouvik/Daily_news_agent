"""Read typed runtime configuration from environment variables."""
from dataclasses import dataclass
from pathlib import Path
import os
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent


def number(key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(key, str(default)))
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer") from exc
    if not low <= value <= high:
        raise ValueError(f"{key} must be between {low} and {high}")
    return value


def path(key: str, default: str) -> Path:
    value = Path(os.getenv(key, default))
    return value if value.is_absolute() else ROOT / value


@dataclass(frozen=True)
class Settings:
    openai_api_key: str
    openai_model: str
    resend_api_key: str
    email_from: str
    email_to: str
    mongo_uri: str
    db_name: str
    timezone: ZoneInfo
    schedule_hour: int
    schedule_minute: int
    retention_cleanup_day_of_week: str
    retention_cleanup_hour: int
    retry_minutes: int
    catchup_hours: int
    news_interests: str
    max_articles: int
    max_candidates: int
    lookback_hours: int
    fallback_hours: int
    min_candidates: int
    max_per_source: int
    sources_file: Path
    preview_path: Path

    @classmethod
    def load(cls):
        # Existing container environment takes precedence over a local .env.
        load_dotenv(ROOT / ".env", override=False)
        read = lambda key, default="": os.getenv(key, default).strip()
        settings = cls(
            openai_api_key=read("OPENAI_API_KEY"),
            openai_model=read("OPENAI_MODEL", "gpt-6.1-terra"),
            resend_api_key=read("RESEND_API_KEY"),
            email_from=read("EMAIL_FROM", "onboarding@resend.dev"),
            email_to=read("EMAIL_TO"),
            mongo_uri=read("MONGODB_URI"),
            db_name=read("DB_NAME", "ai_newspaper"),
            timezone=ZoneInfo(read("TIMEZONE", "Asia/Kolkata")),
            schedule_hour=number("SCHEDULE_HOUR", 7, 0, 23),
            schedule_minute=number("SCHEDULE_MINUTE", 0, 0, 59),
            retention_cleanup_day_of_week=read("RETENTION_CLEANUP_DAY_OF_WEEK", "sun").lower(),
            retention_cleanup_hour=number("RETENTION_CLEANUP_HOUR", 2, 0, 23),
            retry_minutes=number("RETRY_MINUTES", 30, 5, 120),
            catchup_hours=number("CATCHUP_HOURS", 8, 1, 23),
            news_interests=read("NEWS_INTERESTS", "AI, LLMs, agents, developer tools, AI research, AI security incidents, AI regulation, Azure"),
            max_articles=number("MAX_ARTICLES", 15, 1, 20),
            max_candidates=number("MAX_CANDIDATES", 150, 1, 300),
            lookback_hours=number("LOOKBACK_HOURS", 36, 1, 72),
            fallback_hours=number("FALLBACK_HOURS", 72, 1, 168),
            min_candidates=number("MIN_CANDIDATES", 8, 1, 100),
            max_per_source=number("MAX_PER_SOURCE", 30, 1, 50),
            sources_file=path("SOURCES_FILE", "sources.yaml"),
            preview_path=path("PREVIEW_PATH", "output/newspaper.html"),
        )
        if settings.retention_cleanup_day_of_week not in {
            "mon", "tue", "wed", "thu", "fri", "sat", "sun",
        }:
            raise ValueError(
                "RETENTION_CLEANUP_DAY_OF_WEEK must be one of "
                "mon, tue, wed, thu, fri, sat, sun"
            )
        if settings.fallback_hours < settings.lookback_hours:
            raise ValueError("FALLBACK_HOURS must be at least LOOKBACK_HOURS")
        if settings.max_articles > settings.max_candidates:
            raise ValueError("MAX_ARTICLES must not exceed MAX_CANDIDATES")
        return settings

    def validate_live(self, send: bool) -> None:
        required = {"OPENAI_API_KEY": self.openai_api_key,
                    "OPENAI_MODEL": self.openai_model,
                    "MONGODB_URI": self.mongo_uri,
                    "DB_NAME": self.db_name}
        if send:
            required.update(RESEND_API_KEY=self.resend_api_key,
                            EMAIL_FROM=self.email_from, EMAIL_TO=self.email_to)
        missing = [key for key, value in required.items() if not value]
        if missing:
            raise ValueError("Missing configuration: " + ", ".join(missing))
        if send and ("@" not in self.email_to or "," in self.email_to or
                     ";" in self.email_to or "\n" in self.email_to):
            raise ValueError("EMAIL_TO must contain one email address")
