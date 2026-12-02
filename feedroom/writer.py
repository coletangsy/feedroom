"""Write one grounded Cantonese Threads post through OpenRouter."""

import json
import os
import re
import unicodedata
from dataclasses import replace
from importlib.resources import files
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from .briefing import (
    MAX_CARD_SUMMARY, MAX_HEADLINES, SENTENCE_END, CardDraft, Draft, SelectedStory, build_draft, preview_day,
)
from .collector import DAILY_PAPERS, DAIR_AI_PAPERS
from .evidence import ArticleReader, group_stories, source_evidence, story_keys
from .http import NoRedirect

NUMBER = re.compile(r"[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?")
UNSAFE_TEXT = re.compile(r"https?\s*[:：]|www\.|[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069<>\[\]`*@★•]", re.IGNORECASE)
SIMPLIFIED = set("风买开发这说数据实权写软稳进选览优项网络页领结论报术应转让识压测验学与现层显样众获类关读书质访")
CANTONESE = re.compile(r"[\u3400-\u9fff]")
MAX_EDITORIAL_HEADLINE = 40


class EditorialError(RuntimeError):
    pass


class _UnsupportedSummaryFigures(EditorialError):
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
        card_fields["summary"] = {"type": ["string", "null"]}
    schema = headline_items_schema(MAX_HEADLINES, **card_fields)
    return complete_json(prompt, payload, feedback, schema_name="threads_post", schema=schema)


def numbers(text: str) -> set[str]:
    return set(NUMBER.findall(unicodedata.normalize("NFKC", text)))


def evidence_numbers(sources: list[dict]) -> set[str]:
    claims = [{key: value for key, value in source.items() if key != "coverage_end_date"} for source in sources]
    return numbers(json.dumps(claims, ensure_ascii=False))


def is_traditional_chinese(text: str) -> bool:
    return bool(CANTONESE.search(text)) and SIMPLIFIED.isdisjoint(text)


def has_complete_sentences(text: str, maximum: int) -> bool:
    endings = list(SENTENCE_END.finditer(text))
    return 1 <= len(endings) <= maximum and endings[-1].end() == len(text)


def validate_headline(headline: str, supported_numbers: set[str], *, feedback: str | None = None) -> None:
    if not is_traditional_chinese(headline) or UNSAFE_TEXT.search(headline):
        raise EditorialError(feedback or "Use single-line Traditional Chinese headlines without links, bullets, markup or mentions.")
    if len(headline) > MAX_EDITORIAL_HEADLINE:
        raise EditorialError(feedback or f"Choose a supported point that fits in {MAX_EDITORIAL_HEADLINE} characters with its necessary qualifiers.")
    if not numbers(headline) <= supported_numbers:
        raise EditorialError(feedback or "Copy figures exactly from the selected event or omit them.")


def validate_summary(value: str | None, source: dict, headline: str) -> str | None:
    if value is None:
        return None
    summary = value.strip() if isinstance(value, str) else ""
    if (len(summary) > MAX_CARD_SUMMARY or not has_complete_sentences(summary, 2)
            or not is_traditional_chinese(summary) or UNSAFE_TEXT.search(summary)):
        raise EditorialError(f"Use one or two single-line Traditional Chinese summary sentences up to {MAX_CARD_SUMMARY} characters, or null.")
    unsupported = numbers(summary) - evidence_numbers([source])
    if unsupported:
        raise _UnsupportedSummaryFigures(
            f"These figures are unsupported by the primary source: {', '.join(sorted(unsupported))}. "
            "Omit them or use the source's original values and units."
        )
    if summary.rstrip("。！？.!?") == headline.rstrip("。！？.!?"):
        raise EditorialError("Use the card summary to add a detail, or return null.")
    return summary


def card_summary(value: str | None, source: dict, headline: str) -> tuple[str | None, str | None]:
    try:
        summary = validate_summary(value, source, headline)
    except _UnsupportedSummaryFigures:
        return None, "unsupported_figures"
    return summary, "model_returned_null" if summary is None else None


def validate(reply: dict, groups: dict, evidence: dict, day: str, *, include_cards: bool = False) -> Draft | None:
    items = validate_items(reply, MAX_HEADLINES)
    if not items:
        return None

    selected = []
    selected_keys = set()
    fields = {"event_id", "headline", "summary"} if include_cards else {"event_id", "headline"}
    for item in items:
        if not isinstance(item, dict) or set(item) != fields or not isinstance(item["headline"], str):
            raise EditorialError("Return the requested fields for each item.")
        event = item["event_id"]
        if not isinstance(event, str) or event not in groups:
            raise EditorialError("Select an event ID from the supplied evidence.")
        group = groups[event]
        keys = {key for article in group for key in story_keys(article)}
        if selected_keys & keys:
            raise EditorialError("Select each event only once.")
        headline = item["headline"].strip()
        validate_headline(headline, evidence_numbers(evidence[event]))
        summary, reason = card_summary(item["summary"], evidence[event][0], headline) if include_cards else (None, None)
        selected.append(SelectedStory(headline, group, summary, reason))
        selected_keys.update(keys)

    draft = build_draft(selected, day, made_with_ai=True, include_cards=include_cards)
    if draft is None:
        raise EditorialError("Shorten the headlines to fit together within the Threads limit of 500 characters.")
    return draft


def repair_card_summaries(draft: CardDraft, items: list[dict], evidence: dict, attempts: int) -> CardDraft:
    cards = {item["event_id"]: card for item, card in zip(items, draft.cards, strict=True)}
    previous = {item["event_id"]: item["summary"] for item in items}
    feedback = None
    for _ in range(attempts):
        pending = {event: card for event, card in cards.items() if card.summary is None}
        if not pending:
            break
        payload = {"cards": {event: {
            "headline": card.headline, "source": evidence[event][0],
            "previous_summary": previous[event], "reason": card.summary_omission_reason,
        } for event, card in pending.items()}}
        schema = object_schema(**{event: {"type": ["string", "null"]} for event in pending})
        try:
            reply = complete_json(read_prompt("card-repair") + "\n" + read_prompt("cards"), payload, feedback,
                                  schema_name="daily_card_summaries", schema=schema)
        except EditorialError:
            for event, card in pending.items():
                cards[event] = replace(card, summary_omission_reason="repair_unavailable")
            break
        if not isinstance(reply, dict) or reply.keys() != pending.keys():
            for event, card in pending.items():
                cards[event] = replace(card, summary_omission_reason="invalid_repair_response")
            feedback = "Return exactly the requested event IDs."
            continue
        previous = reply
        errors = []
        for event, card in pending.items():
            try:
                summary, reason = card_summary(reply[event], evidence[event][0], card.headline)
            except EditorialError as error:
                summary, reason = None, "invalid_summary"
                errors.append(f"{event}: {error}")
            cards[event] = replace(card, summary=summary, summary_omission_reason=reason)
        feedback = " ".join(errors) or None
    return replace(draft, cards=tuple(cards.values()))


def write_draft(
    result: dict, used: set[str], *, day: str | None = None, include_cards: bool = False,
) -> Draft | None:
    groups = {}
    reader = ArticleReader()
    evidence = {}
    for group in group_stories(result["candidates"]):
        if any(used & story_keys(item) for item in group):
            continue
        group = [
            item for item in group
            if item["section"] == "latest" or item["source"] == DAIR_AI_PAPERS.name
            or (item["source"] == DAILY_PAPERS and item.get("upvotes", 0) >= 100)
        ]
        extracts = [source_evidence(item, reader) for item in group[:3]]
        usable = [(item, source) for item, source in zip(group, extracts) if source["snippet"] or source["article_excerpt"]]
        if not usable:
            continue
        event = f"E{len(groups) + 1}"
        primary = usable[0][0]
        groups[event] = [primary, *(item for item in group if item is not primary)]
        evidence[event] = [source for _, source in usable]
        if len(groups) >= 12:
            break
    if not groups:
        return None

    day = day or preview_day(result.get("collected_at"))
    payload = {"collected_at": result.get("collected_at"), "events": [
        {"event_id": event, "lane": groups[event][0]["section"], "sources": sources}
        for event, sources in evidence.items()
    ]}
    feedback = None
    for remaining in (2, 1, 0):
        reply = complete(payload, feedback, include_cards=include_cards)
        try:
            draft = validate(reply, groups, evidence, day, include_cards=include_cards)
        except EditorialError as error:
            feedback = str(error)
            continue
        if isinstance(draft, CardDraft):
            return repair_card_summaries(draft, reply["items"], evidence, remaining)
        return draft
    raise EditorialError(f"Draft failed validation. {feedback}")
