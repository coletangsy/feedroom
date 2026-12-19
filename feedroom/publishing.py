"""Coordinate a single public post per account, Hong Kong date and slot."""

from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from .briefing import HKT, MAX_POST_CHARS, Card, thread_length
from .card_render import render_cards
from .evidence import arxiv_story_key
from .journal import JournalError
from .threads import ThreadsError


def wait_for_containers(threads, *container_ids: str) -> str:
    # Give Threads time to process the upload, then poll at most once per minute.
    for delay in (30, 60, 60, 60, 60):
        sleep(delay)
        pending = []
        for container_id in container_ids:
            status = threads.status(container_id)
            if status == "IN_PROGRESS":
                pending.append(container_id)
            elif status != "FINISHED":
                return status
        if not pending:
            return "FINISHED"
        container_ids = tuple(pending)
    return "IN_PROGRESS"


def card_alt_text(card: Card) -> str:
    return "\n".join(filter(None, (card.headline, card.summary, card.source_name)))


def _update_post(journal, posts: dict, key: str, revision: str | None, **changes) -> bool:
    return journal.write({**posts, key: {**posts[key], **changes}}, revision)


def prepare_card_post(journal, threads, media, day: str, posts: dict, revision: str | None) -> None:
    post = posts[day]
    cards = tuple(Card(**card) for card in post["cards"])
    children = post.get("card_children", [])
    if len(children) > len(cards):
        raise ThreadsError(f"The saved image containers do not match the card draft for {day}.")
    urls = ()
    if len(cards) == 1 or len(children) < len(cards):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "cards"
            if ":" not in day and (len(cards) > 1 or post["text"].startswith(f"{day} | 每日 AI 摘要\n")):
                # Keep the original layout when resuming an interrupted roundup.
                paths = render_cards(cards, output, legacy_daily=True)
            else:
                paths = render_cards(cards, output, weekly=day.endswith(":weekly"))
            urls = media.upload(day.partition(":")[0], paths)

    if len(cards) == 1:
        container_id = threads.create_image(
            urls[0], alt_text=card_alt_text(cards[0]), text=post["text"], topic_tag="AI Threads",
        )
    else:
        # Keep acknowledged children so retries only create missing items.
        start = len(children)
        for card, url in zip(cards[start:], urls[start:], strict=True):
            child = threads.create_image(url, alt_text=card_alt_text(card), carousel_item=True)
            children = [*children, child]
            updated = {**post, "card_children": children}
            if not _update_post(journal, posts, day, revision, card_children=children):
                return
            posts, revision = journal.read()
            if posts.get(day) != updated:
                return
            post = updated

        status = wait_for_containers(threads, *children)
        if status in {"ERROR", "EXPIRED"}:
            if _update_post(journal, posts, day, revision, card_children=[]):
                raise ThreadsError(f"Image containers for {day} ended in {status}. Retry to recreate them.")
            return
        if status != "FINISHED":
            raise ThreadsError(f"Image containers for {day} are not ready to publish.")
        if journal.read()[1] != revision:
            return
        container_id = threads.create_carousel(post["text"], tuple(children), topic_tag="AI Threads")

    _update_post(journal, posts, day, revision, status="ready", container_id=container_id, link_attachment=None)


def _save_confirmed_id(journal, key: str, post_id: str, status: str, *, reply: bool = False) -> dict:
    """Retry only the journal write. A concurrent confirmation must agree on the ID."""
    expected = "reply_publishing" if reply else "publishing"
    field = "reply_post_id" if reply else "post_id"
    changes: dict[str, str | None] = {"status": status, field: post_id}
    if not reply:
        changes["published_at"] = None

    for _ in range(12):
        posts, revision = journal.read()
        saved = posts[key]
        if saved["status"] == status and saved.get(field) == post_id:
            return saved
        if saved["status"] != expected:
            action = "publishing the reply" if reply else "publishing"
            raise ThreadsError(f"Journal for {key} changed while Threads was {action}.")
        if _update_post(journal, posts, key, revision, **changes):
            return {**saved, **changes}
    label = "reply" if reply else "published post"
    raise ThreadsError(f"Could not save the {label} ID for {key}.")


def record_publication(journal, threads, day: str, post_id: str, status: str = "published") -> None:
    """Save a confirmed root before looking up optional publication metadata."""
    saved = _save_confirmed_id(journal, day, post_id, status)
    if status == "published" and saved.get("published_at"):
        return

    try:
        published_at = threads.publication_time(post_id)
        if published_at is None:
            return
        for _ in range(12):
            posts, revision = journal.read()
            saved = posts[day]
            if saved["status"] != status or saved.get("post_id") != post_id or saved.get("published_at"):
                return
            if _update_post(journal, posts, day, revision, published_at=published_at):
                return
    except (JournalError, ThreadsError):
        return


REPLY_SLOTS = {"paper", "weekly"}
REPLY_STATUSES = {"reply_pending", "reply_ready", "reply_publishing"}


def reply_text(key: str, post: dict) -> str:
    """The public source links for a post whose caption does not contain them."""

    slot = key.partition(":")[2]
    if slot == "paper":
        url = post.get("source_url")
        if not isinstance(url, str) or not url:
            raise ThreadsError(f"The afternoon paper post {key} has no source URL for its reply.")
        return url
    if slot != "weekly":
        raise ThreadsError(f"The post {key} has no source reply.")
    urls = post.get("source_urls") or ()
    lines = [url for url in urls if isinstance(url, str) and url]
    if not lines:
        raise ThreadsError(f"The weekly post {key} has no source URL for its reply.")
    text = "\n".join(lines)
    if thread_length(text) > MAX_POST_CHARS:
        raise ThreadsError(f"The weekly source links for {key} do not fit in a reply.")
    return text


def save_root_awaiting_reply(journal, threads, day: str, post_id: str) -> None:
    record_publication(journal, threads, day, post_id, "reply_pending")


def _publish_ready(journal, threads, posts: dict, key: str, revision: str, *, reply: bool = False) -> str | None:
    """Claim the ready container before sending. A concurrent write restarts the journal loop."""
    container = posts[key]["reply_container_id" if reply else "container_id"]
    status = wait_for_containers(threads, container)
    label = f"reply container for {key}" if reply else f"container for {key.partition(':')[0]}"
    if status in {"ERROR", "EXPIRED"}:
        if _update_post(journal, posts, key, revision, status="failed", reason=status):
            raise ThreadsError(f"Threads {label} ended in {status}.")
        return None
    if status != "FINISHED":
        if journal.read()[1] == revision:
            waiting = f"reply for {key}" if reply else label
            raise ThreadsError(f"Threads {waiting} is not ready to publish.")
        return None
    if _update_post(journal, posts, key, revision, status="reply_publishing" if reply else "publishing"):
        return threads.publish(container)
    return None


def save_reply(journal, day: str, reply_post_id: str) -> None:
    _save_confirmed_id(journal, day, reply_post_id, "published", reply=True)


def continue_reply(journal, threads, key: str) -> dict | None:
    """Send the source-link reply. These statuses do not block the morning story."""

    posts, revision = journal.read()
    post = posts[key]
    status = post["status"]
    text = reply_text(key, post)
    day = key.partition(":")[0]
    root_id = post.get("post_id")

    if status == "reply_pending":
        container_id = threads.create_reply(text, reply_to_id=root_id)
        _update_post(journal, posts, key, revision, status="reply_ready", reply_container_id=container_id)
        return None

    if status == "reply_ready":
        reply_id = _publish_ready(journal, threads, posts, key, revision, reply=True)
        if reply_id is None:
            return None
        outcome = "published"
    elif status == "reply_publishing":
        state = threads.status(post["reply_container_id"])
        if state in {"ERROR", "EXPIRED"}:
            if _update_post(journal, posts, key, revision, status="failed", reason=state):
                raise ThreadsError(f"Threads reply container for {key} ended in {state}.")
            return None
        if state != "PUBLISHED":
            raise ThreadsError(f"Publication reply for {key} is unresolved. The existing container must be checked before sending again.")
        reply_id = threads.find_reply(root_id, text)
        outcome = "reconciled"
    else:
        return None
    save_reply(journal, key, reply_id)
    return {"status": outcome, "day": day, "post_id": root_id, "collection_errors": []}


def draft_expired(key: str, status: str, day: str) -> bool:
    run_day, _, slot = key.partition(":")
    if status not in {"claimed", "ready"} or run_day >= day:
        return False
    # Other slots can run before a delayed weekly retry. Keep it resumable until the next Sunday.
    return slot != "weekly" or (date.fromisoformat(day) - date.fromisoformat(run_day)).days >= 7


def used_story_keys(posts: dict, day: str) -> set[str]:
    keys = set()
    for key, post in posts.items():
        # A failed reply still leaves the published root public, so its story stays seen.
        if (post["status"] == "failed" and not post.get("post_id")) or draft_expired(key, post["status"], day):
            continue
        related = post.get("related_ids") or ()
        keys.update(value for value in (post.get("candidate_id"), post.get("title_id"), *related)
                    if isinstance(value, str) and value)
        urls = post.get("source_urls") or ()
        for url in (post.get("source_url"), post.get("link_attachment"), *urls):
            if isinstance(url, str) and (paper_key := arxiv_story_key(url)):
                keys.add(paper_key)
    return keys


def _recover_root(
    journal, threads, posts: dict, revision: str | None, pending: str, post_key: str,
) -> dict | None:
    """Resolve an interrupted root without resending. None means reread the journal."""
    post = posts[pending]
    status = threads.status(post["container_id"])
    pending_day, _, pending_slot = pending.partition(":")
    requested_slot = post_key.partition(":")[2]
    if status in {"ERROR", "EXPIRED"}:
        saved = _update_post(journal, posts, pending, revision, status="failed", reason=status)
        if saved and pending_slot == requested_slot:
            raise ThreadsError(f"Threads container for {pending} ended in {status}.")
        return None
    if status != "PUBLISHED":
        raise ThreadsError(
            f"Publication for {pending} is unresolved. The existing container must be checked before sending again."
        )

    # Older containers used the lead source URL as their link attachment.
    attachment = post.get("link_attachment", post.get("source_url"))
    media_match = {}
    if cards := post.get("cards"):
        media_match["media_type"] = "IMAGE" if len(cards) == 1 else "CAROUSEL_ALBUM"
    post_id = threads.find_post(post["text"], post["prepared_at"], link_attachment=attachment, **media_match)
    if pending_slot in REPLY_SLOTS:
        save_root_awaiting_reply(journal, threads, pending, post_id)
        return None

    record_publication(journal, threads, pending, post_id)
    # A confirmed earlier daily can be cleared before preparing today's post.
    if pending == post_key or (not requested_slot and ":" not in pending and pending >= post_key):
        return {"status": "reconciled", "day": pending_day, "post_id": post_id}
    return None


def deliver(journal, threads, collect, now: datetime, *, write, media=None, slot: str = "daily",
            scheduled_day: date | None = None) -> dict:
    if slot not in {"daily", "paper", "weekly"}:
        raise ValueError(f"Unknown publishing slot: {slot}")
    run_day = now.astimezone(HKT).date()
    day = (scheduled_day or run_day).isoformat()
    # Bare dates are the original daily keys and remain resumable in place.
    post_key = day if slot == "daily" else f"{day}:{slot}"
    result = None
    draft = None
    written_for = None
    for _ in range(12):
        posts, revision = journal.read()
        ordered = sorted(posts)
        pending = next((key for key in ordered if posts[key]["status"] == "publishing"), None)
        if pending is not None:
            outcome = _recover_root(journal, threads, posts, revision, pending, post_key)
            if outcome is not None:
                return outcome
            continue

        if slot in REPLY_SLOTS:
            reply_key = next((key for key in ordered
                              if posts[key].get("status") in REPLY_STATUSES and key.endswith(f":{slot}")), None)
            if reply_key is not None:
                outcome = continue_reply(journal, threads, reply_key)
                if outcome is not None and reply_key == post_key:
                    if result is not None:
                        outcome["collection_errors"] = result["collection_errors"]
                    return outcome
                continue

        abandoned = {key: {**post, "status": "failed", "reason": "run_day_ended"}
                     for key, post in posts.items()
                     if key != post_key and draft_expired(key, post["status"], run_day.isoformat())}
        if abandoned:
            journal.write({**posts, **abandoned}, revision)
            continue

        post = posts.get(post_key)
        if post and post["status"] in {"claimed", "ready"}:
            if post.get("cards") and media is None:
                command = "weekly-publish" if slot == "weekly" else "publish --with-cards"
                raise ThreadsError(f"Resume the card draft for {day} with {command}.")
            if not post.get("cards") and media is not None:
                raise ThreadsError(f"A text draft already exists for {day}. Resolve it before publishing cards.")
        if post is None:
            used = used_story_keys(posts, run_day.isoformat())
            # Weekly coverage can change when a daily record gains a confirmed publication time.
            inputs = (used, revision) if slot == "weekly" else used
            if inputs != written_for:
                result = collect(used)
                draft = write(result, used, day=day)
                written_for = inputs
            if draft is None:
                status = "collection_incomplete" if result["collection_errors"] else "no_story"
                return {"status": status, "day": day, "collection_errors": result["collection_errors"]}
            post = {**asdict(draft), "status": "claimed", "prepared_at": str(int(now.timestamp()))}
            journal.write({**posts, post_key: post}, revision)
        elif post["status"] == "claimed":
            # Concurrent starts can create extra containers. Only the saved one can be published.
            if post.get("cards"):
                prepare_card_post(journal, threads, media, post_key, posts, revision)
                continue
            container_id = threads.create(post["text"], topic_tag="AI Threads")
            _update_post(journal, posts, post_key, revision,
                         status="ready", container_id=container_id, link_attachment=None)
        elif post["status"] == "ready":
            post_id = _publish_ready(journal, threads, posts, post_key, revision)
            if post_id is None:
                continue
            if slot in REPLY_SLOTS:
                reply_text(post_key, post)
                save_root_awaiting_reply(journal, threads, post_key, post_id)
                continue
            record_publication(journal, threads, post_key, post_id)
            return {"status": "published", "day": day, "post_id": post_id,
                    "collection_errors": result["collection_errors"] if result else []}
        elif post["status"] == "published":
            return {"status": "already_published", "day": day, "post_id": post["post_id"]}
        elif post["status"] == "failed":
            raise ThreadsError(f"Publication for {day} was marked failed in the journal.")
        else:
            raise ThreadsError(f"Unknown publishing state for {day}.")
    raise ThreadsError(f"Could not update the publishing journal for {day}.")
