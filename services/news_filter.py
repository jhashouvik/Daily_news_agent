"""Deterministic first pass: duplicates, delivered articles, and date window."""
from dataclasses import replace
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


# Words too common in AI headlines to show that two of them describe the same event.
GENERIC_WORDS = frozenset(
    "a an and are as at by for from has how in is it its of on or that the to with "
    "new says say ai artificial intelligence model models".split())
REPORTS_PER_EVENT = 2


def title_words(title: str) -> frozenset[str]:
    return frozenset(normalise_title(title).split()) - GENERIC_WORDS


def same_event(left: frozenset[str], right: frozenset[str]) -> bool:
    """Loose match used only to rank candidates, never to discard them."""
    shared = len(left & right)
    return shared >= 3 and shared / min(len(left), len(right)) >= 0.5


def rank_by_coverage(articles: list[Article]) -> list[Article]:
    """Put events reported by more outlets first, so the size cap cannot drop them."""
    clusters = []  # (words of the first report, reports)
    for article in articles:
        words = title_words(article.title)
        for seed, members in clusters:
            if same_event(seed, words):
                members.append(article)
                break
        else:
            clusters.append((words, [article]))
    lead, rest = [], []
    # sorted() is stable, so ties keep the round-robin mix of sources.
    for members, outlets in sorted(
            ((m, sum_outlets(m)) for _, m in clusters), key=lambda item: -item[1]):
        tagged = [replace(a, coverage=outlets) for a in members]
        lead.extend(tagged[:REPORTS_PER_EVENT])
        rest.extend(tagged[REPORTS_PER_EVENT:])
    return lead + rest


def sum_outlets(members: list[Article]) -> int:
    return len({article.source for article in members})


def drop_repeated_titles(articles: list[Article]) -> list[Article]:
    unique = []
    for article in articles:
        if not any(similar_title(article.title, other.title) for other in unique):
            unique.append(article)
    return unique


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
        if any(article.url == other.url or
               (article.source == other.source and similar_title(article.title, other.title))
               for other in existing):
            continue
        (current if article.published_at >= floor else fallback).append(article)
    # Identical headlines from several outlets count as coverage but are sent once.
    unique = drop_repeated_titles(rank_by_coverage(current))
    if len(unique) < min_candidates:
        unique = drop_repeated_titles(unique + rank_by_coverage(fallback))
    return unique[:max_candidates]
