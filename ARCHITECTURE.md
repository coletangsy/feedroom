# Feedroom Architecture

## Purpose and boundary

Feedroom is an installable Python package for a daily Hong Kong-dated AI and data-science digest, an afternoon paper summary, and a Sunday weekly digest on Threads. The daily digest aims for five or six one-line headline bullets, with six as the hard maximum. The workflow may produce fewer bullets, `no_story`, or `collection_incomplete` when distinct supported events, usable evidence, or the Threads length limit do not allow a complete draft. The collector and source helpers provide inputs. The CLI builds previews or runs an explicit publication. Mac LaunchAgents trigger the active Compose jobs.

![Feedroom architecture from local schedules and source evidence to the shared SQLite journal, R2 card media and Threads](docs/diagrams/feedroom-architecture.png)

[Open the scrollable architecture diagram](docs/diagrams/feedroom-architecture.html)

## Threads post formats

| Post | Reader-facing output | Example |
| --- | --- | --- |
| Daily AI digest | `YYYY-MM-DD \| 每日 AI 摘要`, up to six hyphen headlines, and one card per story | [Published daily digest](README.md#每日-ai-摘要) |
| Afternoon paper | Title and Cantonese summary in the post; the arXiv URL is a reply | [Paper preview](README.md#今日讀一篇) |
| 一週回看 | `YYYY-Www \| 一週回看`, up to three hyphen headlines, and one or two cards per story. Source URLs are a reply | [Weekly caption and card preview](README.md#一週回看) |

## Current deployment

As of v00003 (2026-11-29), the Mac uses Docker Desktop's `desktop-linux` context, the `feedroom` Compose project, and `feedroom-cards:v00003`. The `threads-state` volume is mounted at `/data`.

| Hong Kong time | Compose service and command | Mac LaunchAgent |
| --- | --- | --- |
| Daily 09:30 | `feedroom-cards publish --with-cards` | Loaded as `local.feedroom.publish` |
| Monday–Saturday 15:00 | `feedroom-cards paper-publish` | Loaded as `local.feedroom.paper` |
| Sunday 18:00 | `feedroom-cards weekly-publish` | Staged pending afternoon-paper acceptance |

The Mac keeps its publication journal in SQLite at `/data/threads.sqlite3` and uses Cloudflare R2 for private card media.

## Data flow

```text
RSS / lists / release feeds
                 ↓
feedroom collect + source helpers
                 ↓
candidate JSON (latest / reading + collection_errors)
                 ↓
event groups → source titles or bounded article evidence and OpenRouter headlines → validation
                 ↓
dated post: `YYYY-MM-DD \| 每日 AI 摘要` + up to six hyphen headlines + ordered source URLs and IDs
                 ├─ preview JSON and optional ordered PNG cards (no journal or Threads access)
                 └─ explicit Threads publish → account journal in SQLite
```

`feedroom/collector.py` owns the time windows, normalization, topic and depth signals, deduplication, and per-source errors. Source fetches stay on public HTTPS and the original host.

The `latest` lane uses a 36-hour window. The `reading` lane looks back 90 days for Hugging Face Daily Papers with at least 100 upvotes and for the most recent DAIR.AI Papers issue whose coverage ended before the reference date. DAIR.AI cards supply titles and curator snippets. The collector uses canonical arXiv URLs when the DAIR.AI paper slug contains an arXiv ID and the DAIR.AI paper page otherwise. For DAIR.AI, candidate `published_at` holds the issue coverage end date. Editorial evidence labels it `coverage_end_date` and cards omit the paper date. The shared shortlist has up to eight papers and makes room for the highest-ranked eligible DAIR.AI item after the highest-ranked Hugging Face item. Shortlist extraction honors the configured source hosts, robots rules, per-host pacing, and a two-MB page cap. It keeps usable snippets when full text is unavailable. Collection logs TLDR issue, Hugging Face paper-week, and DAIR.AI source failures.

The writer loads `feedroom/prompts/threads.v1.md` from the installed package and receives up to twelve event groups with bounded source excerpts and ephemeral IDs. It returns up to six event IDs with one Hong Kong Cantonese headline each. The prompt asks for one concrete fact that retains its scope and attribution when read on its own. Each headline is limited to 40 characters. The validator checks each headline against its own event, rejects duplicate selections, rejects unsupported figures or unsafe formatting, and enforces the Threads length limit for the whole post. The writer stops on the first valid draft and allows up to two revisions with validation feedback. Non-editorial previews select source titles directly and apply the same grouping, deduplication, and the total post length limit. Previews use the collection date, while publishing uses the run date. The post text starts with `YYYY-MM-DD | 每日 AI 摘要`, then a blank line and hyphen headlines. The draft keeps the selected source URLs in headline order, the lead candidate and title IDs, and the related candidate and title IDs used for cross-day deduplication.

## Card previews

`preview --cards-dir` derives one card per selected item from the same ordered selection that formats the dated title list. In editorial mode, the writer requests one or two short Cantonese sentences for each selected event, grounded in its primary source, and allows a null summary when evidence is too thin. It validates the summary format and figures against that source. Once the selection passes validation, any remaining calls in the three-call budget revise only cards with a null summary or unsupported figures. Each revision uses the fixed headline and its primary source. Completed summaries stay in place. The journal records the final outcome in `cards[].summary_omission_reason` when a summary is omitted. Possible values are `model_returned_null`, `unsupported_figures`, `invalid_summary`, `invalid_repair_response`, or `repair_unavailable`. Earlier journal entries can omit the field. Source-only previews take up to two complete sentences from the selected source snippet. Newsletter edition and aggregator dates are omitted when the linked article's publication date is unknown.

The preview JSON includes the source name, supported date and original URL for each card. The selected D template renders local PNGs through the optional Playwright dependency. The `cards` Docker target installs Chromium and CJK fonts for previews and `publish --with-cards`. The Mac uses this target for its scheduled Compose jobs. Its [image refresh procedure](README.md#本機-docker-映像政策) builds from the published `vXXXXX` Git tag, verifies the image's OCI version and revision before setting `FEEDROOM_CARDS_IMAGE` to that version, and removes the superseded scheduler image after verifying Compose startup with the shared state volume.

Card publishing uses a private R2 bucket with separate credentials for media. Each key includes the Hong Kong run date, headline position and SHA-256 content hash under `threads/YYYY-MM-DD/`. Meta fetches each PNG through a one-hour signed GET URL. Feedroom saves card content, acknowledged image child IDs and the chosen parent container in the shared publishing journal. Signed URLs are only used during media creation. For multiple cards, retries resume from the saved children, and the publisher waits for those images before creating the carousel parent. If a child creation response is lost, that unpublished child can expire without being attached to the carousel. Only an explicit card run can submit a prepared card post. The existing conditional journal writes guard single-post publication and recovery for both modes.

## Delivery boundary

- Source preview runs without credentials. Editorial previews require the OpenRouter key and model. Paper and weekly previews can read journal history without Threads credentials. Posting additionally requires the Threads credentials.
- `feedroom publish` verifies the Threads account and conditionally claims the Hong Kong run date. Account verification retries network failures twice, after delays of two and five seconds. The journal retains the lead candidate and title IDs, related IDs, and ordered source URLs for each selected digest, so later runs can exclude already-used stories. The publishing run uses those IDs to exclude published papers before keeping up to eight reading candidates.
- Text runs create a text container. Card runs create a single-image or carousel container. Each post uses `topic_tag=AI Threads` and omits the link attachment and AI self-disclosure field. The publisher saves the container ID in the journal and waits for the container to become ready. It records `publishing` with a conditional write before submitting the post. A later run checks the existing container and searches pages of account posts for a unique match. An unresolved result holds further publishing. Duplicate container creation under contention is safe because only the recorded container may be published.
- After a publish or recovery succeeds, the publisher saves the confirmed post ID and marks the record published. It then reads the Threads media `timestamp` and conditionally fills `published_at` for the same ID. If the metadata request fails, the timestamp stays unknown and the confirmed publication remains recorded.
- Local Docker Compose passes `.env` values to the container and keeps the SQLite journal at `/data/threads.sqlite3` in the named `threads-state` volume. Preview commands keep output local. Scheduled and manually invoked publish commands verify the account and use conditional journal writes before sending a post.
- Recovery matches the exact post text and also checks the attachment URL for older containers that recorded a lead `source_url` as their attachment. Existing entries can be reused as-is. A missing or ambiguous Threads response remains unresolved until a later run can identify the recorded container and unique post.

## Afternoon paper

When `publish` collects the daily digest, it atomically replaces an account-specific `reading-<account>.json` alongside the SQLite journal on the Compose volume. The snapshot contains the ordered `reading` shortlist and any paper-source collection errors. The afternoon job accepts the snapshot for the same Hong Kong date if its collection time is at or before the run. Missing, unreadable or exhausted snapshots fall back to the same paper ranking and shortlist with only the Hugging Face and DAIR.AI discovery sources enabled. Journal IDs are checked at selection time because the morning digest can publish a paper after the snapshot is saved.

The paper selector checks arXiv abstracts in shortlist order. A fresh collection can retry an abstract that was unavailable when checking the morning snapshot. The writer receives the title and bounded original abstract, validates a one- or two-sentence Cantonese summary and checks that the Hong Kong date, section label, title and summary fit within 500 characters. The arXiv URL is not part of that text. If both drafting attempts fail validation, selection continues with the next paper. `paper-preview` and `paper-publish` share this selection, which skips papers without an arXiv link and produces no post when no draft qualifies. `paper-publish` verifies the account and shares the daily publisher's conditional claims and recovery. After the root post is published, the journal records `reply_pending` and the root post ID. The publisher then sends one text reply that contains only the arXiv URL, stores `reply_post_id`, and marks the record published. `reply_pending`, `reply_ready`, and `reply_publishing` are not the shared `publishing` status, so an unfinished reply does not block the morning digest. The next `paper-publish` finishes that reply before sending the current afternoon post, and does not publish the root again. A reply container that ends in `ERROR` or `EXPIRED` marks the paper record failed and does not publish the root again. The failed record keeps its root post ID, so later digest and paper selection still treat that paper as seen. Sending the reply requires `threads_manage_replies`.

Bare date keys retain their daily meaning in SQLite. Non-daily posts use `<HK date>:<slot>`, with `paper` for the afternoon post and `weekly` for the Sunday digest. Paper preview opens the configured account journal read-only and shares the publisher's exclusion rules. On a first run it treats a missing journal or a SQLite database without a journals table as empty history. The account journal supplies paper deduplication across slots. Existing arXiv links with version suffixes use the same identity as the unversioned paper. An unresolved container blocks further sends for the account. The current slot can proceed once another slot's container is confirmed published or terminally failed and the journal has been updated. The Mac schedules `paper-publish` at 15:00 HKT Monday through Saturday. Its LaunchAgent checks the Hong Kong weekday before starting Compose so a missed run resumed on a Sunday exits before publishing.

## Weekly digest

`weekly-preview` computes the coverage window from Hong Kong Monday 00:00 through the provided cutoff. It reads the selected account's SQLite journal in read-only mode. Daily story IDs and URLs qualify when the confirmed Threads publication time falls within the window, including stories whose original article predates the week. Records with an unknown publication time cannot establish daily coverage. Live collection matches journal keys against publisher feeds, releases, and Hugging Face paper listings. When a journal link is missing from the live listings or the replayed candidates, the selector can recover the daily story from the original page on a configured publisher host. This fallback requires article text and leaves the original publication date unknown. Supplemental sources must have an original publication date within the window. This filter applies before ranking and capping papers. Live and replayed date-only records use the Hong Kong calendar, while timestamps must meet the precise cutoff. Hacker News submissions and TLDR or DAIR.AI issue dates cannot establish original publication.

The preview groups related reports and sends up to twelve events to the packaged `prompts/weekly.v1.md` writer. The supplement shortlist gives different publishers priority before considering more stories from the same publisher. The eight-article read budget prioritizes supplemental primary sources, then daily primary sources, then fallbacks for stories without usable evidence. The reader keeps up to 5,000 characters per excerpt. If a configured publisher redirects the canonical URL to the same article with a trailing slash, the reader checks robots rules for the new URL before requesting it.

The validator allows up to three stories, with at most one supplement. The writer receives evidence only from the primary source linked on the cards. The validator checks generated numbers against that source's title, snippet and excerpt. Publication metadata is used for the coverage window. The caption is the cutoff's ISO week, `YYYY-Www | 一週回看`, a blank line, and hyphen headlines. It does not repeat source URLs, and the card image does not render them. After the root post is published, the journal records `reply_pending` and the publisher sends one text reply with the source URLs, one per line, in story order. That reply uses the same `reply_pending`, `reply_ready`, and `reply_publishing` states as the afternoon paper, so an unfinished weekly reply does not block the morning digest. The next `weekly-publish` finishes that reply before sending the current weekly post, and does not publish the root again. A reply container that ends in `ERROR` or `EXPIRED` marks the weekly record failed while keeping the published root in the seen set. The writer receives the remaining caption budget. The validator keeps the highest-ranked stories whose headlines fit the caption and whose source URLs fit the reply, both within 500 characters. Card pairs share one headline size and layout and can fit their body text individually. The weekly card label is 「一週回看」.

`weekly-publish` uses the same selection, writer and card layout. It verifies the Threads account and uses the shared publishing journal and R2 media upload. The staged Sunday schedule and the default cutoff both use 18:00 HKT. A retry with `--as-of` uses the original Sunday cutoff for selection and the `<Sunday>:weekly` journal key. The record separately keeps the actual preparation time for Threads recovery. An unsent weekly draft can survive the next day's daily run and remain resumable until the next scheduled Sunday.
