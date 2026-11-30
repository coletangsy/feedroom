"""Send two-step publications to the configured Threads account."""

from datetime import datetime
from http.client import HTTPException
import json
import re
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .http import NoRedirect


class ThreadsError(RuntimeError):
    pass


class _ThreadsTransportError(ThreadsError):
    pass


MAX_POST_LOOKUP_PAGES = 20


def threads_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,40}", value):
        raise ThreadsError("Expected a numeric Threads ID.")
    return value


def parse_publication_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is not None else None


class Threads:
    def __init__(self, token: str, account_id: str):
        self.token = token
        self.account_id = threads_id(account_id)
        self.opener = build_opener(NoRedirect())

    def request(self, path: str, fields: dict[str, str], *, method: str = "GET") -> dict:
        url = f"https://graph.threads.com/v1.0/{path}"
        encoded = urlencode(fields)
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        data = None
        if method == "GET":
            url += f"?{encoded}"
        else:
            data = encoded.encode("utf-8")
        try:
            with self.opener.open(Request(url, data, headers, method=method), timeout=20) as response:
                payload = json.load(response)
        except HTTPError as error:
            raise ThreadsError(f"Threads API returned HTTP {error.code}.") from None
        except (OSError, HTTPException):
            raise _ThreadsTransportError("Threads API response was unavailable due to a network error.") from None
        except ValueError:
            raise ThreadsError("Threads API returned an invalid response.") from None
        if not isinstance(payload, dict) or "error" in payload:
            raise ThreadsError("Threads API returned an invalid response.")
        return payload

    def verify_account(self) -> None:
        for retry_delay in (2, 5, None):
            try:
                account = self.request("me", {"fields": "id"})
                break
            except _ThreadsTransportError:
                if retry_delay is None:
                    raise
                sleep(retry_delay)
        actual_id = threads_id(account.get("id"))
        if actual_id != self.account_id:
            raise ThreadsError("Threads access token does not belong to the configured account.")

    def create(self, text: str, *, topic_tag: str) -> str:
        return self.create_container({"media_type": "TEXT", "text": text, "topic_tag": topic_tag})

    def create_reply(self, text: str, *, reply_to_id: str) -> str:
        return self.create_container({
            "media_type": "TEXT", "text": text, "reply_to_id": threads_id(reply_to_id),
        })

    def create_image(
        self, image_url: str, *, alt_text: str, carousel_item: bool = False, text: str = "", topic_tag: str = "",
    ) -> str:
        fields = {"media_type": "IMAGE", "image_url": image_url, "alt_text": alt_text}
        if carousel_item:
            fields["is_carousel_item"] = "true"
        else:
            fields.update(text=text, topic_tag=topic_tag)
        return self.create_container(fields)

    def create_carousel(self, text: str, children: tuple[str, ...], *, topic_tag: str) -> str:
        return self.create_container({
            "media_type": "CAROUSEL", "text": text, "topic_tag": topic_tag,
            "children": ",".join(threads_id(child) for child in children),
        })

    def create_container(self, fields: dict[str, str]) -> str:
        result = self.request(f"{self.account_id}/threads", fields, method="POST")
        return threads_id(result.get("id"))

    def publish(self, container_id: str) -> str:
        result = self.request(f"{self.account_id}/threads_publish", {"creation_id": threads_id(container_id)}, method="POST")
        return threads_id(result.get("id"))

    def publication_time(self, post_id: str) -> str | None:
        timestamp = parse_publication_time(self.request(threads_id(post_id), {"fields": "timestamp"}).get("timestamp"))
        return timestamp.isoformat() if timestamp is not None else None

    def status(self, container_id: str) -> str:
        return self.request(threads_id(container_id), {"fields": "status"}).get("status", "")

    def find_post(
        self, text: str, since: str, *, link_attachment: str | None = None, media_type: str | None = None,
    ) -> str:
        path = f"{self.account_id}/threads"
        fields = {"fields": "id,text", "since": since, "limit": "25"}
        if link_attachment:
            fields["fields"] += ",link_attachment_url"
        if media_type:
            fields["fields"] += ",media_type"
        return self._unique_match(path, fields, lambda post: post.get("text") == text
                                  and (not link_attachment or post.get("link_attachment_url") == link_attachment)
                                  and (not media_type or post.get("media_type") == media_type))

    def find_reply(self, post_id: str, text: str) -> str:
        return self._unique_match(
            f"{threads_id(post_id)}/replies", {"fields": "id,text", "limit": "25"},
            lambda post: post.get("text") == text,
        )

    def _unique_match(self, path: str, fields: dict[str, str], predicate) -> str:
        seen_cursors = set()
        matches = set()
        for _ in range(MAX_POST_LOOKUP_PAGES):
            result = self.request(path, fields)
            data = result.get("data")
            if not isinstance(data, list) or any(not isinstance(post, dict) for post in data):
                raise ThreadsError("Threads API returned an invalid post list.")
            matches.update(threads_id(post.get("id")) for post in data if predicate(post))

            paging = result.get("paging")
            if paging is None:
                break
            if not isinstance(paging, dict):
                raise ThreadsError("Threads API returned an invalid pagination response.")
            cursors = paging.get("cursors", {})
            if not isinstance(cursors, dict):
                raise ThreadsError("Threads API returned an invalid pagination response.")
            after = cursors.get("after")
            if after in (None, ""):
                if paging.get("next"):
                    raise ThreadsError("Threads API returned an invalid pagination response.")
                break
            if not isinstance(after, str):
                raise ThreadsError("Threads API returned an invalid pagination cursor.")
            if after in seen_cursors:
                raise ThreadsError("Threads API returned a repeated pagination cursor.")
            seen_cursors.add(after)
            fields = {**fields, "after": after}
        else:
            raise ThreadsError("Threads post lookup exceeded the pagination limit.")

        if len(matches) != 1:
            raise ThreadsError("Container is published, but the original post could not be identified uniquely.")
        return matches.pop()
