"""Build a daily Threads post from one source-backed story."""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta, timezone
from typing import Any

from .collector import COVERAGE_SOURCES, parse_date, title_id
from .evidence import URL_TEXT, group_stories, story_keys

HKT = timezone(timedelta(hours=8), "HKT")
MAX_POST_CHARS = 500
MAX_CARD_SUMMARY = 160
SENTENCE_END = re.compile(r"[。！？]+|[.!?]+(?=\s|$)")


@dataclass(frozen=True)
class Draft:
    candidate_id: str
    title_id: str
    text: str
    related_ids: tuple[str, ...] = ()
    made_with_ai: bool = False
    source_url: str | None = None
    source_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class Card:
    headline: str
    summary: str | None
    source_name: str
    source_date: str | None
    source_url: str
    summary_omission_reason: str | None = None


@dataclass(frozen=True, kw_only=True)
class CardDraft(Draft):
    cards: tuple[Card, ...]


def assemble_draft(text: str, sources: list[tuple[dict, list[dict]]], lead_title_id: str,
                   cards: tuple[Card, ...], *, made_with_ai: bool) -> Draft:
    """Each source pairs the selected primary article with its complete evidence group."""
    lead = sources[0][0]
    urls = tuple(primary["url"] for primary, _ in sources)
    related = {key for _, group in sources for item in group for key in story_keys(item)} - story_keys(lead)
    draft = Draft(lead["id"], lead_title_id, text, tuple(sorted(related)), made_with_ai, urls[0], urls)
    return CardDraft(**vars(draft), cards=cards) if cards else draft


def source_summary(snippet: str) -> str | None:
    snippet = " ".join(URL_TEXT.sub("", snippet).split())
    endings = [match.end() for match in SENTENCE_END.finditer(snippet)]
    usable = [end for end in endings[:2] if end <= MAX_CARD_SUMMARY]
    return snippet[:usable[-1]] if usable else None


def build_card(headline: str, article: dict[str, Any], summary: str | None,
               summary_omission_reason: str | None = None) -> Card:
    # Newsletter and aggregator dates describe the coverage, not the linked article.
    source = article["source"]
    published = None if source in COVERAGE_SOURCES else parse_date(article.get("published_at"))
    return Card(headline, summary, source, published.date().isoformat() if published else None, article["url"],
                summary_omission_reason)


def format_caption(heading: str, headlines: Iterable[str], *, limit: int | None = None) -> str | None:
    text = "\n".join([heading, "", *(f"- {headline}" for headline in headlines)])
    return text if limit is None or thread_length(text) <= limit else None


def thread_length(text: str) -> int:
    """Count text as Threads does for symbols while retaining the 500 limit."""

    # Meta counts emoji by UTF-8 bytes. Count symbol code points conservatively.
    return sum(len(char.encode()) if unicodedata.category(char).startswith("S") else 1 for char in text)


def daily_draft(group: list[dict], headline: str, *, body: str | None = None,
                include_cards: bool = False, summary: str | None = None,
                reason: str | None = None, card_headline: str | None = None) -> Draft:
    article = group[0]
    text = f"{headline}\n\n{body}" if body else headline
    cards = (build_card(card_headline or headline, article, summary, reason),) if include_cards else ()
    return assemble_draft(text, [(article, group)], title_id(article["title"]), cards, made_with_ai=body is not None)


def select_draft(
    result: dict[str, Any], used: set[str], *, day: str | None = None, include_cards: bool = False,
) -> Draft | None:
    candidates = sorted(result["candidates"], key=lambda item: item["section"] != "latest")
    for group in group_stories(candidates):
        if any(used & story_keys(item) for item in group):
            continue
        for item in group:
            title = " ".join(item["title"].split())
            if title and item["summary_or_snippet"].strip() and thread_length(title) <= MAX_POST_CHARS:
                primary_first = [item, *(other for other in group if other is not item)]
                summary = source_summary(item["summary_or_snippet"]) if include_cards else None
                return daily_draft(primary_first, title, include_cards=include_cards, summary=summary)
    return None
