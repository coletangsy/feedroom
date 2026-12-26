from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, call, patch

from feedroom.briefing import select_draft, thread_length
from cli_support import cli_json
from feedroom.collector import DAILY_PAPERS, DAIR_AI_PAPERS, candidate, collect
from feedroom.journal import LocalJournal
from feedroom.paper import load_reading, save_reading, select_paper
from feedroom.publishing import deliver
from feedroom.threads import Threads, ThreadsError

NOW = datetime(2026, 11, 24, 7, tzinfo=UTC)
DAY = "2026-11-24"
ABSTRACT = b'''<blockquote class="abstract mathjax"><span class="descriptor">Abstract:</span>
We investigate inference latency and introduce a cache that reuses intermediate representations.
</blockquote><div>Unrelated claim: 99% improvement.</div>'''
SUMMARY = "研究探討點樣縮短推論時間，作者提出重用中間表徵嘅快取方法。"


def paper(index=1, *, source=DAILY_PAPERS, version=""):
    return candidate(source, f"Efficient inference with reusable representations {index}",
                     f"https://arxiv.org/abs/2611.{index:05d}{version}", "2026-11-23",
                     "Curator says 99% improvement.", 8, section="reading", upvotes=125)


def collection(*items, now=NOW, errors=()):
    return {"collected_at": now.isoformat(), "candidates": list(items), "collection_errors": list(errors)}


def selected_draft(result, _used, *, day):
    return result["draft"]


class DailyPaperTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.state = self.root / "threads.sqlite3"
        self.page = self.enterContext(patch("feedroom.paper.ArticleReader.page", return_value=ABSTRACT))
        self.complete = self.enterContext(patch("feedroom.paper.complete_json", return_value={"summary": SUMMARY}))

    def setup_cli(self):
        self.enterContext(patch.dict("os.environ", {"THREADS_ACCOUNT_ID": "11", "THREADS_ACCESS_TOKEN": "synthetic",
                                                   "FEEDROOM_STATE_DB": str(self.state)}, clear=True))
        self.clock = self.enterContext(patch("feedroom.cli.datetime"))
        self.clock.now.return_value = NOW
        threads = Mock(spec=Threads, account_id="11")
        threads.status.return_value = "FINISHED"
        threads.publication_time.return_value = None
        self.enterContext(patch("feedroom.cli.Threads", return_value=threads))
        self.refresh = self.enterContext(patch("feedroom.cli.collect"))
        self.enterContext(patch("feedroom.publishing.sleep"))
        return threads

    def test_morning_snapshot_reused_in_preview_and_same_day_publish(self):
        morning_paper, afternoon_paper = paper(1), paper(2)
        threads = self.setup_cli()
        threads.create.side_effect = ["22", "23"]
        threads.create_reply.return_value = "24"
        threads.publish.side_effect = ["32", "33", "34"]
        morning = NOW - timedelta(hours=7)
        with (patch("feedroom.cli.collect_from_args", return_value=collection(morning_paper, afternoon_paper, now=morning)),
              patch("feedroom.cli.write_draft", return_value=select_draft(collection(morning_paper), set()))):
            self.clock.now.return_value = morning
            cli_json("publish")
            self.assertEqual(load_reading(self.root / "reading-11.json", NOW)["candidates"], [morning_paper, afternoon_paper])
            journal = LocalJournal(self.state, "11")
            before_preview = journal.read()
            self.clock.now.return_value = NOW
            preview = cli_json("paper-preview")
            self.assertEqual(preview["candidate_source"], "cached")
            self.assertEqual(preview["draft"]["source_url"], afternoon_paper["url"])
            self.assertEqual(journal.read(), before_preview)
            self.assertEqual(threads.publish.call_count, 1)
            published = cli_json("paper-publish")
            self.assertEqual(published, {"status": "published", "day": DAY, "post_id": "33", "collection_errors": []})
            self.assertEqual(cli_json("paper-publish")["status"], "already_published")
        self.refresh.assert_not_called()
        self.assertEqual(self.page.call_count, 2)
        self.assertEqual(threads.verify_account.call_count, 3)
        posts, _ = journal.read()
        self.assertEqual({key: post["post_id"] for key, post in posts.items()}, {DAY: "32", f"{DAY}:paper": "33"})
        self.assertEqual(posts[f"{DAY}:paper"]["reply_post_id"], "34")
        self.assertNotIn(afternoon_paper["url"], posts[f"{DAY}:paper"]["text"])
        self.assertEqual(posts[f"{DAY}:paper"]["text"], preview["draft"]["text"])
        threads.create_reply.assert_called_once_with(afternoon_paper["url"], reply_to_id="33")
        threads.create.assert_called_with(preview["draft"]["text"], topic_tag="AI Threads")
        self.assertEqual(threads.publish.call_args_list, [call("22"), call("23"), call("24")])

    def test_snapshot_must_be_from_same_hong_kong_date_and_not_in_the_future(self):
        path = self.root / "reading.json"
        self.assertIsNone(load_reading(path, NOW))
        save_reading(path, collection(paper(), now=NOW - timedelta(hours=8)))
        self.assertIsNotNone(load_reading(path, NOW))  # 23:00 UTC is already 07:00 HKT.
        save_reading(path, collection(paper(), now=NOW - timedelta(hours=16)))
        self.assertIsNone(load_reading(path, NOW))
        save_reading(path, collection(paper(), now=NOW + timedelta(minutes=1)))
        self.assertIsNone(load_reading(path, NOW))
        path.write_text("not JSON", encoding="utf-8")
        self.assertIsNone(load_reading(path, NOW))

    def test_fallback_uses_paper_sources_only_and_skips_used_and_unverified_papers(self):
        used, unavailable, fresh = paper(1), paper(2), paper(3, source=DAIR_AI_PAPERS.name)
        cache = collection(paper(1, version="v2"), unavailable)
        curated = {"title": fresh["title"], "url": fresh["url"], "summary": fresh["summary_or_snippet"],
                   "published_at": fresh["published_at"]}
        with (patch("feedroom.collector.feed_entries") as feeds, patch("feedroom.collector.github_entries") as releases,
              patch("feedroom.collector.tldr_entries") as tldr, patch("feedroom.collector.hn_entries") as hn,
              patch("feedroom.collector.paper_candidates", return_value=[used, unavailable]),
              patch("feedroom.collector.dair_entries", return_value=[curated])):
            self.page.side_effect = [b"", b"", ABSTRACT]
            result = select_paper(cache, lambda ids: collect(0, 8, as_of=NOW, published_ids=ids,
                                                           reading_only=True), {used["id"]}, day=DAY)
        self.assertEqual(result["candidate_source"], "fresh")
        self.assertEqual(result["draft"].source_url, fresh["url"])
        self.assertEqual(result["collection_errors"][0]["source"], unavailable["url"])
        self.assertEqual([call.args[0] for call in self.page.call_args_list], [unavailable["url"], unavailable["url"], fresh["url"]])
        for source in (feeds, releases, tldr, hn):
            source.assert_not_called()

    def test_provided_papers_require_integer_votes_only_for_hugging_face(self):
        rows = [{**paper(index), "upvotes": votes} for index, votes in enumerate(("100", 99, 100), 1)]
        curated = paper(4, source=DAIR_AI_PAPERS.name)
        del curated["upvotes"]
        refresh = Mock()
        for used, expected in ((set(), rows[-1]), ({rows[-1]["id"]}, curated)):
            with self.subTest(used=used):
                self.page.reset_mock()
                result = select_paper(collection(*rows, curated), refresh, used, day=DAY, provided=True)
                self.assertEqual(result["draft"].source_url, expected["url"])
                self.page.assert_called_once_with(expected["url"])
        refresh.assert_not_called()

    def test_refresh_retries_an_abstract_once_after_the_morning_snapshot(self):
        original, duplicate = paper(), paper(version="v2")
        cached = collection(original, duplicate)
        refresh = Mock(return_value=collection(original, duplicate))
        self.page.side_effect = [b"", ABSTRACT]
        result = select_paper(cached, refresh, set(), day=DAY)
        refresh.assert_called_once_with(set())
        self.assertEqual(result["candidate_source"], "fresh")
        self.assertEqual(result["draft"].source_url, original["url"])
        self.assertEqual([call.args[0] for call in self.page.call_args_list], [original["url"]] * 2)

    def test_preview_and_publish_skip_the_first_paper_when_its_summary_cannot_fit(self):
        long_title = candidate(DAILY_PAPERS, "Long paper title " + "x" * 441, paper()["url"], DAY,
                               "Curator snippet.", 8, section="reading", upvotes=125)
        available = paper(2)
        save_reading(self.root / "reading-11.json", collection(long_title, available))
        threads = self.setup_cli()
        threads.create.return_value = "23"
        threads.create_reply.return_value = "24"
        threads.publish.return_value = "33"
        preview = cli_json("paper-preview")
        cli_json("paper-publish")
        self.assertEqual(preview["draft"]["source_url"], available["url"])
        self.assertEqual(preview["collection_errors"][0]["source"], long_title["url"])
        self.assertIn("Shorten", self.complete.call_args_list[1].args[2])
        threads.create.assert_called_once_with(preview["draft"]["text"], topic_tag="AI Threads")
        self.assertEqual(self.complete.call_count, 6)
        self.refresh.assert_not_called()

    def test_writer_gets_only_original_abstract_without_numeric_token_validation(self):
        original = paper()
        self.page.return_value = b'''<blockquote class="abstract mathjax"><span class="descriptor">Abstract:</span>
The evaluation covered 35K users and measured reusable representations.
</blockquote><div>Unrelated claim: 99% improvement.</div>'''
        self.complete.return_value = {"summary": "研究報告涵蓋咗3.5萬名用戶。"}
        draft = select_paper(None, Mock(return_value=collection(original)), set(), day=DAY)["draft"]
        self.assertIn("35K", self.complete.call_args.args[1]["abstract"])
        self.assertNotIn("99", self.complete.call_args.args[1]["abstract"])
        self.assertEqual(self.complete.call_count, 1)
        self.assertEqual(draft.text.splitlines(), [f"{DAY} | 今日讀一篇", "", original["title"], "研究報告涵蓋咗3.5萬名用戶。"])
        self.assertNotIn(original["url"], draft.text)
        self.assertLessEqual(thread_length(draft.text), 500)

    def test_original_abstract_keeps_mathematical_comparisons(self):
        self.page.return_value = b'<blockquote class="abstract">Abstract: $x&lt;y$ and $a&gt;b$ hold.</blockquote>'
        select_paper(collection(paper()), Mock(), set(), day=DAY)
        self.assertEqual(self.complete.call_args.args[1]["abstract"], "$x<y$ and $a>b$ hold.")

    def test_legacy_versioned_source_url_excludes_the_same_paper_with_a_different_title(self):
        original = paper()
        morning = candidate("Hacker News", "The morning digest used a different title",
                            original["url"] + "v2?utm_source=hn", DAY, "Source excerpt.", 8, section="latest")
        journal = LocalJournal(self.state, "11")
        self.assertTrue(journal.write({DAY: {"status": "published", "candidate_id": morning["id"],
                                             "title_id": morning["title_id"], "source_urls": [morning["url"]]}}, None))
        threads = Mock(spec=Threads)
        result = deliver(journal, threads, lambda used: select_paper(collection(original), Mock(return_value=collection()),
                                                                        used, day=DAY), NOW, write=selected_draft, slot="paper")
        self.assertEqual(result["status"], "no_story")
        self.complete.assert_not_called()
        self.page.assert_not_called()
        threads.create.assert_not_called()

    def test_preview_selects_from_read_only_or_missing_history(self):
        published, available = paper(1), paper(2)
        candidates = self.root / "candidates.json"
        candidates.write_text(json.dumps(collection(published, available)), encoding="utf-8")
        journal = LocalJournal(self.root / "existing.sqlite3", "11")
        self.assertTrue(journal.write({DAY: {"status": "published", "source_url": published["url"] + "v2"}}, None))
        before = journal.read()
        empty = self.root / "empty.sqlite3"
        empty.touch()
        missing = self.root / "new" / "threads.sqlite3"

        for path, expected in ((journal.path, available), (empty, published), (missing, published)):
            with (self.subTest(journal=path.name),
                  patch.dict("os.environ", {"THREADS_ACCOUNT_ID": "11", "FEEDROOM_STATE_DB": str(path)}, clear=True),
                  patch("feedroom.cli.Threads") as threads):
                result = cli_json("paper-preview", "--candidates", str(candidates))
                self.assertEqual(result["draft"]["source_url"], expected["url"])
                threads.assert_not_called()
        self.assertEqual(journal.read(), before)
        self.assertEqual(empty.read_bytes(), b"")
        self.assertFalse(missing.parent.exists())

    def test_unverified_original_does_not_create_a_post(self):
        journal = LocalJournal(self.state, "11")
        threads = Mock(spec=Threads)
        self.page.return_value = b"<div>Only a curator snippet</div>"
        result = deliver(journal, threads, lambda used: select_paper(None, Mock(return_value=collection(
                paper(), errors=[{"source": DAILY_PAPERS, "error": "timeout"}])), used, day=DAY), NOW,
                write=selected_draft, slot="paper")
        self.assertEqual(result["status"], "collection_incomplete")
        self.assertEqual(journal.read()[0], {})
        threads.create.assert_not_called()

    def test_paper_slot_recovers_lost_response_and_keeps_other_slots_independent(self):
        journal = LocalJournal(self.state, "11")
        threads = Mock(spec=Threads)
        threads.create.side_effect = ["22", "23", "24"]
        threads.create_reply.side_effect = ["25", "26"]
        threads.status.return_value = "FINISHED"
        threads.publication_time.return_value = None
        threads.publish.side_effect = ["32", ThreadsError("connection lost"), "34", "35", "36"]
        threads.find_post.return_value = "33"
        with patch("feedroom.publishing.sleep"):
            self.assertEqual(deliver(journal, threads, Mock(return_value=collection(paper(1))), NOW,
                                     write=select_draft)["status"], "published")
            with self.assertRaisesRegex(ThreadsError, "connection lost"):
                deliver(journal, threads, Mock(return_value=collection(paper(2))), NOW, write=select_draft, slot="paper")
            threads.status.side_effect = ["PUBLISHED", "FINISHED", "FINISHED", "FINISHED"]
            self.assertEqual(deliver(journal, threads, Mock(return_value=collection(paper(3))), NOW,
                                     write=select_draft, slot="weekly")["status"], "published")
            self.assertEqual(journal.read()[0][f"{DAY}:paper"]["status"], "reply_pending")
            threads.create_reply.assert_called_once_with(paper(3)["url"], reply_to_id="34")
            self.assertEqual(deliver(journal, threads, Mock(), NOW, write=select_draft, slot="paper")["status"],
                             "published")
            self.assertEqual(deliver(journal, threads, Mock(), NOW, write=select_draft, slot="paper")["status"],
                             "already_published")
        posts = journal.read()[0]
        self.assertEqual({key: post["post_id"] for key, post in posts.items()},
                         {DAY: "32", f"{DAY}:paper": "33", f"{DAY}:weekly": "34"})
        self.assertEqual(posts[f"{DAY}:paper"]["reply_post_id"], "36")
        self.assertEqual(posts[f"{DAY}:weekly"]["reply_post_id"], "35")
        self.assertEqual([call.args[0] for call in threads.publish.call_args_list], ["22", "23", "24", "25", "26"])

    def test_other_slot_pauses_the_paper_until_its_container_has_definitively_failed(self):
        for terminal in ("EXPIRED", "ERROR"):
            with self.subTest(terminal=terminal):
                journal = LocalJournal(self.state, terminal)
                self.assertTrue(journal.write({DAY: {"status": "publishing", "container_id": "22"}}, None))
                threads = Mock(spec=Threads)
                threads.create.return_value = "23"
                threads.create_reply.return_value = "24"
                threads.publish.side_effect = ["33", "34"]
                threads.publication_time.return_value = None
                threads.status.side_effect = ["IN_PROGRESS", terminal, "FINISHED", "FINISHED"]
                collect = Mock(return_value=collection(paper()))
                with patch("feedroom.publishing.sleep"):
                    with self.assertRaisesRegex(ThreadsError, "unresolved"):
                        deliver(journal, threads, collect, NOW, write=select_draft, slot="paper")
                    collect.assert_not_called()
                    self.assertEqual(deliver(journal, threads, collect, NOW, write=select_draft, slot="paper")["status"],
                                     "published")
                self.assertEqual(journal.read()[0][DAY]["reason"], terminal)
                self.assertEqual(journal.read()[0][f"{DAY}:paper"]["reply_post_id"], "34")
                self.assertEqual([call.args[0] for call in threads.publish.call_args_list], ["23", "24"])
