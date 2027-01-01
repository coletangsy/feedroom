#!/usr/bin/env python3
"""Collect high-signal current and durable AI reading into deterministic JSON."""

import argparse
import gzip
import hashlib
import html
import io
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Set
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
from itertools import zip_longest
from typing import Any

from .http import NoRedirect, PublicHTTPSHandler, SameHostRedirect, require_https_url


LOOKBACK_HOURS = 36
READING_LOOKBACK_DAYS = 90
SNIPPET_LENGTH = 1200
DAILY_SHORTLIST_SIZE = 12
DAILY_READING_SLOTS = 3
READING_SHORTLIST_SIZE = 8
GITHUB_RELEASE_WEIGHT = 2
USER_AGENT = "feedroom/0.1 (+https://github.com/coletangsy/feedroom)"
SCOPED_TERMS = (
    "ai", "artificial intelligence", "llm", "language model", "gpt", "gemini",
    "claude", "agent", "machine learning", "deep learning", "data science",
    "mlops", "inference", "embedding", "benchmark", "transformer", "rag",
    "hugging face", "openai", "anthropic", "deepmind", "model",
    "cursor", "deepseek", "qwen", "mistral", "grok", "xai", "ollama", "nvidia",
    "data engineering", "data platform", "recommendation", "recommender",
    "experimentation", "a/b test", "forecasting",
)
IMPACT_TERMS = (
    "release", "launch", "api", "model", "benchmark", "open source", "security",
    "safety", "privacy", "policy", "regulation", "governance", "inference",
    "training", "research", "agent", "breaking", "deprecat", "performance",
)
READING_TERMS = (
    "analysis", "architecture", "case study", "deep dive", "explained", "guide",
    "lessons", "postmortem", "tutorial", "evaluation", "benchmark", "research",
    "paper", "scaling", "inference", "training", "dataset", "reproducibility",
    "interpretability",
    "study", "report", "methodology", "findings",
)


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    weight: int


FEEDS = (
    Feed("OpenAI", "https://openai.com/news/rss.xml", 5),
    Feed("Claude", "https://claude.com/resources/articles/rss.xml", 5),
    Feed("Google AI", "https://blog.google/technology/ai/rss/", 5),
    Feed("Google DeepMind", "https://deepmind.google/blog/rss.xml", 3),
    Feed("Google Research", "https://research.google/blog/rss/", 3),
    Feed("Google Innovation & AI", "https://blog.google/innovation-and-ai/rss/", 4),
    Feed("Cursor", "https://cursor.com/changelog/rss.xml", 5),
    Feed("Qwen", "https://qwen.ai/research/rss", 5),
    Feed("Mistral", "https://mistral.ai/news/rss", 4),
    Feed("Ollama", "https://ollama.com/blog/rss.xml", 4),
    Feed("Meta Engineering AI Research", "https://engineering.fb.com/category/ai-research/feed/", 5),
    Feed("Microsoft Research", "https://www.microsoft.com/en-us/research/feed/", 3),
    Feed("Netflix TechBlog", "https://netflixtechblog.com/feed", 4),
    Feed("Spotify Engineering", "https://engineering.atspotify.com/feed/", 4),
    Feed("Hugging Face", "https://huggingface.co/blog/feed.xml", 5),
    Feed("Apple ML Research", "https://machinelearning.apple.com/rss.xml", 3),
    Feed("AWS Machine Learning Blog", "https://aws.amazon.com/blogs/machine-learning/feed/", 2),
    Feed("Databricks", "https://www.databricks.com/feed", 4),
    Feed("PyTorch", "https://pytorch.org/blog/feed.xml", 5),
    Feed("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", 2),
    Feed("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/", 2),
    Feed("NVIDIA Blog", "https://blogs.nvidia.com/feed/", 3),
    Feed("NVIDIA Developer", "https://developer.nvidia.com/blog/feed/", 3),
    Feed("MIT Technology Review AI", "https://www.technologyreview.com/topic/artificial-intelligence/feed/", 3),
)
TLDR_AI_FEED = Feed("TLDR AI", "https://tldr.tech/api/rss/ai", 2)
DAILY_PAPERS = "Hugging Face Daily Papers"
MIN_HF_UPVOTES = 100
DAIR_AI_PAPERS = Feed("DAIR.AI Papers", "https://academy.dair.ai/papers", 3)
GITHUB_RELEASES = (
    ("vLLM", "vllm-project/vllm"),
    ("Hugging Face Transformers", "huggingface/transformers"),
    ("OpenAI Python", "openai/openai-python"),
)
COVERAGE_SOURCES = frozenset((DAIR_AI_PAPERS.name, TLDR_AI_FEED.name, "Hacker News"))


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        return " ".join(" ".join(self.parts).split())


def clean_text(value: str | None, *, decode_entities: bool = True, close: bool = False) -> str:
    parser = TextExtractor()
    parser.feed(html.unescape(value or "") if decode_entities else value or "")
    if close:
        parser.close()
    return parser.text()


def canonical_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value.strip())
    kept_query = urllib.parse.urlencode(
        [(key, val) for key, val in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
         if not key.lower().startswith(("utm_", "ref", "source"))],
        doseq=True,
    )
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, kept_query, ""))


def item_id(url: str, title: str) -> str:
    basis = canonical_url(url) if url else "title:" + " ".join(title.lower().split())
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:20]


ARXIV_PATH = re.compile(r"/(?:abs|pdf|html)/([0-9]{4}\.[0-9]{4,5})(?:v[0-9]+)?(?:\.pdf)?/?")


def arxiv_story_key(url: str) -> str | None:
    try:
        address = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if address.scheme in {"http", "https"} and address.netloc.lower() in {
        "arxiv.org", "www.arxiv.org", "export.arxiv.org",
    }:
        if match := ARXIV_PATH.fullmatch(address.path):
            return item_id(f"https://arxiv.org/abs/{match[1]}", "")
    return None


def url_story_key(url: str) -> str:
    return arxiv_story_key(url) or item_id(url, "")


def title_id(title: str) -> str:
    return item_id("", title)


def story_keys(item: dict) -> set[str]:
    """Match replayed titles and versioned paper links even when stored IDs are stale."""
    return {item["id"], title_id(item["title"]), url_story_key(item["url"])}


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC)


def is_article_url(url: str) -> bool:
    if any(character.isspace() or ord(character) < 32 for character in url):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        return (parsed.scheme in {"http", "https"} and bool(parsed.hostname)
                and parsed.username is None and parsed.path not in {"", "/"})
    except ValueError:
        return False


def fetch(url: str, *, follow_redirects: bool = True) -> bytes:
    require_https_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/atom+xml, application/rss+xml, text/xml, text/html, */*"})
    redirect = SameHostRedirect() if follow_redirects else NoRedirect()
    opener = urllib.request.build_opener(redirect, PublicHTTPSHandler())
    limit = 8_000_000
    try:
        with opener.open(request, timeout=20) as response:
            content = response.read(limit + 1)
    except HTTPException as error:
        raise OSError(str(error)) from error
    if content.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(content)) as compressed:
            content = compressed.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Source response exceeded the byte limit.")
    return content


def text_at(element: ET.Element, names: tuple[str, ...]) -> str:
    for name in names:
        if text := element.findtext(name):
            return text.strip()
    return ""


def feed_entries(feed: Feed) -> list[dict[str, str]]:
    root = ET.fromstring(fetch(feed.url))
    atom_ns = "{http://www.w3.org/2005/Atom}"
    entries: list[dict[str, str]] = []
    for element in root.findall(".//item") + root.findall(f"{atom_ns}entry"):
        is_atom = element.tag.endswith("entry")
        title = text_at(element, ("title", f"{atom_ns}title"))
        if is_atom:
            link = next((node.attrib.get("href", "") for node in element.findall(f"{atom_ns}link") if node.attrib.get("rel", "alternate") == "alternate"), "")
            summary = text_at(element, (f"{atom_ns}summary", f"{atom_ns}content"))
            published = text_at(element, (f"{atom_ns}published", f"{atom_ns}updated"))
        else:
            link = text_at(element, ("link",))
            summary = text_at(element, ("description", "{http://purl.org/rss/1.0/modules/content/}encoded"))
            published = text_at(element, ("pubDate", "date"))
        entries.append({"title": clean_text(title), "url": link, "summary": clean_text(summary), "published_at": published})
    return entries


def tldr_issue_entries(value: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for article in re.findall(r"<article\b[^>]*>(.*?)</article>", value, re.I | re.S):
        link_match = re.search(
            r'<a\b(?=[^>]*\bclass=["\'][^"\']*\bfont-bold\b[^"\']*["\'])(?=[^>]*\bhref=["\']([^"\']+)["\'])[^>]*>',
            article,
            re.I | re.S,
        )
        title_match = re.search(r"<h3>(.*?)</h3>", article, re.I | re.S)
        summary_match = re.search(r'<div\b[^>]*class=["\'][^"\']*\bnewsletter-html\b[^"\']*["\'][^>]*>(.*?)</div>', article, re.I | re.S)
        title = clean_text(title_match.group(1) if title_match else "")
        summary = clean_text(summary_match.group(1) if summary_match else "")
        if not link_match or not title or not summary or "sponsor" in title.lower():
            continue
        entries.append({"title": title, "url": html.unescape(link_match.group(1)), "summary": summary})
    return entries


@contextmanager
def _source_errors(errors: list[dict[str, str]], source: str, exceptions=Exception, *, prefix: str = ""):
    """Keep partial results and count issue or week context against the error limit."""
    try:
        yield
    except exceptions as error:
        errors.append({"source": source, "error": (prefix + str(error))[:300]})


def tldr_entries(cutoff: datetime, errors: list[dict[str, str]], as_of: datetime | None = None) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for issue in feed_entries(TLDR_AI_FEED):
        if not in_window(issue["published_at"], cutoff, as_of or datetime.now(UTC)):
            continue
        published = parse_date(issue["published_at"])
        articles = []
        with _source_errors(errors, TLDR_AI_FEED.name, prefix=f"Issue dated {published.date()}: "):
            url = urllib.parse.urlsplit(issue["url"])
            if url.scheme != "https" or url.netloc != "tldr.tech" or not url.path.startswith("/ai/"):
                raise ValueError("Unexpected TLDR AI issue URL.")
            articles = tldr_issue_entries(fetch(issue["url"], follow_redirects=False).decode("utf-8", errors="replace"))
        entries.extend({**article, "published_at": issue["published_at"]} for article in articles)
    return entries


def dair_entries(cutoff: datetime, as_of: datetime) -> list[dict[str, str]]:
    archive = fetch(DAIR_AI_PAPERS.url, follow_redirects=False).decode("utf-8")
    weeks = set()
    for path, start_date, month, day in re.findall(
        r"""<a\b[^>]*\shref=["'](/papers/week/(\d{4}-\d{2}-\d{2})-([a-z]+)-(\d{1,2}))["']""",
        archive,
    ):
        try:
            start = datetime.fromisoformat(start_date).date()
            end = datetime.strptime(f"{start.year} {month} {day}", "%Y %B %d").date()
            if end < start:
                end = end.replace(year=end.year + 1)
        except ValueError:
            continue
        if 0 <= (end - start).days <= 7:
            weeks.add((end, path))
    if not weeks:
        raise ValueError("No DAIR.AI weekly issues found.")
    issue = max((week for week in weeks if cutoff.date() <= week[0] < as_of.date()), default=None)
    if issue is None:
        return []
    end, path = issue
    url = urllib.parse.urljoin(DAIR_AI_PAPERS.url, path)
    page = fetch(url, follow_redirects=False).decode("utf-8")
    entries = []
    for path, card in re.findall(
        r"""<a\b[^>]*\shref=["'](/papers/[\w][\w.-]*)["'][^>]*>(.*?)</a>""", page, re.S,
    ):
        heading = re.search(r"<h3\b[^>]*>(.*?)</h3>", card, re.S)
        paragraph = re.search(r"<p\b[^>]*>(.*?)</p>", card, re.S)
        title = clean_text(heading[1]) if heading else ""
        summary = clean_text(paragraph[1]) if paragraph else ""
        if title and summary:
            arxiv = re.search(r"-(\d{4}\.\d{4,5})(?:v\d+)?$", path)
            url = f"https://arxiv.org/abs/{arxiv[1]}" if arxiv else urllib.parse.urljoin(DAIR_AI_PAPERS.url, path)
            entries.append({"title": title, "url": url, "summary": summary, "published_at": end.isoformat()})
    if not entries:
        raise ValueError(f"No paper summaries found for DAIR.AI issue ending {end}.")
    return entries


def paper_candidates(
    cutoff: datetime, as_of: datetime, errors: list[dict[str, str]], *, filter_dates: bool = True,
) -> list[dict[str, Any]]:
    start = cutoff.date() - timedelta(days=cutoff.weekday())
    papers = {}
    fetched_weeks = set()
    while start <= as_of.date():
        year, week, _ = start.isocalendar()
        label = f"{year}-W{week:02d}"
        if week == 53:
            # Hugging Face has no week 53; it lists those papers in the next year's first week.
            label = f"{year + 1}-W01"
        start += timedelta(days=7)
        if label in fetched_weeks:
            continue
        fetched_weeks.add(label)
        with _source_errors(errors, DAILY_PAPERS, (OSError, ValueError, AttributeError, TypeError), prefix=f"{label}: "):
            rows = json.loads(fetch(f"https://huggingface.co/api/daily_papers?week={label}&limit=100", follow_redirects=False))
            for row in rows:
                paper = row.get("paper") or {}
                paper_id = paper.get("id") or ""
                upvotes = int(paper.get("upvotes") or 0)
                published = paper.get("publishedAt") or ""
                if not re.fullmatch(r"\d{4}\.\d{4,5}", paper_id) or upvotes < MIN_HF_UPVOTES:
                    continue
                if filter_dates and not in_window(published, cutoff, as_of):
                    continue
                title = clean_text(paper.get("title") or row.get("title"))
                summary = clean_text(paper.get("summary") or row.get("summary"))
                url = f"https://arxiv.org/abs/{paper_id}"
                score = score_reading_item(title, url, summary, 3) or 4
                item = candidate(DAILY_PAPERS, title, url, published, summary, score, section="reading", upvotes=upvotes)
                if item and summary and (paper_id not in papers or upvotes > papers[paper_id]["upvotes"]):
                    papers[paper_id] = item
    return list(papers.values())


def has_term(corpus: str, term: str) -> bool:
    if len(term) > 3:
        return term in corpus
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}s?(?![a-z0-9])", corpus) is not None


def score_item(title: str, url: str, summary: str, source_weight: int, *, hn_points: int = 0,
               hn_comments: int = 0, github_release: bool = False, reading: bool = False) -> int | None:
    corpus = f"{title} {url} {summary[:SNIPPET_LENGTH]}".lower()
    scoped_hits = sum(has_term(corpus, term) for term in SCOPED_TERMS)
    if not scoped_hits:
        return None
    score = source_weight + min(scoped_hits, 3)
    score += min(sum(has_term(corpus, term) for term in IMPACT_TERMS), 3)
    if hn_points or hn_comments:
        score += 4 if hn_points >= 300 or hn_comments >= 100 else 2 if hn_points >= 100 or hn_comments >= 30 else 1 if hn_points >= 30 or hn_comments >= 10 else -2
    release_signals = ("breaking", "security", "performance", "api", "model", "inference", "deprecat", "support")
    if github_release and re.search(r"\bv?\d+(?:\.\d+){1,4}\b", title, re.I) and not any(term in corpus for term in release_signals):
        score -= 4
    if reading:
        depth_hits = sum(has_term(corpus, term) for term in READING_TERMS)
        if not depth_hits:
            return None
        score += min(depth_hits, 3)
    return score


def score_reading_item(title: str, url: str, summary: str, source_weight: int) -> int | None:
    return score_item(title, url, summary, source_weight, reading=True)


def in_window(value: str, cutoff: datetime | None, as_of: datetime, *, calendar: bool = False) -> bool:
    published = parse_date(value)
    if published is None:
        return False
    date_only = value == published.date().isoformat()
    # Weekly listings use the cutoff's local calendar date. Daily runs use the actual cutoff time.
    in_time = published.date() <= as_of.date() if calendar and date_only else published <= as_of
    if not in_time or cutoff is None:
        return in_time
    return published.date() >= cutoff.date() if date_only else published >= cutoff


def in_calendar_window(value: str, start: datetime | None, as_of: datetime) -> bool:
    return in_window(value, start, as_of, calendar=True)


def matches_daily(item: dict[str, Any], keys: Set[str]) -> bool:
    return bool(keys) and not keys.isdisjoint(story_keys(item))


def in_weekly_window(
    item: dict[str, Any], start: datetime, as_of: datetime, daily_keys: Set[str],
) -> bool:
    return in_calendar_window(item["published_at"], None if matches_daily(item, daily_keys) else start, as_of)


def candidate(source: str, title: str, url: str, published_at: str, summary: str, score: int, **extra: Any) -> dict[str, Any] | None:
    published = parse_date(published_at)
    if not title or not is_article_url(url) or not published:
        return None
    return {
        "id": item_id(url, title),
        "title_id": title_id(title),
        "title": title,
        "url": canonical_url(url),
        "source": source,
        "published_at": published_at if published_at == published.date().isoformat() else published.isoformat().replace("+00:00", "Z"),
        "summary_or_snippet": summary[:SNIPPET_LENGTH],
        "score": score,
        **extra,
    }


def hn_entries(cutoff: datetime, as_of: datetime | None = None) -> list[dict[str, Any]]:
    bounds = f"created_at_i>={int(cutoff.timestamp())}"
    if as_of is not None:
        bounds += f",created_at_i<={int(as_of.timestamp())}"
    query = urllib.parse.urlencode({"tags": "story", "hitsPerPage": 1000, "numericFilters": bounds})
    payload = json.loads(fetch(f"https://hn.algolia.com/api/v1/search?{query}"))
    entries: list[dict[str, Any]] = []
    for hit in payload.get("hits", []):
        title = clean_text(hit.get("title") or hit.get("story_title"))
        original_url = hit.get("url") or hit.get("story_url") or ""
        discussion_url = f"https://news.ycombinator.com/item?id={hit['objectID']}"
        url = original_url if is_article_url(original_url) else discussion_url
        points = int(hit.get("points") or 0)
        comments = int(hit.get("num_comments") or 0)
        corpus = f"{title} {original_url}".lower()
        if not any(has_term(corpus, term) for term in SCOPED_TERMS):
            continue
        if url == discussion_url and points < 100 and comments < 30:
            continue
        entries.append({"title": title, "url": url, "summary": clean_text(hit.get("story_text") or ""), "published_at": hit.get("created_at"), "points": points, "comments": comments, "discussion_url": discussion_url})
    return entries


def github_entries(name: str, repository: str) -> list[dict[str, str]]:
    payload = json.loads(fetch(f"https://api.github.com/repos/{repository}/releases?per_page=10"))
    return [{
        "title": f"{name} {release.get('name') or release.get('tag_name')}",
        "url": release.get("html_url", ""),
        "summary": clean_text(release.get("body") or ""),
        "published_at": release.get("published_at") or release.get("created_at") or "",
    } for release in payload if not release.get("draft")]


def _reading_shortlist(popular: list[dict[str, Any]], curated: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [*popular[:1], *curated[:1], *popular[1:], *curated[1:]][:READING_SHORTLIST_SIZE]


def _order_daily(latest: list[dict[str, Any]], reading: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep fresh news in front and leave later papers available for the Thursday snapshot."""
    papers = reading[:DAILY_READING_SLOTS]
    news = latest[:max(DAILY_SHORTLIST_SIZE - len(papers), 0)]
    shortlist = [*news, *papers]
    leftover_news = latest[len(news):]
    if len(shortlist) < DAILY_SHORTLIST_SIZE:
        pad = DAILY_SHORTLIST_SIZE - len(shortlist)
        shortlist.extend(leftover_news[:pad])
        leftover_news = leftover_news[pad:]
    return [*shortlist, *reading[len(papers):], *leftover_news]


def _order_candidates(
    raw_candidates: list[dict[str, Any]], *, daily_keys: Set[str], published_ids: Set[str],
    daily: bool = True,
) -> list[dict[str, Any]]:
    """Prioritize covered stories, then keep daily news ahead of a small paper minority."""
    def rank(item: dict[str, Any]) -> tuple:
        return (not matches_daily(item, daily_keys), item["section"] != "latest",
                -item.get("upvotes", 0), -item["score"], item["published_at"])

    ordered, latest, popular, curated = [], [], [], []
    known_titles: set[str] = set()
    known_ids: set[str] = set()
    known_urls: set[str] = set()
    for item in sorted(raw_candidates, key=rank):
        story_key = url_story_key(item["url"])
        if item["id"] in known_ids or item["title_id"] in known_titles or story_key in known_urls:
            continue
        covered = matches_daily(item, daily_keys)
        if item["score"] < 4 and not covered:
            continue
        known_titles.add(item["title_id"])
        known_ids.add(item["id"])
        known_urls.add(story_key)
        if covered:
            ordered.append(item)
        elif item["section"] == "latest":
            latest.append(item)
        elif item["section"] == "reading" and published_ids.isdisjoint((item["id"], item["title_id"], story_key)):
            papers = curated if item["source"] == DAIR_AI_PAPERS.name else popular
            papers.append(item)

    reading = _reading_shortlist(popular, curated)
    if daily:
        ordered.extend(_order_daily(latest, reading))
        return ordered
    for pair in zip_longest(latest, reading):
        ordered.extend(item for item in pair if item is not None)
    return ordered


def collect(
    lookback_hours: int, max_items: int, reading_lookback_days: int = READING_LOOKBACK_DAYS,
    *, as_of: datetime | None = None, published_ids: Set[str] = frozenset(), include_aggregators: bool = True,
    week_start: datetime | None = None, daily_keys: Set[str] = frozenset(), reading_only: bool = False,
) -> dict[str, Any]:
    now = as_of or datetime.now(UTC)
    cutoff = now - timedelta(hours=lookback_hours)
    reading_cutoff = now - timedelta(days=reading_lookback_days)
    errors: list[dict[str, str]] = []
    raw_candidates: list[dict[str, Any]] = []

    def add_candidate(entry: dict, source: str, score: int | None, *, section: str = "latest", **extra) -> None:
        if score is None:
            return
        if item := candidate(source, entry["title"], entry["url"], entry["published_at"], entry["summary"],
                            score, section=section, **extra):
            raw_candidates.append(item)

    def add_feed_entries(feed: Feed, entries: list[dict]) -> None:
        for entry in entries:
            if week_start is not None or in_window(entry["published_at"], cutoff, now):
                score = score_item(entry["title"], entry["url"], entry["summary"], feed.weight)
                add_candidate(entry, feed.name, score)

    if not reading_only:
        for feed in FEEDS:
            with _source_errors(errors, feed.name):
                add_feed_entries(feed, feed_entries(feed))

        if include_aggregators:
            with _source_errors(errors, TLDR_AI_FEED.name):
                add_feed_entries(TLDR_AI_FEED, tldr_entries(cutoff, errors, now))
            with _source_errors(errors, "Hacker News"):
                for entry in hn_entries(cutoff, now):
                    score = score_item(entry["title"], entry["url"], entry["summary"], 1,
                                       hn_points=entry["points"], hn_comments=entry["comments"])
                    if score is not None and in_window(entry["published_at"], cutoff, now):
                        add_candidate(entry, "Hacker News", score, points=entry["points"], comments=entry["comments"],
                                      discussion_url=entry["discussion_url"])

        for name, repository in GITHUB_RELEASES:
            with _source_errors(errors, name):
                for entry in github_entries(name, repository):
                    score = score_item(entry["title"], entry["url"], entry["summary"], GITHUB_RELEASE_WEIGHT, github_release=True)
                    if score is not None and (week_start is not None or in_window(entry["published_at"], cutoff, now)):
                        add_candidate(entry, name, score, tags=["github-release"])

    paper_start = reading_cutoff
    if week_start is not None:
        # A confirmed daily post can carry a paper over from the previous listing.
        paper_start = week_start - timedelta(days=7) if daily_keys else week_start
    raw_candidates.extend(paper_candidates(paper_start, now, errors, filter_dates=week_start is None))
    if include_aggregators:
        with _source_errors(errors, DAIR_AI_PAPERS.name, (OSError, ValueError)):
            for entry in dair_entries(reading_cutoff, now):
                score = score_reading_item(entry["title"], entry["url"], entry["summary"], DAIR_AI_PAPERS.weight)
                add_candidate(entry, DAIR_AI_PAPERS.name, score or 4, section="reading")
    listed_daily_links = set()
    if week_start is not None:
        listed_daily_links = {item["url"] for item in raw_candidates if matches_daily(item, daily_keys)}
        raw_candidates = [item for item in raw_candidates if in_weekly_window(item, week_start, now, daily_keys)]

    ordered = _order_candidates(
        raw_candidates, daily_keys=daily_keys, published_ids=published_ids, daily=week_start is None,
    )
    result = {"collected_at": now.isoformat().replace("+00:00", "Z"), "lookback_hours": lookback_hours,
              "reading_lookback_days": reading_lookback_days, "candidates": ordered[:max_items], "collection_errors": errors}
    if week_start is not None:
        result["listed_daily_links"] = sorted(listed_daily_links)
    return result


def add_arguments(parser: argparse.ArgumentParser, *, replay: bool = True) -> None:
    parser.add_argument("--lookback-hours", type=int, default=LOOKBACK_HOURS)
    parser.add_argument("--reading-lookback-days", type=int, default=READING_LOOKBACK_DAYS)
    parser.add_argument("--max-items", type=int, default=40)
    if replay:
        parser.add_argument("--as-of", help="ISO timestamp or date at 08:00 Hong Kong time.")


def collect_from_args(args: argparse.Namespace, *, published_ids: Set[str] = frozenset()) -> dict[str, Any]:
    value = getattr(args, "as_of", None)
    as_of = parse_date(value)
    if value and as_of is None:
        raise ValueError("--as-of must be an ISO date or timestamp.")
    return collect(args.lookback_hours, args.max_items, args.reading_lookback_days,
                   as_of=as_of, published_ids=published_ids)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    args = parser.parse_args()
    print(json.dumps(collect_from_args(args), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
