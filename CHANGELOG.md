# Changelog

## [Unreleased]

### Changed

- Prefer recognizable AI brands and builder topics in daily collection and selection. Add verified Claude, Cursor, Qwen, Mistral, Ollama and NVIDIA Developer feeds, and lower the weight of the AWS Machine Learning Blog and routine GitHub point-release feeds.
- Keep academic papers to at most three slots in the daily twelve-item shortlist, while retaining the eight-paper reading list used by Thursday `paper-publish`.
- Remove the untitledagent name from the top left of daily, weekly and saved roundup cards. Keep the brand logo, drop the empty name pill and accent mark, and left-align remaining header labels.
- Drop the unused weekly caption `start` argument. Insights keeps its own Hong Kong timezone so the report can still run on the standard library.

### Fixed

- Request Hugging Face Daily Papers for ISO week 53 from the next year's first week. Hugging Face has no week 53 and otherwise returns HTTP 400.
- Add opt-in `FEEDROOM_FAKE_IP_DNS=1` so a transparent DNS resolver that returns `198.18.0.0/15` addresses can still be checked against public A and AAAA records. Compose forwards the variable into both services. Default source fetches stay unchanged.

## [v00010] - 2026-12-26

### Fixed

- Expire unsent weekly drafts on the next Hong Kong Sunday even when `weekly-publish --as-of` runs before the daily job.

### Changed

- Separated candidate ranking from collection and isolated recovery of interrupted posts. Shared checks now cover editorial selection and journal confirmations.
- Added an opt-in check for remote task branches delivered through a merged release PR. Cleanup still defaults to a preview.
- Moved owner assignment and merged remote branch cleanup from GitHub Actions to local commands.
- Reuse unchanged Pango text layers when fitting source previews, saved daily roundups and weekly cards. Preserve the existing PNG layout and paired headline sizes.

## [v00009] - 2026-12-19

### Added

- Add a read-only 30-day Threads Insights report, private CSV exports and a repository skill for recurring performance reviews.

### Changed

- Give daily editorial cards a two-line title with a terracotta highlight and a separate attribution footer. Preserve the caption and previously saved layouts.
- Replace the daily headline roundup with one evidence-backed story in conversational Hong Kong Cantonese. Open directly with the finding and add practical context. Keep one attributed card, weekly carousels and recovery for existing drafts.

## [v00008] - 2026-12-17

### Changed

- Added English contribution guidelines, issue and PR templates, and automatic owner assignment for new issues and same-repository PRs.
- Document the GitHub issue tracking and closure workflow.

## [v00007] - 2026-12-07

### Changed

- Run the scheduled Threads paper post every Thursday at 15:00 HKT. Skip catch-up runs resumed on any other day.
- Drop numeric-token validation for all three editions and keep source-backed figure requirements in the prompts. Daily and weekly digests can publish the valid stories from their final draft, even when only one qualifies.
- Test the scheduled `cards` Docker target in CI, including an offline fixture render. Align the host schedule, Threads reply permissions and SQLite maintenance documentation.
- Slim the scheduled `cards` image by rendering daily and weekly PNGs with Pango and Pillow on Alpine. Line wrapping and text spacing now follow Pango's layout.

### Fixed

- Continue the current daily digest after confirming an older daily post in the same run.
- Match versioned arXiv links to the same paper when building weekly coverage from daily posts.

## [v00006] - 2026-12-02

### Changed

- Ignore the local Archify workspace, generated pipeline report and its JSON receipts in Git.
- Daily headlines focus on a concrete fact and its scope. Cards trim repeated wording while preserving new details. Afternoon paper summaries identify who did what and give the conditions and comparator for reported results.
- Share candidate collection, editorial checks and confirmed Threads post recording across the existing digest workflows.
- Load the card template once per batch and package its 135 × 135 logo as a 4,992-byte WebP. The original artwork is in `v00005:feedroom/card_assets/untitledagent-ivory-1200.png`.

### Fixed

- Retry missing daily card summaries using each original headline and primary source within the three-call draft budget. Save the reason on any card that still has no summary.
- Open afternoon paper preview history read-only. A first preview can select a paper without creating the SQLite journal or its directory.

## [v00005] - 2026-11-30

### Changed

- Format the daily post as `YYYY-MM-DD | 每日 AI 摘要` with hyphen headlines, and the weekly post as `YYYY-Www | 一週回看`. The weekly card label is 「一週回看」.
- Publish the afternoon paper as a title line and a Cantonese summary line. The arXiv URL is a reply under that post.
- Reply to the weekly post with its source URLs, one per line. The caption and the card images do not carry those links.
- Keep a published paper or weekly root in the seen set when its source-link reply ends in `ERROR` or `EXPIRED`.

### Fixed

- Keep source fetches on public HTTPS and the original host. A redirect to another host, a private address, or a non-HTTPS URL is refused.
- Pin the checks workflow's Python setup action and the Python base image to immutable revisions.

### Removed

- Removed the Anthropic and Uber HTML page parsers. Other RSS feeds stay.
- Removed the optional Cloudflare scheduler, its `cf build` image, and the R2 publishing journal. The publishing history stays in SQLite, and card uploads still use `FEEDROOM_MEDIA_R2_*`.
- Removed the manual 14-day seen file, `scripts/ai_news_collect.py`, and the `--state` and `--mark-seen` options. The scheduled Docker command is unchanged.

## [v00004] - 2026-11-29

### Changed

- Keep the existing scheduler image through activation checks, then remove it and any old rollback tags once the new release is verified.
- Update the architecture diagram and runbook for the Mac schedules, the staged Sunday digest, and Cloudflare R2 card storage.
- Schedule afternoon paper posts Monday through Saturday at 15:00 HKT, and skip Sunday catch-up runs.
- Document all three Threads post formats with a published daily digest and sample paper and weekly previews.

## [v00003] - 2026-11-29

### Added

- Publish Sunday weekly digests with the weekly card layout and the shared Threads journal. An explicit Sunday cutoff resumes the same weekly record after midnight.

### Fixed

- Retry unavailable arXiv abstracts after refreshing the afternoon reading shortlist and continue to the next paper when a grounded summary cannot fit.
- Recover missing daily originals when replaying weekly candidates, using the same source checks as live collection.

## [v00002] - 2026-11-28

### Fixed

- Retry Threads account verification after temporary network failures, including DNS timeouts, before collecting a digest.
- Allow up to three daily draft attempts. If a card summary still contains unsupported figures on the third attempt, omit that summary and keep the validated headline and card.

## [v00001] - 2026-11-26

### Added

- Added an afternoon 「今日讀一篇」 preview and publisher that reuses the morning reading snapshot, falls back to paper-only collection, deduplicates arXiv paper versions and writes from the original abstract.
- Added an editorial weekly preview that starts from published daily stories, allows one sourced supplement, and renders ordered weekly cards.
- Persisted confirmed Threads post IDs before fetching their publication times, so incomplete metadata responses leave the post recorded as published.
- Added DAIR.AI Papers of the Week to the daily digest's reading candidates, with cross-source arXiv deduplication.
- Added explicit Threads card publishing with a dedicated private R2 bucket, Hong Kong date folders and short-lived image URLs.
- Added an opt-in preview that renders one 1080 × 1350 news card per selected Threads headline, with a source-grounded summary and a fixture for Docker or local replays.

- Added the `feedroom` Python package and CLI for collection, preview, and daily Threads publishing with account verification and a durable post journal.
- Added popular papers as a separate reading lane, grouped related source coverage, and added a validated OpenRouter writer for Cantonese Threads posts.
- Added local Docker and Cloudflare scheduled job configuration and Python, container, and scheduler checks.
- Added merged same-repository branch cleanup with pre-delete branch checks, an explicit SHA lease, and 22 regression tests.

### Changed

- Use `feedroom-cards` for versioned cards images and allow the scheduler to select that image with `FEEDROOM_CARDS_IMAGE`.
- Scoped publication claims to account, Hong Kong date and slot while retaining existing daily publication records.
- Labelled daily news cards with 「每日 AI 摘要」 and styled weekly previews with a pale sage background and a 「每週 AI 摘要」 label.
- Aligned headlines across paired weekly cards so readers can follow the same story across slides.
- Shortened Cantonese digest headlines to their opening main clause, with supporting details in the card summary.
- Limited remote branch cleanup to PRs merged into `main` and documented the local branch cleanup and Docker image rebuild on the scheduled host.
- Formatted the daily Threads digest as a Hong Kong date followed by five or six headline bullets when the evidence and post length allow. The journal retains each headline's source URL and the deduplication IDs for related coverage.
- Added the `AI Threads` topic tag to daily posts and removed the lead link preview and Feedroom's automatic AI self-disclosure.

### Fixed

- Kept daily stories whose Threads publication is in the weekly window even when their original articles predate it. Applied the same Hong Kong date rules to live and replayed candidates and filtered supplemental papers before ranking them.
- Grounded weekly headlines and card copy in the original source linked to each story.

- Removed Feedroom's 5,000-token limit on OpenRouter requests so model reasoning can run beyond that limit and still return a draft.
- Excluded published papers before capping the reading shortlist for Threads.
- Added a container readiness check before publication and paginated post recovery after a lost response.
- Kept valid stories when a feed article URL is malformed or an individual TLDR issue fails.
- Recognized Anthropic listing cards with a date in the card header and title in a sibling link.

### Removed

- Removed the archived MODHAUS reports from `reports/`.

### Documentation

- Documented the `vXXXXX` release process and the local Docker image policy for versioned builds, pre-activation checks, rollback retention and scoped cleanup.
- Removed the repository-level briefing skills and routed Feedroom previews through the CLI.
- Moved daily trigger ownership to the deployment scheduler and documented credential setup, retries, and cutover.
- Added repository guidance links, a collector and delivery architecture overview, and a changelog on 2026-11-07.
- Updated the README, architecture, and contributor guidance for the daily digest, with Docker Compose and SQLite as the primary setup and Cloudflare with R2 as an option.

This file begins tracking from 2026-11-07. Earlier source-maintenance history remains in Git.
