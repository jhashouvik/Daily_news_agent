"""Data exchanged between the collector, AI editor and newspaper renderer."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pydantic import BaseModel, ConfigDict


@dataclass(frozen=True)
class Article:
    source: str
    title: str
    url: str
    excerpt: str
    published_at: datetime  # timezone-aware UTC
    coverage: int = field(default=1, compare=False)  # distinct outlets reporting the event


class Category(str, Enum):
    HEADLINES = "Top AI Headlines"
    MODELS = "Models & Product Launches"
    RESEARCH = "Research Spotlight"
    TOOLS = "Developer Tools & Frameworks"
    SECURITY = "AI Security & Safety"
    INDUSTRY = "Industry Updates"


class StoryDraft(BaseModel):
    """Only IDs and editorial content come from the model, not source URLs."""
    model_config = ConfigDict(extra="forbid")
    article_ids: list[int]
    category: Category
    headline: str
    summary: str
    why_it_matters: str
    importance_score: int


class EditorialSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stories: list[StoryDraft]


@dataclass(frozen=True)
class SourceLink:
    article_id: str
    source: str
    title: str
    url: str
    published_at: datetime


@dataclass(frozen=True)
class Story:
    category: Category
    headline: str
    summary: str
    why_it_matters: str
    importance_score: int
    sources: list[SourceLink]
