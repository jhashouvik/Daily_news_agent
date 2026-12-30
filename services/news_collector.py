"""Fetch configured RSS/Atom feeds. Never scrape article pages or follow model URLs."""
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
import logging
import re
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup
import feedparser
import httpx
import yaml

from config import Settings
from models import Article

log = logging.getLogger(__name__)
MAX_FEED_BYTES = 6 * 1024 * 1024
USER_AGENT = "AI-Daily-Newspaper/1.0 (personal RSS reader)"
# Used by sources marked ai_only, i.e. broad feeds that also carry unrelated news.
AI_TERMS = re.compile(
    r"\b(AI|A\.I\.|artificial intelligence|machine learning|LLMs?|GPT[\w.-]*|OpenAI|Anthropic|"
    r"Claude|Gemini|Copilot|DeepSeek|Mistral|agentic|chatbots?)\b", re.IGNORECASE)


def plain_text(value: str, limit: int) -> str:
    soup = BeautifulSoup(value or "", "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return " ".join(soup.get_text(" ", strip=True).split())[:limit]


def canonical_url(value: str) -> str | None:
    try:
        parts = urlsplit(value.strip())
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            return None
        ignored = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref_src"}
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if not k.lower().startswith("utm_") and k.lower() not in ignored]
        # Preserve functional query parameters and their order.
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", urlencode(query), ""))
    except (TypeError, ValueError):
        return None


def parse_feed(data: bytes, source: str, now: datetime, hours: int) -> list[Article]:
    parsed = feedparser.parse(data)
    if not parsed.entries and parsed.bozo:
        raise ValueError("Feed is malformed or not RSS/Atom")
    floor = now - timedelta(hours=hours)
    seen = []
    for entry in parsed.entries:
        # Prefer actual publication date over the modification date.
        stamp = entry.get("published_parsed") or entry.get("updated_parsed")
        if not stamp:
            continue
        try:
            published = datetime(*stamp[:6], tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
        if not floor <= published <= now + timedelta(minutes=5):
            continue
        url = canonical_url(entry.get("link", ""))
        title = plain_text(entry.get("title", ""), 500)
        excerpt = plain_text(entry.get("summary", "") or entry.get("description", ""), 1800)
        if not url or not title:
            continue
        # Aggregators (Google News) name the real publisher and repeat it in the title.
        name = source
        publisher = plain_text((entry.get("source") or {}).get("title", ""), 190)
        if publisher and title.endswith(f" - {publisher}"):
            name, title = publisher, title[:-len(publisher) - 3]
        seen.append(Article(name, title, url, excerpt, published))
    return sorted(seen, key=lambda article: article.published_at, reverse=True)


def download_feed(client: httpx.Client, url: str) -> bytes:
    for attempt in range(2):
        try:
            with client.stream("GET", url) as response:
                response.raise_for_status()
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_FEED_BYTES:
                        raise ValueError("Feed exceeds the size limit")
                return bytes(chunks)
        except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in {408, 429, 500, 502, 503, 504}:
                raise
            if attempt:
                raise
            time.sleep(1)
    raise RuntimeError("Feed download failed")


def round_robin(groups: Iterable[list[Article]]) -> list[Article]:
    groups = list(groups)
    result = []
    for pos in range(max((len(g) for g in groups), default=0)):
        result.extend(g[pos] for g in groups if pos < len(g))
    return result


def collect_articles(settings: Settings, now: datetime) -> list[Article]:
    config = yaml.safe_load(settings.sources_file.read_text(encoding="utf-8"))
    sources = config.get("sources", []) if isinstance(config, dict) else []
    if not sources:
        raise ValueError("sources.yaml must contain at least one source")
    groups = []
    succeeded = 0
    # HTTP requests are only to user-configured RSS URLs.
    with httpx.Client(timeout=httpx.Timeout(15, connect=8), follow_redirects=True,
                      max_redirects=5, headers={"User-Agent": USER_AGENT,
                      "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}) as client:
        for source in sources:
            name, url = str(source["name"])[:190], canonical_url(source["url"])
            if not url:
                log.warning("Skipping invalid URL for %s", name)
                continue
            try:
                articles = parse_feed(download_feed(client, url), name, now, settings.fallback_hours)
                if source.get("ai_only"):
                    articles = [a for a in articles if AI_TERMS.search(f"{a.title} {a.excerpt}")]
                groups.append(articles[:int(source.get("limit", settings.max_per_source))])
                succeeded += 1
                log.info("%s: %d matching entries", name, len(articles))
            except (httpx.HTTPError, ValueError, OSError) as exc:
                log.warning("Feed unavailable: %s (%s)", name, type(exc).__name__)
    if not succeeded:
        raise RuntimeError("All configured news feeds failed; newspaper not sent")
    combined = round_robin(groups)
    log.info("Collected %d candidates from %d/%d sources", len(combined), succeeded, len(sources))
    return combined
