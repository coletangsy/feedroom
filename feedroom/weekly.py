"""Build a Hong Kong weekly shortlist from daily publication history and sources."""

from collections.abc import Collection
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from .briefing import HKT
from .collector import (
    COVERAGE_SOURCES, DAILY_PAPERS, MIN_HF_UPVOTES, canonical_url, in_weekly_window, is_article_url,
    item_id, matches_daily, title_id, url_story_key,
)
from .evidence import ARTICLE_HOSTS, group_stories
from .journal import read_posts as daily_posts
from .threads import parse_publication_time

MAX_WEEKLY_EVENTS = 12
MAX_SUPPLEMENT_CANDIDATES = 4


def weekly_window(value: str) -> tuple[datetime, datetime]:
    cutoff = datetime.fromisoformat(value)
    if cutoff.tzinfo is None:
        raise ValueError("--as-of needs an ISO timestamp with a time zone, such as 2026-11-22T18:00:00+08:00.")
    cutoff = cutoff.astimezone(HKT)
    start = cutoff.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=cutoff.weekday())
    return start, cutoff


def weekly_publish_window(value: str | None, now: datetime) -> tuple[datetime, datetime]:
    default_cutoff = now.astimezone(HKT).replace(hour=18, minute=0, second=0, microsecond=0)
    start, cutoff = weekly_window(value if value is not None else default_cutoff.isoformat())
    if cutoff.weekday() != 6:
        raise ValueError("Weekly publishing needs a Hong Kong Sunday cutoff. Use --as-of to resume a Sunday run.")
    if cutoff > now:
        raise ValueError("The weekly cutoff has not arrived yet.")
    return start, cutoff


def has_original_source(item: dict) -> bool:
    # Issue, coverage and submission dates do not establish the article's date.
    source = item["source"]
    return source not in COVERAGE_SOURCES and (
        item["section"] == "latest" or (source == DAILY_PAPERS and item.get("upvotes", 0) >= MIN_HF_UPVOTES)
    )


def daily_story_references(posts: dict, start: datetime, cutoff: datetime) -> tuple[set[str], set[str]]:
    keys = set()
    links = set()
    for key, post in posts.items():
        if ":" in key or not isinstance(post, dict) or post.get("status") != "published":
            continue
        published_at = parse_publication_time(post.get("published_at"))
        if published_at is None or not start <= published_at <= cutoff:
            continue
        urls = post.get("source_urls")
        if not isinstance(urls, (list, tuple)):
            urls = []
        links.update(canonical_url(url) for url in [post.get("source_url"), *urls]
                     if isinstance(url, str) and is_article_url(url))
        related = post.get("related_ids")
        if not isinstance(related, (list, tuple)):
            related = []
        keys.update(key for key in [post.get("candidate_id"), post.get("title_id"), *related]
                    if isinstance(key, str) and key)
    keys.update(url_story_key(url) for url in links)
    return keys, links


def weekly_groups(
    candidates: list[dict], posts: dict, start: datetime, cutoff: datetime,
    *, listed_daily_links: Collection[str] | None = None, references: tuple[set[str], set[str]] | None = None,
) -> list[tuple[list[dict], bool]]:
    keys, links = references if references is not None else daily_story_references(posts, start, cutoff)

    def from_daily(item: dict) -> bool:
        return matches_daily(item, keys)

    eligible = [item for item in candidates if has_original_source(item) and in_weekly_window(item, start, cutoff, keys)]
    eligible.sort(key=lambda item: (-item["score"], not from_daily(item)))
    daily, repeats = [], []
    supplements_by_source = {}
    for group in group_stories(eligible):
        if any(map(from_daily, group)):
            group.sort(key=lambda item: not from_daily(item))
            daily.append((group, True))
        elif group[0]["source"] in supplements_by_source:
            repeats.append((group, False))
        else:
            supplements_by_source[group[0]["source"]] = (group, False)
    if listed_daily_links is None:
        listed_daily_links = {item["url"] for item in candidates if has_original_source(item) and from_daily(item)}
    matched_keys = {url_story_key(url) for url in listed_daily_links}
    for url in sorted(links):
        story_key = url_story_key(url)
        if story_key in matched_keys:
            continue
        address = urlsplit(url)
        if address.scheme == "https" and address.netloc in ARTICLE_HOSTS:
            matched_keys.add(story_key)
            # The writer must retrieve original article text for these links.
            daily.append(([{
                "url": url, "id": item_id(url, ""), "title": url, "title_id": title_id(url),
                "source": address.netloc, "published_at": None, "summary_or_snippet": "",
            }], True))
    supplemental = [*supplements_by_source.values(), *repeats][:MAX_SUPPLEMENT_CANDIDATES]
    return daily[:MAX_WEEKLY_EVENTS - len(supplemental)] + supplemental
