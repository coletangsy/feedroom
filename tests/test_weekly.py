from dataclasses import asdict
from datetime import datetime, timedelta
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError
from urllib.robotparser import RobotFileParser

from cli_support import cli_json
from feedroom.briefing import CardDraft, build_card, select_draft
from feedroom.cli import main
from feedroom.collector import DAILY_PAPERS, DAIR_AI_PAPERS, TLDR_AI_FEED, Feed, candidate, collect, item_id
from feedroom.evidence import ArticleReader, group_stories
from feedroom.journal import LocalJournal
from feedroom.publishing import deliver
from feedroom.threads import Threads, ThreadsError
from feedroom.weekly import daily_posts, weekly_groups, weekly_window


def article(slug, published, *, source="Fixture", section="latest"):
    return candidate(source, f"Independent update {slug}", f"https://example.com/{slug}",
                     published, "The original source explains the release.", 8, section=section)


WEEK = weekly_window("2026-11-22T18:00:00+08:00")


class WeeklyInputsTests(TestCase):
    def test_week_bounds_use_hong_kong_monday_even_while_utc_is_sunday(self):
        start, cutoff = weekly_window("2026-11-15T17:00:00Z")
        self.assertEqual(start.isoformat(), "2026-11-16T00:00:00+08:00")
        self.assertEqual(cutoff.isoformat(), "2026-11-16T01:00:00+08:00")

    def test_shortlist_respects_cutoff_and_excludes_issue_coverage_dates(self):
        before_week = article("before-week", "2026-11-15T15:59:00Z")
        at_start = article("at-start", "2026-11-15T16:00:00Z")
        at_cutoff = article("at-cutoff", "2026-11-22T10:00:00Z")
        after_cutoff = article("after-cutoff", "2026-11-22T10:01:00Z")
        undated_time = article("date-only", "2026-11-22")
        curated = article("curated", "2026-11-22", source=DAIR_AI_PAPERS.name, section="reading")
        invalid_lane = article("invalid-lane", "2026-11-22", source=DAIR_AI_PAPERS.name)
        groups = weekly_groups([before_week, at_start, at_cutoff, after_cutoff, undated_time, curated, invalid_lane], {}, *WEEK)
        self.assertEqual({group[0]["id"] for group, _ in groups}, {item["id"] for item in (at_start, at_cutoff, undated_time)})

    def test_published_daily_records_match_legacy_urls_and_ids_within_the_week(self):
        by_url = article("url", "2026-11-15T15:59:00Z")
        by_id = article("id", "2026-11-15")
        failed, late, unknown = [article(slug, "2026-11-19") for slug in ("failed", "late", "unknown")]
        posts = {
            "2026-11-18": {"status": "published", "source_url": by_url["url"] + "/?utm_source=daily",
                           "published_at": "2026-11-18T09:01:00+08:00"},
            "2026-11-19": {"status": "published", "source_urls": [unknown["url"]]},
            "2026-11-20": {"status": "published", "related_ids": [by_id["id"]],
                           "published_at": "2026-11-20T09:01:00+08:00"},
            "2026-11-21": {"status": "failed", "source_urls": [failed["url"]]},
            "2026-11-21:paper": {"status": "published", "source_urls": [failed["url"]],
                                 "published_at": "2026-11-21T15:00:00+08:00"},
            "2026-11-22": {"status": "published", "source_urls": [late["url"]],
                           "published_at": "2026-11-22T18:05:00+08:00",
                           "prepared_at": str(int(datetime.fromisoformat("2026-11-22T17:55:00+08:00").timestamp()))},
        }
        groups = weekly_groups([failed, by_url, by_id, late, unknown], posts, *WEEK)
        self.assertEqual({group[0]["id"]: daily for group, daily in groups}, {
            by_url["id"]: True, by_id["id"]: True, failed["id"]: False, late["id"]: False, unknown["id"]: False,
        })

    def test_paper_replay_checks_votes_and_recomputes_the_title_key(self):
        at_limit = article("qualified", "2026-11-17", source=DAILY_PAPERS, section="reading")
        below = article("below", "2026-11-17", source=DAILY_PAPERS, section="reading")
        posts = {"2026-11-18": {"status": "published", "title_id": at_limit["title_id"],
                                "published_at": "2026-11-18T09:30:00+08:00"}}
        at_limit.update(upvotes=100, title_id="legacy-title-id")
        below.update(upvotes=99)
        self.assertEqual(weekly_groups([below, at_limit], posts, *WEEK), [([at_limit], True)])

    def test_versioned_arxiv_alias_matches_daily_record_without_fetch_fallback(self):
        current = candidate(
            DAILY_PAPERS, "Updated paper title", "https://arxiv.org/abs/2611.00001",
            "2026-11-01", "Research on model inference.", 8, section="reading", upvotes=120,
        )
        posts = {
            "2026-11-20": {
                "status": "published",
                "published_at": "2026-11-20T09:00:00+08:00",
                "source_urls": ["https://arxiv.org/abs/2611.00001v2"],
            },
        }

        self.assertEqual(weekly_groups([current], posts, *WEEK), [([current], True)])

    def test_versioned_arxiv_journal_links_create_one_deterministic_fallback(self):
        posts = {
            "2026-11-20": {
                "status": "published",
                "published_at": "2026-11-20T09:00:00+08:00",
                "source_urls": [
                    "https://arxiv.org/abs/2611.00001v2",
                    "https://arxiv.org/abs/2611.00001",
                ],
            },
        }

        groups = weekly_groups([], posts, *WEEK)

        self.assertEqual(len(groups), 1)
        self.assertTrue(groups[0][1])
        self.assertEqual(groups[0][0][0]["url"], "https://arxiv.org/abs/2611.00001")

    def test_versioned_arxiv_aliases_share_one_story_group(self):
        original = candidate(
            DAILY_PAPERS, "Original paper title", "https://arxiv.org/abs/2611.00001",
            "2026-11-01", "Research on model inference.", 8, section="reading", upvotes=120,
        )
        revised = candidate(
            DAILY_PAPERS, "Revised paper title", "https://arxiv.org/abs/2611.00001v2",
            "2026-11-01", "Research on model inference.", 8, section="reading", upvotes=120,
        )

        groups = group_stories([original, revised])

        self.assertEqual(len(groups), 1)
        self.assertEqual({item["url"] for item in groups[0]}, {
            "https://arxiv.org/abs/2611.00001", "https://arxiv.org/abs/2611.00001v2",
        })

    def test_weekly_replay_requires_original_publication_date_for_aggregated_articles(self):
        direct = article("direct", "2026-11-20")
        hn = article("hn", "2026-11-20", source="Hacker News")
        tldr = article("tldr", "2026-11-20", source=TLDR_AI_FEED.name)
        self.assertEqual(weekly_groups([hn, tldr, direct], {}, *WEEK), [([direct], False)])

    def test_original_source_collection_skips_aggregators(self):
        with (patch("feedroom.collector.FEEDS", ()), patch("feedroom.collector.GITHUB_RELEASES", ()),
              patch("feedroom.collector.paper_candidates", return_value=[]), patch("feedroom.collector.dair_entries", return_value=[]),
              patch("feedroom.collector.hn_entries") as hn, patch("feedroom.collector.tldr_entries") as tldr):
            self.assertEqual(collect(162, 150, as_of=WEEK[1], include_aggregators=False)["candidates"], [])
        hn.assert_not_called()
        tldr.assert_not_called()

    def test_collect_keeps_a_daily_paper_over_a_duplicate_feed_title(self):
        start, cutoff = weekly_window("2026-11-17T18:00:00+08:00")
        url = "https://arxiv.org/abs/2611.00001"
        paper = {"paper": {"id": "2611.00001", "title": "Research on model inference",
                           "summary": "The study measured inference latency.", "publishedAt": "2026-11-01",
                           "upvotes": 120}}
        report = {"url": "https://example.com/model", "title": paper["paper"]["title"],
                  "published_at": "2026-11-16", "summary": "A new model inference release."}
        with (patch("feedroom.collector.FEEDS", (Feed("Fixture", "https://example.com/feed", 5),)),
              patch("feedroom.collector.feed_entries", return_value=[report]),
              patch("feedroom.collector.GITHUB_RELEASES", ()),
              patch("feedroom.collector.fetch", side_effect=[json.dumps([paper]).encode(), b"[]"])):
            result = collect(48, 150, as_of=cutoff, week_start=start,
                             daily_keys={item_id(url, "")}, include_aggregators=False)
        [selected] = result["candidates"]
        self.assertEqual(selected["url"], url)

    def test_holds_room_for_supplements_when_daily_shortlist_is_full(self):
        articles = [article(f"topic-{index}", "2026-11-19") for index in range(15)]
        posts = {"2026-11-20": {"status": "published", "published_at": "2026-11-20T09:01:00+08:00",
                                "source_urls": [item["url"] for item in articles[:-2]]}}
        groups = weekly_groups(articles, posts, *WEEK)
        self.assertEqual(sum(daily for _, daily in groups), 10)
        self.assertEqual(len(groups), 12)

    def test_supplements_prefer_varied_publishers_before_reusing_one(self):
        repeated = [article(f"topic-{index}", "2026-11-19", source="Same publisher") for index in range(5)]
        other = article("another-topic", "2026-11-19", source="Another publisher")
        groups = weekly_groups([*repeated, other], {}, *WEEK)
        self.assertEqual([group[0]["source"] for group, _ in groups], [
            "Same publisher", "Another publisher", "Same publisher", "Same publisher",
        ])

    def test_bad_entry_does_not_discard_other_published_daily_history(self):
        valid_item = article("valid", "2026-11-19")
        posts = {
            "2026-11-19": {}, "2026-11-20": {"status": "published", "prepared_at": "invalid"},
            "2026-11-21": {"status": "published", "published_at": "2026-11-21T09:01:00+08:00",
                           "source_urls": [valid_item["url"]]},
        }
        self.assertEqual(weekly_groups([valid_item], posts, *WEEK), [([valid_item], True)])

    def test_reads_only_the_requested_account_from_existing_sqlite_without_creating_a_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "daily state.sqlite3"
            original = {"2026-11-20": {"status": "published", "source_url": "https://example.com/story"}}
            self.assertTrue(LocalJournal(path, "123").write(original, None))
            self.assertTrue(LocalJournal(path, "456").write({"unrelated": True}, None))
            self.assertEqual(daily_posts(path, "123"), original)
            self.assertEqual(daily_posts(path, "999"), {})
            missing = Path(directory) / "missing.sqlite3"
            with self.assertRaisesRegex(ValueError, "journal"):
                daily_posts(missing, "123")
            self.assertFalse(missing.exists())

    def test_weekly_reader_can_follow_only_the_same_article_trailing_slash(self):
        url = "https://openai.com/index/story"
        for location, allowed in (("/index/story/", True), ("https://other.example/index/story/", False)):
            with self.subTest(location=location):
                reader = ArticleReader(follow_article_slash=True)
                robots = RobotFileParser()
                robots.parse(["User-agent: *", "Disallow:"])
                reader.robots["openai.com"] = robots
                redirect = HTTPError(url, 301, "Moved", {"Location": location}, None)
                with (patch.object(reader, "fetch", side_effect=[redirect, b"source document"]) as fetch,
                      patch("feedroom.evidence.extract", return_value="Article text")):
                    self.assertEqual(reader.text(url), "Article text" if allowed else "")
                self.assertEqual([call.args[0] for call in fetch.call_args_list], [url, url + "/"] if allowed else [url])


class WeeklyPreviewTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.journal = LocalJournal(self.root / "threads.sqlite3", "123")
        self.cards = self.root / "weekly-cards"

    def preview(self, *, cutoff=WEEK[1].isoformat(), candidates=None, cards=False):
        args = ["weekly-preview", "--as-of", cutoff, "--account", "123", "--daily-journal", str(self.journal.path)]
        if candidates is not None:
            path = self.root / "candidates.json"
            path.write_text(json.dumps({"candidates": candidates, "collection_errors": []}), encoding="utf-8")
            args.extend(["--candidates", str(path)])
        if cards:
            args.extend(["--cards-dir", str(self.cards)])
        return cli_json(*args)

    def test_live_preview_recovers_a_daily_link_missing_from_publisher_listings(self):
        url = "https://openai.com/index/older-release"
        excerpt = "The team released a benchmark for long context models. " * 12
        self.journal.write(
            {"2026-11-16": {"status": "published", "published_at": "2026-11-16T08:00:00+08:00",
                            "source_url": url, "text": "每日摘要：未經驗證嘅舊圖卡文案。"}}, None,
        )
        with (patch("feedroom.collector.FEEDS", ()), patch("feedroom.collector.GITHUB_RELEASES", ()),
              patch("feedroom.collector.paper_candidates", return_value=[]),
              patch.object(ArticleReader, "text", return_value=excerpt) as reader,
              patch("feedroom.weekly_writer._complete_weekly", return_value={"items": []}) as model):
            self.preview(cutoff="2026-11-16T18:00:00+08:00")
            self.preview(cutoff="2026-11-16T18:00:00+08:00", candidates=[])
        self.assertEqual(reader.call_args_list, [call(url), call(url)])
        self.assertEqual(model.call_args_list[0], model.call_args_list[1])
        [event] = model.call_args.args[0]["events"]
        self.assertTrue(event["daily_backed"])
        self.assertEqual(event["primary_source"]["url"], url)
        self.assertEqual(event["primary_source"]["article_excerpt"], excerpt)
        self.assertIsNone(event["primary_source"]["source_date"])
        self.assertNotIn("未經驗證", json.dumps(event, ensure_ascii=False))

    def test_cli_previews_weekly_card_without_accessing_threads(self):
        item = article("release", "2026-11-19")
        card = build_card("開源模型有更新", item, "開發團隊公佈新版。")
        draft = CardDraft(item["id"], item["title_id"], "每週草稿", cards=(card,))
        self.journal.write(
            {"2026-11-20": {"status": "published", "published_at": "2026-11-20T09:01:00+08:00",
                            "source_urls": [item["url"]]}}, None,
        )
        with (patch("feedroom.cli.write_weekly_draft", return_value=draft) as writer,
              patch("feedroom.cli.render_cards", return_value=(self.cards / "01.png",)) as render,
              patch("feedroom.cli.Threads") as threads):
            result = self.preview(candidates=[item], cards=True)
        self.assertEqual(writer.call_args.args, ([([item], True)],))
        render.assert_called_once_with((card,), self.cards, weekly=True)
        threads.assert_not_called()
        self.assertEqual(result["status"], "draft")
        self.assertEqual(result["coverage"]["cutoff"], "2026-11-22T18:00:00+08:00")
        self.assertEqual(result["card_images"], [str(self.cards / "01.png")])

    def test_empty_week_leaves_no_output_directory(self):
        result = self.preview(candidates=[], cards=True)
        self.assertEqual(result["status"], "no_story")
        self.assertEqual(result["card_images"], [])
        self.assertFalse(self.cards.exists())

    def test_live_collection_matches_replay_across_hong_kong_monday(self):
        before_start = article("before", "2026-11-15T15:50:00Z")
        carryover = article("carryover", "2026-11-15T15:50:00Z")
        on_monday = article("monday-date-only", "2026-11-16")
        after_cutoff = candidate("OpenAI", "Future AI release", "https://openai.com/index/future",
                                 "2026-11-15T17:01:00Z", "The original source explains the release.", 8,
                                 section="latest")
        items = [before_start, carryover, on_monday, after_cutoff]
        feed_entries = [dict(title=f"{item['title']} AI model release", url=item["url"],
                             summary=item["summary_or_snippet"], published_at=item["published_at"]) for item in items]
        self.journal.write(
            {"2026-11-16": {"status": "published", "published_at": "2026-11-16T00:30:00+08:00",
                            "source_urls": [carryover["url"], after_cutoff["url"]]}}, None,
        )
        with (patch("feedroom.collector.feed_entries", return_value=feed_entries),
              patch("feedroom.collector.GITHUB_RELEASES", ()),
              patch("feedroom.collector.paper_candidates", return_value=[]),
              patch("feedroom.cli.write_weekly_draft", return_value=None) as writer):
            self.preview(cutoff="2026-11-16T01:00:00+08:00")
            self.preview(cutoff="2026-11-16T01:00:00+08:00", candidates=items)
        for call in writer.call_args_list:
            self.assertEqual([(group[0]["url"], daily) for group, daily in call.args[0]],
                             [(carryover["url"], True), (on_monday["url"], False)])

    def test_live_collection_applies_week_start_before_the_paper_limit(self):
        def paper(index, published_at, votes):
            return {"paper": {"id": f"2611.{index:05}", "title": f"Model research {index}",
                              "summary": "Findings from model research.", "publishedAt": published_at,
                              "upvotes": votes}}

        old = [paper(i, "2026-11-15T15:45:00Z", 200 + i) for i in range(8)]
        current = paper(9, "2026-11-16", 100)
        with (patch("feedroom.collector.FEEDS", ()), patch("feedroom.collector.GITHUB_RELEASES", ()),
              patch("feedroom.collector.fetch", return_value=json.dumps([*old, current]).encode()) as fetch,
              patch("feedroom.cli.write_weekly_draft", return_value=None) as writer):
            self.preview(cutoff="2026-11-17T18:00:00+08:00")
        fetch.assert_called_once_with("https://huggingface.co/api/daily_papers?week=2026-W47&limit=100",
                                      follow_redirects=False)
        [(group, backed)] = writer.call_args.args[0]
        self.assertFalse(backed)
        self.assertEqual(group[0]["source"], DAILY_PAPERS)
        self.assertEqual(group[0]["url"], "https://arxiv.org/abs/2611.00009")


class WeeklyPublishTests(TestCase):
    SUNDAY = "2026-11-22"
    TIME = datetime.fromisoformat("2026-11-22T18:00:03+08:00")
    MONDAY = datetime.fromisoformat("2026-11-23T00:04:00+08:00")
    CUTOFF = "2026-11-22T18:00:00+08:00"

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = root / "threads.sqlite3"
        self.journal = LocalJournal(state, "123")
        self.threads = Mock(spec=Threads, account_id="123")
        self.media = Mock()
        self.clock = self.enterContext(patch("feedroom.cli.datetime"))
        self.clock.now.return_value = self.TIME
        self.enterContext(patch.dict("os.environ", {"THREADS_ACCOUNT_ID": "123", "THREADS_ACCESS_TOKEN": "synthetic",
                                                   "FEEDROOM_STATE_DB": str(state)}, clear=True))
        self.enterContext(patch("feedroom.cli.Threads", return_value=self.threads))
        self.enterContext(patch("feedroom.cli.open_media", return_value=self.media))
        self.enterContext(patch("feedroom.publishing.sleep"))
        self.collect = self.enterContext(patch("feedroom.cli.collect", return_value={"candidates": [], "collection_errors": []}))

    def run_weekly(self, *args, expected="published"):
        result = cli_json("weekly-publish", *args)
        self.assertEqual((result["status"], result["day"]), (expected, self.SUNDAY))

    def test_empty_week_skips_without_creating_a_post(self):
        self.run_weekly(expected="no_story")
        self.threads.verify_account.assert_called_once()
        self.assertEqual(self.journal.read()[0], {})
        self.threads.create_image.assert_not_called()
        self.threads.publish.assert_not_called()
        self.media.upload.assert_not_called()

    def test_dual_cards_and_legacy_daily_record_survive_an_uncertain_publish_across_midnight(self):
        item = article("older-release", "2026-11-15")
        old = {"status": "published", "source_url": item["url"], "published_at": "2026-11-19T09:30:00+08:00"}
        self.assertTrue(self.journal.write({"2026-11-19": old}, None))
        self.collect.return_value["candidates"] = [item]
        headline = "研究團隊公開新模型"
        first = "團隊公佈新版，畀研究員直接試用。"
        second = "原文解釋咗今次發佈嘅做法。"
        self.media.upload.return_value = ("https://media.example/one", "https://media.example/two")
        self.threads.create_image.side_effect = ["31", "32"]
        self.threads.create_carousel.return_value = "41"
        self.threads.create_reply.return_value = "71"
        self.threads.status.side_effect = ["FINISHED", "FINISHED", "FINISHED", "PUBLISHED", "FINISHED"]
        self.threads.publish.side_effect = [ThreadsError("connection lost"), "61"]
        self.threads.find_post.return_value = "51"
        self.threads.publication_time.return_value = None
        with (patch("feedroom.weekly_writer.ArticleReader.text", return_value=""),
              patch("feedroom.weekly_writer._complete_weekly", return_value={"items": [
                  {"event_id": "W1", "headline": headline, "summary": first, "detail": second}]}) as writer,
              patch("feedroom.publishing.render_cards", return_value=(Path("01.png"), Path("02.png"))) as render):
            self.assertEqual(main(["weekly-publish"]), 1)
            self.assertTrue(writer.call_args.args[0]["events"][0]["daily_backed"])
            cards = render.call_args.args[0]
            self.assertEqual([card.summary for card in cards], [first, second])
            self.assertEqual(render.call_args.kwargs, {"weekly": True})
            self.clock.now.return_value = self.MONDAY
            self.run_weekly("--as-of", self.CUTOFF)
            self.run_weekly("--as-of", self.CUTOFF, expected="already_published")
        self.collect.assert_called_once()
        self.assertEqual(self.collect.call_args.kwargs["as_of"].isoformat(), self.CUTOFF)
        posts, _ = self.journal.read()
        self.assertEqual(posts["2026-11-19"], old)
        self.assertEqual(set(posts), {"2026-11-19", f"{self.SUNDAY}:weekly"})
        saved = posts[f"{self.SUNDAY}:weekly"]
        self.assertEqual((saved["post_id"], saved["reply_post_id"], saved["status"]), ("51", "61", "published"))
        self.assertNotIn(item["url"], saved["text"])
        self.assertIn(item["url"], saved["source_urls"])
        self.assertTrue(saved["text"].startswith("2026-W47 | 一週回看"))
        self.threads.create_reply.assert_called_once_with(item["url"], reply_to_id="51")
        self.assertEqual(self.threads.create_image.call_args_list, [
            call("https://media.example/one", alt_text=f"{headline}\n{first}\nFixture", carousel_item=True),
            call("https://media.example/two", alt_text=f"{headline}\n{second}\nFixture", carousel_item=True),
        ])
        self.threads.create_carousel.assert_called_once_with(saved["text"], ("31", "32"), topic_tag="AI Threads")
        self.assertEqual(self.threads.publish.call_args_list, [call("41"), call("71")])
        self.threads.find_post.assert_called_once_with(saved["text"], str(int(self.TIME.timestamp())),
                                                       link_attachment=None, media_type="CAROUSEL_ALBUM")

    def test_daily_run_does_not_expire_sunday_weekly_draft_before_a_monday_retry(self):
        item = article("release", "2026-11-20")
        card = build_card("開源模型有更新", item, "開發團隊公佈新版。")
        draft = CardDraft(item["id"], item["title_id"], f"{self.SUNDAY}\n每週 AI 摘要", cards=(card,),
                          source_url=item["url"], source_urls=(item["url"],))
        self.media.upload.return_value = ("https://media.example/one",)
        self.threads.create_image.return_value = "41"
        self.threads.create_reply.return_value = "61"
        self.threads.status.side_effect = ["IN_PROGRESS"] * 5 + ["FINISHED", "FINISHED"]
        self.threads.publish.side_effect = ["51", "52"]
        self.threads.publication_time.return_value = None
        with (patch("feedroom.cli.write_weekly_draft", return_value=draft),
              patch("feedroom.publishing.render_cards", return_value=(Path("01.png"),))):
            self.assertEqual(main(["weekly-publish"]), 1)
            unused = Mock(return_value={"candidates": [], "collection_errors": []})
            self.assertEqual(deliver(self.journal, self.threads, unused, self.MONDAY, write=select_draft)["status"], "no_story")
            self.clock.now.return_value = self.MONDAY
            self.run_weekly("--as-of", self.CUTOFF)
        self.collect.assert_called_once()
        self.threads.create_image.assert_called_once()
        self.assertEqual(self.threads.publish.call_args_list, [call("41"), call("61")])
        self.threads.create_reply.assert_called_once_with(item["url"], reply_to_id="51")

    @patch("feedroom.publishing.render_cards", return_value=(Path("01.png"),))
    def test_weekly_retry_expires_on_the_next_hong_kong_sunday(self, render):
        item = article("release", "2026-11-20")
        card = build_card("開源模型有更新", item, None)
        key = f"{self.SUNDAY}:weekly"
        self.media.upload.return_value = ("https://media.example/one",)
        self.threads.create_image.return_value = "41"
        self.threads.create_reply.return_value = "61"
        self.threads.status.return_value = "FINISHED"
        self.threads.publication_time.return_value = None
        for status, days, daily_first in product(("claimed", "ready"), (6, 7, 8), (False, True)):
            with self.subTest(status=status, days=days, daily_first=daily_first):
                render.reset_mock()
                self.media.reset_mock()
                self.threads.reset_mock()
                self.threads.publish.side_effect = ["51", "52"]
                post = {"status": status, "text": "Weekly", "cards": [asdict(card)], "source_urls": [item["url"]]}
                if status == "ready":
                    post["container_id"] = "41"
                self.assertTrue(self.journal.write({key: post}, self.journal.read()[1]))
                now = self.TIME.replace(hour=0, minute=0, second=0) + timedelta(days=days)
                self.clock.now.return_value = now
                if daily_first:
                    result = deliver(self.journal, self.threads, self.collect, now, write=select_draft)
                    self.assertEqual(result["status"], "no_story")
                if days == 6:
                    self.run_weekly("--as-of", self.CUTOFF)
                    self.assertEqual(self.media.upload.call_count, int(status == "claimed"))
                    self.assertEqual(self.threads.publish.call_args_list, [call("41"), call("61")])
                else:
                    self.assertEqual(main(["weekly-publish", "--as-of", self.CUTOFF]), 1)
                    render.assert_not_called()
                    self.media.upload.assert_not_called()
                    self.threads.publish.assert_not_called()
                    saved = self.journal.read()[0][key]
                    self.assertEqual((saved["status"], saved["reason"]), ("failed", "run_day_ended"))

    def test_expired_week_still_reconciles_the_root_and_sends_only_the_reply(self):
        key = f"{self.SUNDAY}:weekly"
        post = {"status": "publishing", "text": "Weekly", "prepared_at": str(int(self.TIME.timestamp())),
                "container_id": "41", "source_urls": ["https://example.com/story"]}
        self.assertTrue(self.journal.write({key: post}, None))
        self.clock.now.return_value = self.TIME + timedelta(days=8)
        self.threads.status.side_effect = ["PUBLISHED", "FINISHED"]
        self.threads.find_post.return_value = "51"
        self.threads.publication_time.return_value = None
        self.threads.create_reply.return_value = "61"
        self.threads.publish.return_value = "62"
        self.run_weekly("--as-of", self.CUTOFF)
        self.threads.find_post.assert_called_once()
        self.threads.create_reply.assert_called_once_with(post["source_urls"][0], reply_to_id="51")
        self.threads.publish.assert_called_once_with("61")

    def test_explicit_sunday_cutoff_is_required_after_midnight(self):
        self.clock.now.return_value = self.MONDAY
        self.assertEqual(main(["weekly-publish"]), 1)
        self.threads.verify_account.assert_not_called()
