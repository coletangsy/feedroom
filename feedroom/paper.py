"""Reuse the daily reading shortlist and write one paper post from its abstract."""

import json
import re
from datetime import datetime
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from .briefing import HKT, MAX_CARD_SUMMARY, MAX_POST_CHARS, Draft, thread_length
from .collector import DAILY_PAPERS, DAIR_AI_PAPERS, MIN_HF_UPVOTES, clean_text, item_id, parse_date, title_id
from .evidence import ArticleReader, URL_TEXT, story_keys
from .writer import EditorialError, UNSAFE_TEXT, complete_json, object_schema, read_prompt, retry_validation, validate_summary

ARXIV_PAPER = re.compile(r"https://arxiv\.org/abs/(\d{4}\.\d{4,5})(?:v\d+)?")
ABSTRACT = re.compile(r'''<blockquote\b[^>]*\bclass=["'][^"']*\babstract\b[^"']*["'][^>]*>(.*?)</blockquote>''', re.S)
PAPER_SOURCES = (DAILY_PAPERS, DAIR_AI_PAPERS.name)


def paper_text(day: str, title: str, summary: str = "") -> str:
    caption = f"{day} | 今日讀一篇\n\n{title}"
    return f"{caption}\n{summary}" if summary else caption


def save_reading(path: Path, result: dict) -> None:
    snapshot = {
        "collected_at": result["collected_at"],
        "candidates": [item for item in result["candidates"] if item["section"] == "reading"],
        "collection_errors": [error for error in result["collection_errors"] if error["source"] in PAPER_SOURCES],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        temporary.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)


def load_reading(path: Path, now: datetime) -> dict | None:
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        collected_at = parse_date(snapshot["collected_at"])
        if (collected_at is not None and collected_at <= now
                and collected_at.astimezone(HKT).date() == now.astimezone(HKT).date()
                and isinstance(snapshot["candidates"], list) and isinstance(snapshot["collection_errors"], list)):
            return snapshot
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def select_paper(cached: dict | None, refresh, used: set[str], *, day: str, provided: bool = False) -> dict:
    reader = ArticleReader(limit=16)
    rejected = set()
    errors = []

    def batches():
        if cached is not None:
            yield "provided" if provided else "cached", cached
            if provided:
                return
        yield "fresh", refresh(used)

    for source, result in batches():
        if not isinstance(result["candidates"], list) or not isinstance(result["collection_errors"], list):
            raise ValueError("Expected candidate and collection error lists in collector JSON.")
        errors.extend(result["collection_errors"])
        checked = rejected.copy()
        for item in result["candidates"]:
            if not isinstance(item, dict) or item.get("section") != "reading":
                continue
            publisher = item.get("source")
            upvotes = item.get("upvotes")
            if publisher not in PAPER_SOURCES:
                continue
            if publisher == DAILY_PAPERS and (not isinstance(upvotes, int) or upvotes < MIN_HF_UPVOTES):
                continue
            # shortcut: DAIR-only URLs need a verified publisher link before they can be used.
            url, title = item.get("url"), item.get("title")
            if not isinstance(url, str) or not isinstance(title, str) or not title.strip():
                continue
            match = ARXIV_PAPER.fullmatch(url)
            if not match or UNSAFE_TEXT.search(title) or item.get("id") != item_id(url, title):
                continue
            if thread_length(paper_text("YYYY-MM-DD", title) + "\n") > MAX_POST_CHARS - 2:
                continue
            keys = story_keys(item)
            paper_id = match[1]
            if keys & used or paper_id in checked:
                continue
            checked.add(paper_id)
            match = ABSTRACT.search(reader.page(url).decode("utf-8", errors="replace"))
            block = match[1] if match else ""
            abstract = clean_text(block, decode_entities=False, close=True).removeprefix("Abstract:").strip()
            if not abstract:
                errors.append({"source": url, "error": "No original paper abstract could be verified."})
                continue
            draft = write_paper(item, keys, URL_TEXT.sub("[link]", abstract[:5000]), day=day)
            if draft is not None:
                return {"draft": draft, "candidate_source": source, "collection_errors": errors}
            rejected.add(paper_id)
            errors.append({"source": url, "error": "No validated paper summary could fit in the post."})
    return {"draft": None, "candidate_source": source, "collection_errors": errors}


def write_paper(item: dict, keys: set[str], abstract: str, *, day: str) -> Draft | None:
    url = item["url"]
    prompt = read_prompt("paper")
    schema = object_schema(summary={"type": "string"})
    budget = MAX_POST_CHARS - thread_length(paper_text(day, item["title"]) + "\n")
    payload = {"title": item["title"], "abstract": abstract, "summary_budget": min(budget, MAX_CARD_SUMMARY)}

    request = partial(complete_json, prompt, payload, schema_name="daily_paper", schema=schema)

    def validate(reply, _final):
        if not isinstance(reply, dict) or set(reply) != {"summary"} or not isinstance(reply["summary"], str):
            raise EditorialError("Return a required summary in the requested JSON format.")
        summary = validate_summary(reply["summary"], item["title"])
        text = paper_text(day, item["title"], summary)
        if thread_length(text) > MAX_POST_CHARS:
            raise EditorialError("Shorten the summary so the entire post fits within 500 characters.")
        lead_title_id = title_id(item["title"])
        return Draft(item["id"], lead_title_id, text, tuple(sorted(keys - {item["id"], lead_title_id})),
                     made_with_ai=True, source_url=url, source_urls=(url,))

    return retry_validation(request, validate, attempts=2)
