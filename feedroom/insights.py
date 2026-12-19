"""Capture a private, read-only 30-day Threads review."""

import csv
from datetime import UTC, datetime, timedelta, timezone
import os
from pathlib import Path
import re
from statistics import mean, median
import tempfile

from .threads import MAX_POST_LOOKUP_PAGES, Threads, ThreadsError, threads_id

HKT = timezone(timedelta(hours=8), "HKT")
METRICS = ("views", "likes", "replies", "reposts", "quotes")
COLUMNS = ("published_hkt", "captured_hkt", "type", "first_line", "lead",
           *METRICS, "self_replies", "reader_replies")


def client():
    keys = ("THREADS_ACCESS_TOKEN", "THREADS_ACCOUNT_ID")
    values = {}
    if Path(".env").is_file():
        for line in Path(".env").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key in keys:
                values[key] = value.strip().strip("\"'")
    token, account = (os.environ.get(key, values.get(key)) for key in keys)
    if not token or not account:
        raise ThreadsError("Set THREADS_ACCESS_TOKEN and THREADS_ACCOUNT_ID.")
    return Threads(token, account)


def pages(api, path, fields, **filters):
    params = dict(fields=fields, limit="100", **filters)
    cursors = set()
    for _ in range(MAX_POST_LOOKUP_PAGES):
        page = api.request(path, params)
        yield from page["data"]
        paging = page.get("paging", {})
        if not paging.get("next"):
            return
        cursor = paging["cursors"]["after"]
        if not cursor or cursor in cursors:
            break
        cursors.add(cursor)
        params = dict(params, after=cursor)
    raise ThreadsError("Incomplete Threads pagination.")


def count(value):
    if type(value) is not int or value < 0:
        raise ThreadsError("Invalid Threads metric.")
    return value


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ThreadsError("Missing Threads timezone.")
    return stamp


def post_row(api, post, username, now):
    post_id = threads_id(post["id"])
    data = api.request(f"{post_id}/insights", {"metric": ",".join(METRICS)})["data"]
    metrics = {item["name"]: count(item["values"][0]["value"]) for item in data}
    lines = [s.strip() for s in (post.get("text") or "").splitlines() if s.strip()]
    first, lead = (lines + ["", ""])[:2]
    own = readers = 0
    if metrics["replies"]:
        try:
            authors = [r.get("username") for r in pages(api, f"{post_id}/conversation", "username")]
        except ThreadsError:
            authors = []
        if len(authors) == metrics["replies"] and all(authors):
            own = authors.count(username)
            readers = len(authors) - own
        else:
            own = readers = None
    return dict(published_hkt=timestamp(post["timestamp"]).astimezone(HKT).isoformat(),
                captured_hkt=now.isoformat(), type=post["media_type"], first_line=first,
                lead=lead, self_replies=own, reader_replies=readers,
                **{key: metrics[key] for key in METRICS})


def collect(api, now):
    api.verify_account()
    username = api.request("me", {"fields": "username"})["username"]
    if not username:
        raise ThreadsError("Cannot verify reply authors.")
    window = dict(since=str(int((now - timedelta(days=30)).timestamp())), until=str(int(now.timestamp())))
    endpoint = "me/threads_insights"
    followers_data = api.request(endpoint, {"metric": "followers_count"})["data"]
    followers = count({m["name"]: m for m in followers_data}["followers_count"]["total_value"]["value"])
    data = api.request(endpoint, dict(metric="views", **window))["data"]
    metrics = {item["name"]: item for item in data}
    periods = ((timestamp(i["end_time"]).astimezone(UTC), count(i["value"]))
               for i in metrics["views"]["values"])
    days = sorted((end, value) for end, value in periods if end <= now)[-30:]
    if len(days) != 30 or any(b[0] - a[0] != timedelta(days=1) for a, b in zip(days, days[1:])):
        raise ThreadsError("Expected 30 consecutive completed account periods.")
    if now - days[-1][0] >= timedelta(days=1):
        raise ThreadsError("The latest completed account period is missing.")
    # User posts and user replies have separate edges.
    posts = pages(api, "me/threads", "id,text,timestamp,media_type", **window)
    rows = [post_row(api, post, username, now) for post in posts
            if post["media_type"] != "REPOST_FACADE" and not post.get("is_reply")]
    return followers, days, rows


def cohort(row):
    first = row["first_line"]
    if re.fullmatch(r"\d{4}-\d\d-\d\d", first):
        return "Date only"
    for label in ("每日 AI 摘要", "今日讀一篇", "一週回看"):
        if first.endswith(" | " + label):
            return label
    return "Other / no header"


def report(now, followers, days, rows):
    views = [r["views"] for r in rows]
    likes, reposts, quotes = (sum(r[k] for r in rows) for k in ("likes", "reposts", "quotes"))
    unknown = sum(r["reader_replies"] is None for r in rows)
    replies = sum(r["reader_replies"] or 0 for r in rows)
    rate = "N/A" if unknown or not sum(views) else f"{(likes+reposts+quotes+replies)/sum(views):.2%}"
    previous, latest = (sum(v for _, v in group) for group in (days[-14:-7], days[-7:]))
    change = f"{latest/previous-1:+.1%}" if previous else "N/A"
    lines = [
        f"# Threads Insights · {now.isoformat()} HKT", "",
        "Metric | Value", "---|---:",
        f"Account views (30 periods) | {sum(v for _, v in days)}",
        f"Current followers | {followers}", f"Root posts (30 days) | {len(rows)}",
        f"Lifetime post views | {sum(views)}", f"Mean | {mean(views):.1f}" if views else "Mean | N/A",
        f"Median | {median(views)}" if views else "Median | N/A",
        f"Likes | {likes}", f"Verified reader replies | {replies}",
        f"Posts with unresolved replies | {unknown}", f"Reposts | {reposts}", f"Quotes | {quotes}",
        f"Reader interaction rate | {rate}", "",
        "Rate = (likes + verified reader replies + reposts + quotes) / lifetime post views. "
        "Shares are excluded for comparability with earlier reports.", "",
        "## Account views by period end (UTC)", "",
        f"Previous seven {previous} → latest seven {latest} ({change})", "", "```",
    ]
    peak = max(v for _, v in days) or 1
    for day, value in days:
        lines.append(f"{day.date()} {value:6} {'█' * round(24 * value / peak)}")
    lines.extend(["```", "", "## Lifetime totals for posts aged at least 24 hours", "",
                  "Header | Posts | Views | Mean | Median | Likes | Reposts | Peak", "---|---:|---:|---:|---:|---:|---:|---:"])
    groups = {}
    for row in rows:
        if now - timestamp(row["published_hkt"]) >= timedelta(days=1):
            groups.setdefault(cohort(row), []).append(row)
    for name, group in sorted(groups.items()):
        v = [r["views"] for r in group]
        lines.append(f"{name} | {len(v)} | {sum(v)} | {mean(v):.1f} | {median(v)} | "
                     f"{sum(r['likes'] for r in group)} | {sum(r['reposts'] for r in group)} | {max(v)}")
    lines.extend(["", "## Top five by lifetime views", "", "HKT date | Opening | Views | Likes", "---|---|---:|---:"])
    for row in sorted(rows, key=lambda r: -r["views"])[:5]:
        lead = row["first_line"] if cohort(row) == "Other / no header" else row["lead"]
        literal = "".join(f"&#{ord(c)};" if c in "&<>[]\\`*_|!" else c for c in lead)
        lines.append(f"{row['published_hkt'][:10]} | {literal} | {row['views']} | {row['likes']}")
    return "\n".join(lines) + "\n"


def export(now, followers, days, rows, *, root=Path("build/insights")):
    root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=now.strftime("%Y%m%d-%H%M%S-"), dir=root))
    with (folder / "posts.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        for row in rows:
            safe = row.copy()
            for key in ("first_line", "lead"):
                if safe[key].startswith(("=", "+", "-", "@")):
                    safe[key] = "'" + safe[key]
            writer.writerow(safe)
    with (folder / "account-views.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("period_end_utc", "views"))
        writer.writerows((day.isoformat(), v) for day, v in days)
    (folder / "report.md").write_text(report(now, followers, days, rows), encoding="utf-8")
    return folder.resolve()


if __name__ == "__main__":
    now = datetime.now(HKT).replace(microsecond=0)
    try:
        print(export(now, *collect(client(), now)))
    except (ThreadsError, OSError) as error:
        raise SystemExit(str(error)) from None
    except (KeyError, IndexError, ValueError, TypeError, AttributeError):
        raise SystemExit("Incomplete or invalid Threads Insights response.") from None
