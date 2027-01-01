"""Write one grounded Cantonese Threads post through OpenRouter."""

import json
import os
import re
from dataclasses import replace
from importlib.resources import files
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from .briefing import (
    MAX_CARD_SUMMARY, MAX_POST_CHARS, SENTENCE_END, CardDraft, Draft, daily_draft, thread_length,
)
from .collector import DAILY_PAPERS, DAILY_READING_SLOTS, DAILY_SHORTLIST_SIZE, DAIR_AI_PAPERS, MIN_HF_UPVOTES
from .evidence import ArticleReader, source_evidence, unseen_groups
from .http import NoRedirect

UNSAFE_TEXT = re.compile(r"https?\s*[:：]|www\.|[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069<>\[\]`*@★•]", re.IGNORECASE)
SIMPLIFIED = set("风买开发这说数据实权写软稳进选览优项网络页领结论报术应转让识压测验学与现层显样众获类关读书质访")
CANTONESE = re.compile(r"[\u3400-\u9fff]")
MAX_EDITORIAL_HEADLINE = 40
CARD_LINE_HARD_LIMIT = 14


class EditorialError(RuntimeError):
    pass


def retry_validation(request, validate_reply, *, attempts: int, failure: str | None = None):
    feedback = None
    for index in range(attempts):
        reply = request(feedback)
        try:
            return validate_reply(reply, index == attempts - 1)
        except EditorialError as error:
            feedback = str(error)
    if failure is not None:
        raise EditorialError(f"{failure} {feedback}")
    return None


def complete_json(
    prompt: str,
    payload: dict,
    feedback: str | None,
    *,
    schema_name: str,
    schema: dict,
    missing_error: str = "Set OPENROUTER_API_KEY and OPENROUTER_MODEL to generate a post.",
    response_error: str = "OpenRouter did not return a readable draft.",
) -> dict:
    """Call OpenRouter with one strict JSON schema used by editorial writers."""

    token = os.environ.get("OPENROUTER_API_KEY", "").strip()
    model = os.environ.get("OPENROUTER_MODEL", "").strip()
    if not token or not model:
        raise EditorialError(missing_error)
    if feedback:
        payload = {**payload, "previous_validation_error": feedback}
    body = {
        "model": model, "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        },
        "provider": {"require_parameters": True, "data_collection": "deny"},
    }
    request = Request("https://openrouter.ai/api/v1/chat/completions", json.dumps(body).encode(),
                      {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, method="POST")
    try:
        with build_opener(NoRedirect()).open(request, timeout=90) as response:
            result = json.load(response)
            return json.loads(result["choices"][0]["message"]["content"])
    except HTTPError as error:
        raise EditorialError(f"OpenRouter returned HTTP {error.code}.") from None
    except (OSError, KeyError, IndexError, TypeError, ValueError):
        raise EditorialError(response_error) from None


def read_prompt(name: str) -> str:
    return files("feedroom").joinpath(f"prompts/{name}.v1.md").read_text(encoding="utf-8")


def object_schema(**fields: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(fields), "properties": fields}


def headline_items_schema(max_items: int, **card_fields: dict) -> dict:
    item = object_schema(event_id={"type": "string"}, headline={"type": "string"}, **card_fields)
    return object_schema(items={"type": "array", "items": item, "maxItems": max_items})


def validate_items(reply: dict, max_items: int, *, invalid_label: str = "items", limit_label: str = "events") -> list:
    if not isinstance(reply, dict) or set(reply) != {"items"} or not isinstance(reply["items"], list):
        raise EditorialError(f"Return a list of {invalid_label} in the requested JSON format.")
    items = reply["items"]
    if len(items) > max_items:
        raise EditorialError(f"Select at most {max_items} {limit_label}.")
    return items


def complete(payload: dict, feedback: str | None, *, include_cards: bool = False) -> dict:
    prompt = read_prompt("threads")
    card_fields = {}
    if include_cards:
        prompt += "\n\n" + read_prompt("cards")
        card_fields.update(
            card_title={"type": "string"},
            card_focus={"type": "string"},
            summary={"type": ["string", "null"]},
        )
    schema = headline_items_schema(1, body={"type": "string"}, **card_fields)
    return complete_json(prompt, payload, feedback, schema_name="threads_post", schema=schema)


def is_traditional_chinese(text: str) -> bool:
    return bool(CANTONESE.search(text)) and SIMPLIFIED.isdisjoint(text)


def has_complete_sentences(text: str, maximum: int) -> bool:
    endings = list(SENTENCE_END.finditer(text))
    return 1 <= len(endings) <= maximum and endings[-1].end() == len(text)


def repeats_headline(text: str, headline: str) -> bool:
    return text.rstrip("。！？.!?") == headline.rstrip("。！？.!?")


def validate_headline(headline: str, *, feedback: str | None = None) -> None:
    if not is_traditional_chinese(headline) or UNSAFE_TEXT.search(headline):
        raise EditorialError(feedback or "Use single-line Traditional Chinese headlines without links, bullets, markup or mentions.")
    if len(headline) > MAX_EDITORIAL_HEADLINE:
        raise EditorialError(feedback or f"Choose a supported point that fits in {MAX_EDITORIAL_HEADLINE} characters with its necessary qualifiers.")


def validate_summary(value: str | None, headline: str) -> str | None:
    if value is None:
        return None
    summary = value.strip() if isinstance(value, str) else ""
    if (len(summary) > MAX_CARD_SUMMARY or not has_complete_sentences(summary, 2)
            or not is_traditional_chinese(summary) or UNSAFE_TEXT.search(summary)):
        raise EditorialError(f"Use one or two single-line Traditional Chinese summary sentences up to {MAX_CARD_SUMMARY} characters, or null.")
    if repeats_headline(summary, headline):
        raise EditorialError("Use the card summary to add a detail, or return null.")
    return summary


def card_summary(value: str | None, headline: str, card_headline: str) -> tuple[str | None, str | None]:
    summary = validate_summary(value, headline)
    if summary and any(repeats_headline(summary, line) for line in card_headline.splitlines()):
        raise EditorialError("Add a detail beyond both card lines, or return null.")
    return summary, "model_returned_null" if summary is None else None


def card_line_length(value: str) -> float:
    """Estimate a compact card line in CJK equivalents, with ASCII at half width."""

    return sum(0.5 if ord(char) < 128 else 1 for char in value)


def validate_card_line(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise EditorialError(f"{label} must be a single-line string.")
    value = value.strip()
    if not value or DAILY_PREFIX.match(value):
        raise EditorialError(f"{label} must be a non-empty line without bullets or edition labels.")
    if UNSAFE_TEXT.search(value) or not (CANTONESE.search(value) or re.search(r"[A-Za-z0-9]", value)):
        raise EditorialError(f"{label} must be plain Traditional Chinese text with supported technical terms.")
    if not SIMPLIFIED.isdisjoint(value):
        raise EditorialError(f"{label} must use Traditional Chinese characters.")
    if card_line_length(value) > CARD_LINE_HARD_LIMIT:
        raise EditorialError(f"Shorten {label} to at most {CARD_LINE_HARD_LIMIT} CJK equivalents.")
    return value


DAILY_PREFIX = re.compile(r"^(?:[•●▪#]|[-+–—]|\d+(?:[)､、]|\.(?!\d))|\d{4}-\d{2}-\d{2}|每日 AI 摘要|今日最值得留意)")


def validate_story(item: dict, groups: dict, *, include_cards: bool) -> Draft:
    fields = {"event_id", "headline", "body"}
    if include_cards:
        fields.update(("card_title", "card_focus", "summary"))
    if not isinstance(item, dict) or set(item) != fields or not all(
        isinstance(item[k], str) for k in ("event_id", "headline", "body")
    ):
        raise EditorialError("Return the requested fields for one story.")
    event = item["event_id"]
    if event not in groups:
        raise EditorialError("Select an event ID from the supplied evidence.")
    headline, body = item["headline"].strip(), item["body"].strip()
    validate_headline(headline)
    if DAILY_PREFIX.match(headline) or DAILY_PREFIX.match(body):
        raise EditorialError("Start directly with the story. Omit date headers, edition labels and bullets.")
    if (not is_traditional_chinese(body) or UNSAFE_TEXT.search(body)
            or not has_complete_sentences(body, 4)
            or repeats_headline(body, headline)):
        raise EditorialError("Add original context in one to four complete Traditional Chinese sentences on one line.")
    card_headline = None
    if include_cards:
        card_title = validate_card_line(item["card_title"], "card_title")
        card_focus = validate_card_line(item["card_focus"], "card_focus")
        if card_title == card_focus or not CANTONESE.search(card_title + card_focus):
            raise EditorialError("Use two distinct lines with Hong Kong Cantonese in the card title.")
        card_headline = f"{card_title}\n{card_focus}"
        summary, reason = card_summary(item["summary"], headline, card_headline)
    else:
        summary, reason = None, None
    draft = daily_draft(groups[event], headline, body=body, include_cards=include_cards,
                        summary=summary, reason=reason, card_headline=card_headline)
    if thread_length(draft.text) > MAX_POST_CHARS:
        raise EditorialError("Shorten the post to fit the Threads limit of 500 characters.")
    return draft


def repair_card_summary(draft: CardDraft, item: dict, evidence: dict, attempts: int) -> CardDraft:
    card, = draft.cards
    if card.summary is not None:
        return draft
    event = item["event_id"]
    schema = object_schema(**{event: {"type": ["string", "null"]}})
    previous = None
    feedback = None
    for _ in range(attempts):
        payload = {"cards": {event: {
            "headline": card.headline, "body": item["body"], "source": evidence[event][0],
            "previous_summary": previous, "reason": card.summary_omission_reason,
        }}}
        try:
            reply = complete_json(read_prompt("card-repair"), payload, feedback,
                                  schema_name="daily_card_summaries", schema=schema)
        except EditorialError:
            card = replace(card, summary_omission_reason="repair_unavailable")
            break
        if not isinstance(reply, dict) or set(reply) != {event}:
            card = replace(card, summary_omission_reason="invalid_repair_response")
            feedback = "Return exactly the requested event ID."
            continue
        previous = reply[event]
        try:
            summary, reason = card_summary(previous, item["headline"], card.headline)
            feedback = None
        except EditorialError as error:
            summary, reason = None, "invalid_summary"
            feedback = str(error)
        card = replace(card, summary=summary, summary_omission_reason=reason)
        if summary is not None:
            break
    return replace(draft, cards=(card,))


def _daily_evidence(candidates: list[dict], used: set[str]) -> tuple[dict, dict]:
    """Keep all related IDs, but lead with the first source that supplies evidence."""
    groups = {}
    reader = ArticleReader()
    evidence = {}
    reading_kept = 0
    for group in unseen_groups(candidates, used):
        group = [
            item for item in group
            if item["section"] == "latest" or item["source"] == DAIR_AI_PAPERS.name
            or (item["source"] == DAILY_PAPERS and item.get("upvotes", 0) >= MIN_HF_UPVOTES)
        ]
        if not group:
            continue
        if group[0]["section"] == "reading":
            if reading_kept >= DAILY_READING_SLOTS:
                continue
        usable = []
        for item in group[:3]:
            source = source_evidence(item, reader)
            if source["snippet"] or source["article_excerpt"]:
                usable.append((item, source))
        if not usable:
            continue
        event = f"E{len(groups) + 1}"
        primary = usable[0][0]
        groups[event] = [primary, *(item for item in group if item is not primary)]
        evidence[event] = [source for _, source in usable]
        if primary["section"] == "reading":
            reading_kept += 1
        if len(groups) >= DAILY_SHORTLIST_SIZE:
            break
    return groups, evidence


def write_draft(
    result: dict, used: set[str], *, day: str | None = None, include_cards: bool = False,
) -> Draft | None:
    groups, evidence = _daily_evidence(result["candidates"], used)
    if not groups:
        return None

    payload = {"collected_at": result.get("collected_at"), "events": [
        {"event_id": event, "lane": groups[event][0]["section"], "sources": sources}
        for event, sources in evidence.items()
    ]}
    # A valid draft can spend the remaining calls on its missing card summary.
    feedback = None
    for remaining in (2, 1, 0):
        reply = complete(payload, feedback, include_cards=include_cards)
        final = remaining == 0
        try:
            items = validate_items(reply, 1)
        except EditorialError as error:
            feedback = str(error)
            continue
        if not items:
            return None
        try:
            draft = validate_story(items[0], groups, include_cards=include_cards)
        except EditorialError as error:
            if final:
                return None
            feedback = str(error)
            continue
        if isinstance(draft, CardDraft) and not final:
            return repair_card_summary(draft, items[0], evidence, remaining)
        return draft
    raise EditorialError(f"Draft failed validation. {feedback}")
