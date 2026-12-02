"""Build a source-grounded weekly Threads digest with paired story cards."""

from __future__ import annotations

from datetime import datetime

from .briefing import CardDraft, HKT, MAX_CARD_SUMMARY, MAX_POST_CHARS, assemble_draft, build_card, format_caption, thread_length
from .evidence import ArticleReader, source_evidence, story_keys
from .writer import (
    UNSAFE_TEXT, EditorialError, complete_json, evidence_numbers, has_complete_sentences,
    headline_items_schema, is_traditional_chinese, numbers, read_prompt, retry_validation, validate_headline,
    validate_items,
)


MAX_WEEKLY_STORIES = 3


def _caption_heading(cutoff: datetime) -> str:
    iso = cutoff.astimezone(HKT).date().isocalendar()
    return f"{iso.year}-W{iso.week:02d} | 一週回看"


def format_weekly_post(headlines: list[tuple[str, str]], *, cutoff: datetime, start: datetime) -> str | None:
    """Format the weekly caption within Threads' text limit. Source URLs go in the reply."""

    return format_caption(_caption_heading(cutoff), (headline for headline, _ in headlines), limit=MAX_POST_CHARS)


def _summary(value: object, supported_numbers: set[str], headline: str, *, label: str, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise EditorialError(f"Each selected weekly story needs a non-empty {label}.")
        return None
    if not isinstance(value, str):
        raise EditorialError(f"{label} must be a Traditional Chinese string or null.")
    value = value.strip()
    if len(value) > MAX_CARD_SUMMARY:
        raise EditorialError(f"Shorten {label} from {len(value)} to at most {MAX_CARD_SUMMARY} characters.")
    if not is_traditional_chinese(value):
        raise EditorialError(f"Write {label} in Hong Kong Cantonese with Traditional Chinese characters.")
    if UNSAFE_TEXT.search(value) or "?" in value or "？" in value:
        raise EditorialError(f"Use a single line of plain text for {label}, with no question, link or markup.")
    if not has_complete_sentences(value, 3):
        raise EditorialError(f"Use one to three complete {label} sentences, with a full stop at the end.")
    if not numbers(value) <= supported_numbers:
        raise EditorialError(f"Use only figures supported by the primary source for the {label}.")
    if value.rstrip("。！？.!?") == headline.rstrip("。！？.!?"):
        raise EditorialError(f"Use the {label} to add a concrete detail, or return null.")
    return value


def _complete_weekly(payload: dict, feedback: str | None) -> dict:
    schema = headline_items_schema(MAX_WEEKLY_STORIES, summary={"type": "string"}, detail={"type": ["string", "null"]})
    return complete_json(
        read_prompt("weekly"), payload, feedback, schema_name="weekly_threads_post", schema=schema,
        missing_error="Set OPENROUTER_API_KEY and OPENROUTER_MODEL to generate a weekly post.",
        response_error="OpenRouter did not return a readable weekly draft.",
    )


def _prepare_groups(groups: list[tuple[list[dict], bool]], *, reader: ArticleReader) -> list[dict]:
    """Choose one link and its supporting evidence per event."""

    prepared = {}
    # Read supplements first, trying each group's primary before spending reads on alternates.
    read_order = sorted(enumerate(groups), key=lambda entry: entry[1][1])
    for offset in range(3):
        for index, (group, daily_backed) in read_order:
            if index in prepared or offset >= len(group):
                continue
            primary = group[offset]
            source = source_evidence(primary, reader, excerpt_limit=5000)
            if source.get("snippet") or source.get("article_excerpt"):
                prepared[index] = {"group": group, "daily_backed": bool(daily_backed), "primary": primary,
                                   "primary_source": {**source, "url": primary["url"]}}
    return [prepared[index] for index in sorted(prepared)]


def _validate(reply: dict, events: dict[str, dict], *, start: datetime, cutoff: datetime) -> CardDraft | None:
    items = validate_items(reply, MAX_WEEKLY_STORIES, invalid_label="weekly items", limit_label="weekly stories")
    if not items:
        return None
    seen: set[str] = set()
    seen_keys: set[str] = set()
    included, captions = [], []
    supplements = 0
    post = None
    for item in items:
        if not isinstance(item, dict) or set(item) != {"event_id", "headline", "summary", "detail"}:
            raise EditorialError("Return event_id, headline, summary and detail for each weekly story.")
        event_id = item["event_id"]
        if not isinstance(event_id, str) or event_id not in events:
            raise EditorialError("Select a weekly event ID from the supplied evidence.")
        if event_id in seen:
            raise EditorialError("Select each weekly event only once.")
        seen.add(event_id)
        event = events[event_id]
        event_keys = {key for article in event["group"] for key in story_keys(article)}
        if seen_keys & event_keys:
            raise EditorialError("Do not select the same story from multiple weekly events.")
        seen_keys.update(event_keys)
        primary = event["primary_source"]
        claims = {key: primary[key] for key in ("title", "snippet", "article_excerpt") if key in primary}
        supported_numbers = evidence_numbers([claims])
        headline = item["headline"].strip() if isinstance(item["headline"], str) else ""
        validate_headline(headline, supported_numbers,
                          feedback="Use a short, Traditional Chinese headline grounded in the selected event.")
        summary = _summary(item["summary"], supported_numbers, headline, label="summary", required=True)
        detail = _summary(item["detail"], supported_numbers, headline, label="detail")
        if detail is not None and detail == summary:
            raise EditorialError("Use a different concrete detail for the second weekly card, or return null.")
        supplements += not event["daily_backed"]
        proposed = [*captions, (headline, event["primary"]["url"])]
        caption = format_weekly_post(proposed, cutoff=cutoff, start=start)
        if caption is not None and thread_length("\n".join(url for _, url in proposed)) <= MAX_POST_CHARS:
            included.append((event, headline, summary, detail))
            captions, post = proposed, caption

    if supplements > 1:
        raise EditorialError("Select at most one story outside the daily publication base.")
    if post is None:
        raise EditorialError("Choose fewer stories so the caption and the source-link reply both fit.")

    sources = [(event["primary"], event["group"]) for event, *_ in included]
    cards = tuple(build_card(headline, event["primary"], value) for event, headline, summary, detail in included
                  for value in (summary, detail) if value is not None)
    return assemble_draft(post, sources, sources[0][0]["title_id"], cards, made_with_ai=True)


def write_weekly_draft(
    groups: list[tuple[list[dict], bool]], *, start: datetime, cutoff: datetime,
) -> CardDraft | None:
    """Select and write a weekly draft from daily-backed and supplement groups."""

    if start.tzinfo is None or cutoff.tzinfo is None or start > cutoff:
        raise ValueError("Weekly start and cutoff must be timezone-aware and ordered.")
    events = {f"W{index}": item for index, item in enumerate(
        _prepare_groups(groups, reader=ArticleReader(follow_article_slash=True)), 1,
    )}
    if not events:
        return None
    payload = {
        "period": {"start": start.astimezone(HKT).isoformat(), "cutoff": cutoff.astimezone(HKT).isoformat()},
        "caption_budget": MAX_POST_CHARS - thread_length(_caption_heading(cutoff) + "\n"),
        "events": [{"event_id": key, "daily_backed": event["daily_backed"], "primary_source": event["primary_source"]}
                   for key, event in events.items()],
    }
    return retry_validation(
        lambda feedback: _complete_weekly(payload, feedback),
        lambda reply, _final: _validate(reply, events, start=start, cutoff=cutoff),
        attempts=2,
        failure="Weekly draft failed validation.",
    )
