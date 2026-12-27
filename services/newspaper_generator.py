"""Render mobile-friendly, email-safe HTML and a plain-text alternative."""
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from config import ROOT
from models import Category, Story

TEMPLATES = Environment(loader=FileSystemLoader(ROOT / "templates"),
                        autoescape=select_autoescape(["html", "xml"]),
                        trim_blocks=True, lstrip_blocks=True)


def render_newspaper(issue_date: date, stories: list[Story], sample=False):
    groups = [(category.value, [s for s in stories if s.category == category])
              for category in Category]
    groups = [(title, items) for title, items in groups if items]
    date_label = f"{issue_date:%A}, {issue_date.day} {issue_date:%B %Y}"
    subject = f"The AI Daily | {issue_date.day} {issue_date:%b %Y}"
    if sample:
        subject = "[SAMPLE] " + subject
    html = TEMPLATES.get_template("newspaper.html").render(
        date_label=date_label, date_iso=issue_date.isoformat(),
        story_count=len(stories), groups=groups, sample=sample)
    lines = [subject, "Your personal briefing on artificial intelligence.",
             "SAMPLE: placeholder stories, not current news." if sample else
             "AI-assisted summaries of source feed excerpts; verify important claims at the source."]
    for category, items in groups:
        lines.extend(["", category.upper()])
        for story in items:
            lines.extend(["", story.headline, story.summary, "Why it matters: " + story.why_it_matters])
            lines.extend(f"Source: {source.source} ({source.published_at.date()} UTC) — {source.url}"
                         for source in story.sources)
    return subject, html, "\n".join(lines)


def write_preview(path: Path, html: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
