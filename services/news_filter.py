"""Deterministic first pass: duplicates, delivered articles, and date window."""
from datetime import datetime, timedelta
import re
from difflib import SequenceMatcher
import unicodedata

from models import Article


def normalise_title(title: str) -> str:
    text = unicodedata.normalize("NFKC", title).casefold()
    return " ".join(re.findall(r"\w+", text))


def similar_title(left: str, right: str) -> bool:
    if not left or not right:
        return False
    a, b = normalise_title(left), normalise_title(right)
    if a == b:
        return True
    # Avoid aggressive matching across generic or very short headlines.
    if min(len(a.split()), len(b.split())) < 5:
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.91


def select_candidates(articles: list[Article], delivered: list[dict], now: datetime,
                      lookback_hours: int, min_candidates: int,
                      max_candidates: int) -> list[Article]:
    known_urls = {row["url"] for row in delivered}
    delivered_titles = [row["title"] for row in delivered]
    current, fallback = [], []
    floor = now - timedelta(hours=lookback_hours)
    for article in articles:
        if article.url in known_urls or any(similar_title(article.title, t) for t in delivered_titles):
            continue
        # Keep different reports of an event for the LLM to cluster; remove exact URLs
        # and tightly matching titles within this batch.
        existing = current + fallback
        if any(article.url == other.url or similar_title(article.title, other.title) for other in existing):
            continue
        (current if article.published_at >= floor else fallback).append(article)
    if len(current) < min_candidates:
        current.extend(fallback)
    return current[:max_candidates]
