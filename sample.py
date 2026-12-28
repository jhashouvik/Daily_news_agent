"""Clearly marked fictional fixtures, usable without API keys or MongoDB."""
from datetime import date, datetime, timezone

from models import Category, SourceLink, Story

SAMPLE_DATE = date(2026, 12, 20)


def sample_stories() -> list[Story]:
    fixtures = [
        (Category.HEADLINES, "Small language models move closer to everyday applications",
         "In this illustrative scenario, a research team demonstrates a smaller model designed for practical assistant tasks. The emphasis shifts from raw model size to reliability, latency and the ability to complete useful workflows.",
         "Smaller models can make it easier to prototype automated services without hosting large inference systems.", "OpenAI", "https://openai.com/news/"),
        (Category.MODELS, "A new generation of multimodal assistants",
         "This mock release explores how text and image inputs could be combined in a single developer API. Applications might use a shared interface to analyse documents, photos and questions.",
         "A unified API could simplify the architecture of multimodal applications.", "Google DeepMind", "https://deepmind.google/blog/"),
        (Category.RESEARCH, "Measuring the reliability of tool-using agents",
         "A fictional research paper evaluates how well assistants select tools and recover from failure. It illustrates the importance of measuring complete workflows rather than judging a single answer.",
         "Teams building agents should test realistic sequences of tasks and not just model output quality.", "arXiv", "https://arxiv.org/"),
        (Category.TOOLS, "Open-source tooling makes AI workflows easier to inspect",
         "This sample describes a hypothetical tool that records model requests, tool calls and validation failures. It demonstrates how developers could diagnose individual stages of an AI pipeline.",
         "Better visibility helps developers troubleshoot deployed agents and improve their reliability.", "Hugging Face", "https://huggingface.co/blog"),
        (Category.INDUSTRY, "Businesses experiment with scheduled AI assistants",
         "An example industry update considers how teams could automate repetitive information gathering. It contrasts always-on cloud services with scripts that stop when a laptop is shut down.",
         "A small hosted background service can turn a useful prototype into a recurring workflow.", "TechCrunch", "https://techcrunch.com/category/artificial-intelligence/"),
    ]
    return [
        Story(category, headline, summary, why, 10 - i,
              [SourceLink(str(i + 1), source, headline, url,
                          datetime(2026, 12, 19, 12, tzinfo=timezone.utc))])
        for i, (category, headline, summary, why, source, url) in enumerate(fixtures)
    ]
