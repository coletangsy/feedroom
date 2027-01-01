# Feedroom Architecture

## Purpose and boundary

Feedroom publishes one daily AI or data science story, an afternoon paper summary and a Sunday weekly digest on Threads. The morning run skips when no supported event qualifies. Mac LaunchAgents trigger the active Compose jobs.

![Feedroom architecture from local schedules and source evidence to the shared SQLite journal, R2 card media and Threads](docs/diagrams/feedroom-architecture.png)

[Open the scrollable v00004 architecture diagram](docs/diagrams/feedroom-architecture.html). The README lists the [current host schedule](README.md#主機排程與發佈紀錄).

## Threads post formats

| Post | Reader-facing output | Example |
| --- | --- | --- |
| Daily story | One opening, a blank line and practical context, with one card in card mode | [Example](README.md#daily-story) |
| Afternoon paper | Title and Cantonese summary in the post; the arXiv URL is a reply | [Paper preview](README.md#今日讀一篇) |
| 一週回看 | `YYYY-Www \| 一週回看`, up to three hyphen headlines, and one or two cards per story. Source URLs are a reply | [Weekly caption and card preview](README.md#一週回看) |

## On-demand Insights

`python3 -m feedroom.insights` verifies the configured account and uses GET requests only. It reads the last 30 completed daily account view periods, the current follower count and lifetime metrics for root posts published in the rolling 30-day window. The two view totals cover different populations and time boundaries. This local review runs independently of publication, scheduling and the journal.

The reader interaction rate divides likes, verified external replies, reposts and quotes by lifetime root post views. Shares stay outside the historical formula. The report reads nested replies through the conversation endpoint and requests the follower total separately without date filters. A mismatch between visible reply authors and reported replies leaves attribution blank and the rate unavailable. Missing metrics, incomplete account periods or a latest period at least 24 hours old stop the report.

## Current deployment

The Mac uses Docker Desktop's `desktop-linux` context, the `feedroom` Compose project, and a versioned `feedroom-cards` image. The `threads-state` volume is mounted at `/data` and holds the SQLite publication journal and the paper shortlist. Cloudflare R2 holds private card media. [Host schedule and state maintenance](README.md#主機排程與發佈紀錄)

## Data flow

```text
RSS / lists / release feeds
                 ↓
feedroom collect + source helpers
                 ↓
candidate JSON (latest / reading + collection_errors)
                 ↓
event groups → one source title or bounded article evidence and an OpenRouter draft → validation
                 ↓
one story → caption, primary source URL and evidence group IDs
                 ├─ preview JSON and an optional PNG card (no journal or Threads access)
                 └─ explicit Threads publish → account journal in SQLite
```

`feedroom/collector.py` owns the time windows, normalization, topic and depth signals, deduplication, and per-source errors. Source fetches stay on public HTTPS and the original host. Hugging Face Daily Papers has no ISO week 53, so the collector requests those papers from the next year's first week. When `FEEDROOM_FAKE_IP_DNS=1`, a resolver that returns only `198.18.0.0/15` addresses is treated as fake-IP DNS: the host is looked up through Cloudflare DNS-over-HTTPS, and the real addresses must still be public.

The `latest` lane uses a 36-hour window. Official feeds now include Claude, Cursor, Qwen, Mistral, Ollama and NVIDIA Developer alongside the existing lab, research and news sources. AWS Machine Learning Blog and the vLLM, Transformers and OpenAI Python GitHub release feeds use a lower weight so routine cloud posts and point releases rank behind major AI news. The `reading` lane looks back 90 days for Hugging Face Daily Papers with at least 100 upvotes and for the most recent DAIR.AI Papers issue whose coverage ended before the reference date. DAIR.AI cards supply titles and curator snippets. The collector uses canonical arXiv URLs when the DAIR.AI paper slug contains an arXiv ID and the DAIR.AI paper page otherwise. For DAIR.AI, candidate `published_at` holds the issue coverage end date. Editorial evidence labels it `coverage_end_date` and cards omit the paper date. The shared shortlist has up to eight papers and makes room for the highest-ranked eligible DAIR.AI item after the highest-ranked Hugging Face item. Daily candidate ordering keeps those papers available for the Thursday snapshot, but the daily twelve-item shortlist includes at most three reading papers. Weekly collection still alternates news with the reading shortlist. Shortlist extraction honors the configured source hosts, robots rules, per-host pacing, and a two-MB page cap. It keeps usable snippets when full text is unavailable. Collection logs TLDR issue, Hugging Face paper-week, and DAIR.AI source failures.

The writer loads `feedroom/prompts/threads.v1.md` and receives up to twelve event groups with bounded excerpts, of which at most three may be reading papers. It selects at most one event ID, writes a Hong Kong Cantonese opening of up to 40 characters and adds one to four sentences of practical context. A relevant question is optional. The prompt prefers recognizable AI brands and builder topics with a concrete number, benchmark or practical angle, and it deprioritizes dry enterprise cloud configuration and minor SDK point releases unless they introduce a major capability. The prompt requires supported figures, attribution and qualifiers. Validation checks the ID, caption format and weighted 500-character limit. The writer can retry with feedback within three calls. An empty selection or invalid final story skips publication.

Source previews select the first eligible original title within the same post limit. Both modes exclude used groups and retain only the selected source URL and its group identifiers. The Hong Kong date remains the daily journal key. Recovery preserves the original edition label for interrupted daily roundups identified by their dated caption or multiple cards.

## Card previews

`preview --cards-dir` derives one card for the selected story. In editorial mode, the writer requests one or two short Cantonese sentences grounded in the primary source. A null summary is valid. A supplied summary with invalid formatting triggers a whole-draft retry, and on the last attempt the writer drops that story. After a valid daily draft, the writer can use any remaining calls to fill null summaries. Each revision uses the fixed headline and its primary source, and the journal records the omission reason when a summary is still absent. Source-only previews take up to two complete sentences from the selected source snippet. Newsletter edition and aggregator dates are omitted when the linked article's publication date is unknown.

For new daily editorial cards, the writer supplies `card_title` and `card_focus` separately from the caption. A single newline joins them in `Card.headline` for rendering, alt text and journal recovery. The renderer measures both lines at the same size and reduces that size until both fit without wrapping. It places the source and optional date below a divider. Single-line saved drafts, source previews, legacy roundups and weekly cards keep their existing layouts.

The preview JSON includes the source name, supported date and original URL for each card. Pango lays out the text with Noto Sans CJK HK and fallback fonts, and Pillow composes the 1080 × 1350 PNG. Cards keep the brand logo and omit the untitledagent name. Paired weekly cards use a common headline size. The Alpine `cards` Docker target ships the renderer and fonts for previews and publication. The Mac uses this target for its scheduled Compose jobs. Its [image refresh procedure](README.md#本機-docker-映像政策) builds from the published `vXXXXX` Git tag, verifies the image's OCI version and revision before setting `FEEDROOM_CARDS_IMAGE` to that version, and removes the superseded scheduler image after verifying Compose startup with the shared state volume.

Card publishing uses a private R2 bucket with separate credentials for media. Each key includes the Hong Kong run date, headline position and SHA-256 content hash under `threads/YYYY-MM-DD/`. Meta fetches each PNG through a one-hour signed GET URL. Feedroom saves card content, acknowledged image child IDs and the chosen parent container in the shared publishing journal. Signed URLs are only used during media creation. For multiple cards, retries resume from the saved children, and the publisher waits for those images before creating the carousel parent. If a child creation response is lost, that unpublished child can expire without being attached to the carousel. Only an explicit card run can submit a prepared card post. The existing conditional journal writes guard single-post publication and recovery for both modes.

When fitting a single-line daily or weekly card, the renderer changes one font size per pass. It keeps up to three text layers for that layout so unchanged text does not require another Pango process. The two-line daily title and summary have separate fitting rules.

## Delivery boundary

- Source preview runs without credentials. Editorial previews require the OpenRouter key and model. Paper and weekly previews can read journal history without Threads credentials. Posting additionally requires the Threads credentials.
- `feedroom publish` verifies the Threads account and conditionally claims the Hong Kong run date. Account verification retries network failures twice, after delays of two and five seconds. The journal retains the lead candidate and title IDs, related IDs, and ordered source URLs for each selected story, so later runs can exclude already-used stories. The publishing run uses those IDs to exclude published papers before keeping up to eight reading candidates.
- Text runs create a text container. Card runs create a single-image or carousel container. Each post uses `topic_tag=AI Threads` and omits the link attachment and AI self-disclosure field. The publisher saves the container ID in the journal and waits for the container to become ready. It records `publishing` with a conditional write before submitting the post. A later run checks the existing container and searches pages of account posts for a unique match. An unresolved result holds further publishing. Duplicate container creation under contention is safe because only the recorded container may be published.
- After a publish or recovery succeeds, the publisher saves the confirmed post ID and marks the record published. It then reads the Threads media `timestamp` and conditionally fills `published_at` for the same ID. If the metadata request fails, the timestamp stays unknown and the confirmed publication remains recorded.
- Local Docker Compose passes `.env` values to the container and keeps the SQLite journal at `/data/threads.sqlite3` in the named `threads-state` volume. Preview commands keep output local. Scheduled and manually invoked publish commands verify the account and use conditional journal writes before sending a post.
- Recovery matches the exact post text and also checks the attachment URL for older containers that recorded a lead `source_url` as their attachment. A missing or ambiguous Threads response remains unresolved until a later run can identify the recorded container and unique post. Once a daily invocation confirms an older daily post, it continues with the current Hong Kong date in the same run.

## Afternoon paper

When `publish` collects the daily story, it atomically replaces an account-specific `reading-<account>.json` alongside the SQLite journal on the Compose volume. The snapshot contains the ordered `reading` shortlist and any paper-source collection errors. The afternoon job accepts the snapshot for the same Hong Kong date if its collection time is at or before the run. Missing, unreadable or exhausted snapshots fall back to the same paper ranking and shortlist with only the Hugging Face and DAIR.AI discovery sources enabled. Journal IDs are checked at selection time because the morning digest can publish a paper after the snapshot is saved.

The paper selector checks arXiv abstracts in shortlist order. A fresh collection can retry an abstract that was unavailable when checking the morning snapshot. The writer receives the title and bounded original abstract, validates a one- or two-sentence Cantonese summary and checks that the Hong Kong date, section label, title and summary fit within 500 characters. The arXiv URL is not part of that text. If both drafting attempts fail validation, selection continues with the next paper. `paper-preview` and `paper-publish` share this selection, which skips papers without an arXiv link and produces no post when no draft qualifies. `paper-publish` verifies the account and shares the daily publisher's conditional claims and recovery. After the root post is published, the journal records `reply_pending` and the root post ID. The publisher then sends one text reply that contains only the arXiv URL, stores `reply_post_id`, and marks the record published. `reply_pending`, `reply_ready`, and `reply_publishing` are not the shared `publishing` status, so an unfinished reply does not block the morning digest. The next `paper-publish` finishes that reply before sending the current afternoon post, and does not publish the root again. A reply container that ends in `ERROR` or `EXPIRED` marks the paper record failed and does not publish the root again. The failed record keeps its root post ID, so later digest and paper selection still treat that paper as seen. Sending the reply requires `threads_manage_replies`.

Bare date keys retain their daily meaning in SQLite. Non-daily posts use `<HK date>:<slot>`, with `paper` for the afternoon post and `weekly` for the Sunday digest. Paper preview opens the configured account journal read-only and shares the publisher's exclusion rules. On a first run it treats a missing journal or a SQLite database without a journals table as empty history. Daily selection, paper selection and weekly coverage share the arXiv identity of a paper, including versioned URLs. Posts and replies use the selected source URLs. An unresolved container blocks further sends for the account. The current slot can proceed once another slot's container is confirmed published or terminally failed and the journal has been updated.

The Mac schedules `paper-publish` every Thursday at 15:00 HKT. The LaunchAgent checks the Hong Kong weekday and skips a missed run if macOS resumes it on another day.

## Weekly digest

`weekly-preview` computes the coverage window from Hong Kong Monday 00:00 through the provided cutoff. It reads the selected account's SQLite journal in read-only mode. Daily story IDs and URLs qualify when the confirmed Threads publication time falls within the window, including stories whose original article predates the week. Records with an unknown publication time cannot establish daily coverage. Live collection matches journal keys against publisher feeds, releases, and Hugging Face paper listings. When a journal link is missing from the live listings or the replayed candidates, the selector can recover the daily story from the original page on a configured publisher host. This fallback requires article text and leaves the original publication date unknown. Supplemental sources must have an original publication date within the window. This filter applies before ranking and capping papers. Live and replayed date-only records use the Hong Kong calendar, while timestamps must meet the precise cutoff. Hacker News submissions and TLDR or DAIR.AI issue dates cannot establish original publication.

The preview groups related reports and sends up to twelve events to the packaged `prompts/weekly.v1.md` writer. The supplement shortlist gives different publishers priority before considering more stories from the same publisher. The eight-article read budget prioritizes supplemental primary sources, then daily primary sources, then fallbacks for stories without usable evidence. The reader keeps up to 5,000 characters per excerpt. If a configured publisher redirects the canonical URL to the same article with a trailing slash, the reader checks robots rules for the new URL before requesting it.

The validator allows up to three stories, with at most one supplement. The writer receives evidence only from the primary source linked on the cards. Publication metadata is used for the coverage window. The writer may generate two whole drafts. On the last attempt it keeps the valid stories that fit the caption and the source-link reply, each within 500 characters. The second card is optional. If the writer supplies invalid detail, validation drops the whole story on that last attempt. Card pairs share one headline size and layout and can fit their body text individually.

The caption is the cutoff's ISO week, `YYYY-Www | 一週回看`, a blank line, and hyphen headlines. After the root post is published, the journal records `reply_pending` and the publisher sends one text reply with the source URLs, one per line, in story order. That reply uses the same states as the afternoon paper, so an unfinished weekly reply leaves the morning digest free to run. The next `weekly-publish` can finish that reply without reposting the root. An `ERROR` or `EXPIRED` reply marks the weekly record failed while keeping the published root in the seen set.

`weekly-publish` uses the same selection, writer and card layout. It verifies the Threads account and uses the shared publishing journal and R2 media upload. The Sunday schedule and the default cutoff both use 18:00 HKT. A retry with `--as-of` uses the original Sunday cutoff for selection and the `<Sunday>:weekly` journal key. The record separately keeps the actual preparation time for Threads recovery. At the start of the next Hong Kong Sunday, the first run (including an explicit retry) marks any remaining claimed or ready draft from the previous week as failed with reason `run_day_ended`. The actual run date determines expiry. Root reconciliation and pending replies can still finish.
