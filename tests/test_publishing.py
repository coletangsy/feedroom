from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from http.client import IncompleteRead
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import Mock, call, patch

from feedroom.briefing import Draft, select_draft
from feedroom.cli import main
from feedroom.collector import DAILY_PAPERS, candidate
from feedroom.evidence import arxiv_story_key
from feedroom.journal import LocalJournal
from feedroom.publishing import deliver, used_story_keys
from feedroom.threads import Threads, ThreadsError

NOW = datetime(2026, 11, 19, 17, tzinfo=UTC)
DAY = "2026-11-20"


def story(title="AI model research", url="https://example.com/story", summary="Source summary", section="latest"):
    return candidate("Source", title, url, NOW.isoformat(), summary, 8, section=section)


def result(*stories, errors=()):
    return {"candidates": list(stories), "collection_errors": list(errors)}


class PublishingTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "threads.sqlite3"
        self.journal = LocalJournal(self.path, "11")
        self.threads = Mock(spec=Threads)
        self.threads.account_id = "11"
        self.threads.create.return_value = "22"
        self.threads.publish.return_value = "33"
        self.threads.publication_time.return_value = None
        self.threads.status.return_value = "FINISHED"
        self.sleep = self.enterContext(patch("feedroom.publishing.sleep"))

    def test_repeated_run_reuses_post_and_history_has_no_14_day_expiry(self):
        original = story()
        collect = Mock(return_value={**result(original), "collected_at": "2026-11-19T10:00:00Z"})
        post = deliver(self.journal, self.threads, collect, NOW, write=select_draft)
        self.assertEqual(post, {"status": "published", "day": DAY, "post_id": "33", "collection_errors": []})
        self.threads.create.assert_called_once_with(f"{DAY} | 每日 AI 摘要\n\n- {original['title']}", topic_tag="AI Threads")

        reopened = LocalJournal(self.path, "11")
        self.assertEqual(deliver(reopened, self.threads, collect, NOW, write=select_draft)["status"], "already_published")
        candidates = result(story(), story(url="https://mirror.example/story"))
        self.assertEqual(deliver(reopened, self.threads, lambda _used: candidates, NOW + timedelta(days=20), write=select_draft)["status"], "no_story")
        collect.assert_called_once()
        self.threads.publish.assert_called_once_with("22")

    def test_one_daily_post_contains_six_distinct_headlines_and_tracks_each_story(self):
        lead = story("Open model inference benchmark", "https://example.com/lead")
        alternate = story("Open model inference benchmark released", "https://mirror.example/lead")
        other_stories = [story(f"研究消息 {index}", f"https://example.com/story-{index}") for index in range(1, 7)]
        collect = Mock(return_value=result(lead, alternate, *other_stories))

        published = deliver(self.journal, self.threads, collect, NOW, write=select_draft)

        selected = [lead, *other_stories[:5]]
        expected_text = "\n".join([f"{DAY} | 每日 AI 摘要", "", *(f"- {item['title']}" for item in selected)])
        self.assertEqual(published["status"], "published")
        self.assertEqual(self.journal.read()[0][DAY]["source_urls"], [item["url"] for item in selected])
        self.threads.create.assert_called_once_with(expected_text, topic_tag="AI Threads")
        self.threads.publish.assert_called_once_with("22")

        next_day = Mock(return_value=result(alternate, *other_stories[:5]))
        skipped = deliver(self.journal, self.threads, next_day, NOW + timedelta(days=1), write=select_draft)
        self.assertEqual(skipped["status"], "no_story")
        self.threads.publish.assert_called_once_with("22")

    def test_waits_for_processing_container_before_publishing(self):
        statuses = iter(("IN_PROGRESS", "FINISHED"))

        def status(container_id):
            self.assertEqual(container_id, "22")
            self.assertEqual(self.journal.read()[0][DAY]["status"], "ready")
            self.threads.publish.assert_not_called()
            return next(statuses)

        self.threads.status.side_effect = status
        post = deliver(self.journal, self.threads, Mock(return_value=result(story())), NOW, write=select_draft)

        self.assertEqual(post["status"], "published")
        self.assertEqual(self.sleep.call_args_list, [call(30), call(60)])
        self.threads.publish.assert_called_once_with("22")

    def test_daily_journal_uses_the_post_timestamp_after_success(self):
        self.threads.publication_time = Mock(return_value="2026-11-19T17:09:00+00:00")
        deliver(self.journal, self.threads, lambda _: result(story()), NOW, write=select_draft)
        self.assertEqual(self.journal.read()[0][DAY]["published_at"], "2026-11-19T17:09:00+00:00")
        self.threads.publication_time.assert_called_once_with("33")

    def test_unavailable_post_timestamp_does_not_retry_publication(self):
        self.threads.publication_time = Mock(side_effect=ThreadsError("Timestamp unavailable"))
        run = lambda: deliver(self.journal, self.threads, lambda _: result(story()), NOW, write=select_draft)
        self.assertEqual(run()["status"], "published")
        self.assertIsNone(self.journal.read()[0][DAY]["published_at"])
        self.assertEqual(run()["status"], "already_published")
        self.threads.publish.assert_called_once_with("22")

    def test_truncated_timestamp_response_keeps_confirmed_post(self):
        client = Threads("fixture-token", "11")
        self.threads.publication_time.side_effect = client.publication_time
        for recover in (False, True):
            with self.subTest(recover=recover):
                self.journal = LocalJournal(self.path, f"fixture-{recover}")
                self.threads.publish.reset_mock(side_effect=True)
                self.threads.status.return_value = "FINISHED"
                run = lambda: deliver(self.journal, self.threads, lambda _: result(story()), NOW, write=select_draft)
                if recover:
                    self.threads.publish.side_effect = ThreadsError("Disconnected after POST")
                    with self.assertRaisesRegex(ThreadsError, "Disconnected"):
                        run()
                    self.threads.status.return_value = "PUBLISHED"
                    self.threads.find_post.return_value = "33"

                def truncated_read(*_args, **_kwargs):
                    saved = self.journal.read()[0][DAY]
                    self.assertEqual((saved["status"], saved["post_id"]), ("published", "33"))
                    raise IncompleteRead(b'{"timestamp":', 20)

                with patch.object(client.opener, "open", side_effect=truncated_read):
                    self.assertEqual(run()["status"], "reconciled" if recover else "published")
                    self.assertIsNone(self.journal.read()[0][DAY]["published_at"])
                    self.assertEqual(run()["status"], "already_published")
                self.threads.publish.assert_called_once_with("22")

    def test_known_timestamp_preserves_concurrent_journal_updates(self):
        def after_confirmation(_post_id):
            posts, revision = self.journal.read()
            self.assertEqual(posts[DAY]["status"], "published")
            self.assertTrue(self.journal.write({**posts, "2026-11-21": {"status": "claimed"}}, revision))
            return "2026-11-19T17:09:00+00:00"

        self.threads.publication_time.side_effect = after_confirmation
        delivered = deliver(self.journal, self.threads, lambda _: result(story()), NOW, write=select_draft)
        self.assertEqual(delivered["post_id"], "33")
        self.assertEqual(self.journal.read()[0][DAY]["published_at"], "2026-11-19T17:09:00+00:00")
        self.assertEqual(self.journal.read()[0]["2026-11-21"]["status"], "claimed")

    def test_card_digest_creates_children_in_order_and_publishes_only_the_carousel(self):
        lead = story("模型動態", "https://example.com/model")
        other = story("資料平台", "https://example.org/platform")
        write = lambda data, used, *, day: select_draft(data, used, day=day, include_cards=True)
        media = Mock()
        urls = ("https://cards.example/01.png", "https://cards.example/02.png")
        media.upload.return_value = urls
        self.threads.create_image.side_effect = ("54", "13")
        self.threads.create_carousel.return_value = "22"
        with patch("feedroom.publishing.render_cards", return_value=(Path("01.png"), Path("02.png"))) as render:
            result_ = deliver(self.journal, self.threads, lambda _: result(lead, other), NOW, write=write, media=media)

        self.assertEqual(result_["status"], "published")
        self.assertEqual([card.headline for card in render.call_args.args[0]], [lead["title"], other["title"]])
        media.upload.assert_called_once_with(DAY, (Path("01.png"), Path("02.png")))
        self.assertEqual(self.threads.create_image.call_args_list, [
            call(urls[0], alt_text=f"{lead['title']}\nSource", carousel_item=True),
            call(urls[1], alt_text=f"{other['title']}\nSource", carousel_item=True),
        ])
        self.threads.create_carousel.assert_called_once_with(
            f"{DAY} | 每日 AI 摘要\n\n- {lead['title']}\n- {other['title']}", ("54", "13"), topic_tag="AI Threads",
        )
        self.threads.create.assert_not_called()
        self.threads.publish.assert_called_once_with("22")
        self.assertNotIn(urls[0], json.dumps(self.journal.read()[0]))

    def test_single_card_post_resumes_its_image_container_while_processing(self):
        collect = Mock(return_value=result(story("模型動態")))
        media = Mock()
        media.upload.return_value = ("https://cards.example/01.png",)
        self.threads.create_image.return_value = "22"
        self.threads.status.return_value = "IN_PROGRESS"
        with patch("feedroom.publishing.render_cards", return_value=(Path("01.png"),)):
            with self.assertRaisesRegex(ThreadsError, "not ready"):
                deliver(self.journal, self.threads, collect, NOW,
                        write=lambda data, used, *, day: select_draft(data, used, day=day, include_cards=True),
                        media=media)
        self.assertEqual(self.journal.read()[0][DAY]["status"], "ready")
        self.threads.create_image.assert_called_once_with(
            "https://cards.example/01.png", alt_text="模型動態\nSource",
            text=f"{DAY} | 每日 AI 摘要\n\n- 模型動態", topic_tag="AI Threads",
        )
        self.threads.create.assert_not_called()
        self.threads.publish.assert_not_called()
        self.threads.status.return_value = "FINISHED"
        with self.assertRaisesRegex(ThreadsError, "resume|Resume"):
            deliver(self.journal, self.threads, collect, NOW, write=select_draft)
        self.threads.publish.assert_not_called()
        self.assertEqual(deliver(self.journal, self.threads, collect, NOW, write=select_draft, media=media)["status"],
                         "published")
        self.threads.publish.assert_called_once_with("22")
        self.threads.create_image.assert_called_once()

    def test_carousel_retry_reuses_confirmed_image_children(self):
        first = story("模型動態", "https://example.com/model")
        second = story("資料平台", "https://example.org/platform")
        collect = Mock(return_value=result(first, second))
        write = lambda data, used, *, day: select_draft(data, used, day=day, include_cards=True)
        media = Mock()
        urls = ("https://cards.example/01.png", "https://cards.example/02.png")
        media.upload.return_value = urls
        self.threads.create_image.side_effect = ("54", ThreadsError("Second image unavailable"), "13")
        self.threads.create_carousel.return_value = "22"

        with patch("feedroom.publishing.render_cards", return_value=(Path("01.png"), Path("02.png"))):
            with self.assertRaisesRegex(ThreadsError, "Second image unavailable"):
                deliver(self.journal, self.threads, collect, NOW, write=write, media=media)
            self.assertEqual(self.journal.read()[0][DAY]["card_children"], ["54"])
            self.threads.publish.assert_not_called()
            published = deliver(self.journal, self.threads, collect, NOW, write=write, media=media)

        self.assertEqual(published["status"], "published")
        self.assertEqual([request.args[0] for request in self.threads.create_image.call_args_list], [urls[0], urls[1], urls[1]])
        self.threads.create_carousel.assert_called_once_with(
            f"{DAY} | 每日 AI 摘要\n\n- {first['title']}\n- {second['title']}", ("54", "13"), topic_tag="AI Threads",
        )
        self.threads.publish.assert_called_once_with("22")

    def test_cli_card_publish_uses_the_separate_media_store_and_writes_card_drafts(self):
        output = io.StringIO()
        media = Mock()
        with (
            patch.dict("os.environ", {"THREADS_ACCESS_TOKEN": "synthetic", "THREADS_ACCOUNT_ID": "11"}, clear=True),
            patch("feedroom.cli.Threads", return_value=self.threads),
            patch("feedroom.cli.open_journal", return_value=self.journal),
            patch("feedroom.cli.open_media", return_value=media),
            patch("feedroom.cli.write_draft", side_effect=select_draft),
            patch("feedroom.cli.deliver", return_value={"status": "no_story"}) as run,
            redirect_stdout(output),
        ):
            self.assertEqual(main(["publish", "--with-cards"]), 0)
            draft = run.call_args.kwargs["write"](result(story("模型動態")), set(), day=DAY)
        self.assertIs(run.call_args.kwargs["media"], media)
        self.assertEqual(draft.cards[0].headline, "模型動態")

    def test_retry_checks_a_container_that_was_still_processing(self):
        collect = Mock(return_value=result(story()))
        self.threads.status.return_value = "IN_PROGRESS"

        with self.assertRaisesRegex(ThreadsError, "not ready"):
            deliver(self.journal, self.threads, collect, NOW, write=select_draft)

        self.assertEqual(self.journal.read()[0][DAY]["status"], "ready")
        self.assertEqual(self.threads.status.call_count, 5)
        self.threads.publish.assert_not_called()

        self.threads.status.return_value = "FINISHED"
        post = deliver(self.journal, self.threads, collect, NOW, write=select_draft)
        self.assertEqual(post["status"], "published")
        self.threads.create.assert_called_once()
        self.threads.publish.assert_called_once_with("22")
        collect.assert_called_once()

    def test_publish_backfills_the_reading_shortlist_from_account_history(self):
        papers = [
            candidate(DAILY_PAPERS, f"AI research paper {index}", f"https://arxiv.org/abs/2611.{10000 + index}",
                      NOW.isoformat(), "A source summary.", 8, section="reading", upvotes=200 - index)
            for index in range(9)
        ]
        posts = {
            (NOW.date() - timedelta(days=index)).isoformat(): {
                "status": "published", "candidate_id": paper["id"], "title_id": paper["title_id"],
            }
            for index, paper in enumerate(papers[:-1])
        }
        self.assertTrue(self.journal.write(posts, None))
        output = io.StringIO()
        with (
            patch.dict("os.environ", {"THREADS_ACCESS_TOKEN": "synthetic", "THREADS_ACCOUNT_ID": "11",
                                      "FEEDROOM_STATE_DB": str(self.path)}, clear=True),
            patch("feedroom.cli.datetime") as clock,
            patch("feedroom.cli.Threads", return_value=self.threads),
            patch("feedroom.cli.open_journal", return_value=self.journal),
            patch("feedroom.cli.write_draft", side_effect=select_draft),
            patch.multiple("feedroom.collector", FEEDS=(), GITHUB_RELEASES=()),
            patch("feedroom.collector.tldr_entries", return_value=[]),
            patch("feedroom.collector.hn_entries", return_value=[]),
            patch("feedroom.collector.paper_candidates", return_value=papers),
            patch("feedroom.collector.dair_entries", return_value=[]),
            redirect_stdout(output),
        ):
            clock.now.return_value = NOW
            self.assertEqual(main(["publish"]), 0)

        self.assertEqual(json.loads(output.getvalue())["status"], "published")
        self.assertEqual(self.journal.read()[0][DAY]["candidate_id"], papers[-1]["id"])

    def test_ambiguous_publish_reads_existing_container_and_never_resends(self):
        original = story()
        collect = Mock(return_value=result(original))
        self.threads.publish.side_effect = ThreadsError("Disconnected after POST")
        with self.assertRaisesRegex(ThreadsError, "Disconnected"):
            deliver(self.journal, self.threads, collect, NOW, write=select_draft)

        self.threads.status.return_value = "FINISHED"
        with self.assertRaisesRegex(ThreadsError, "unresolved"):
            deliver(self.journal, self.threads, collect, NOW + timedelta(days=1), write=select_draft)
        self.threads.status.return_value = "PUBLISHED"
        self.threads.find_post.return_value = "33"
        self.threads.publication_time = Mock(return_value="2026-11-19T17:02:00+00:00")
        reconciled = deliver(self.journal, self.threads, collect, NOW + timedelta(days=1), write=select_draft)

        self.assertEqual(reconciled, {"status": "reconciled", "day": DAY, "post_id": "33"})
        self.threads.status.assert_called_with("22")
        self.threads.find_post.assert_called_once_with(
            f"{DAY} | 每日 AI 摘要\n\n- {original['title']}", str(int(NOW.timestamp())), link_attachment=None,
        )
        self.threads.publish.assert_called_once_with("22")
        (posts, _) = self.journal.read()
        self.assertEqual(posts[DAY]["post_id"], "33")
        self.assertEqual(posts[DAY]["published_at"], "2026-11-19T17:02:00+00:00")
        collect.assert_called_once()

    def test_reconciles_a_legacy_journal_entry_with_an_inline_source(self):
        text = "模型研究。\n\n原文：https://example.com/story"
        prepared_at = str(int(NOW.timestamp()))
        self.assertTrue(self.journal.write({DAY: {
            "status": "publishing", "container_id": "22", "text": text, "prepared_at": prepared_at,
        }}, None))
        self.threads.status.return_value = "PUBLISHED"
        self.threads.find_post.return_value = "33"

        reconciled = deliver(self.journal, self.threads, Mock(), NOW, write=select_draft)

        self.assertEqual(reconciled["status"], "reconciled")
        self.threads.find_post.assert_called_once_with(text, prepared_at, link_attachment=None)
        self.threads.publish.assert_not_called()

    def test_reconciles_a_legacy_journal_entry_with_a_link_attachment(self):
        text = f"{DAY}\n• 模型研究"
        url = "https://example.com/story"
        prepared_at = str(int(NOW.timestamp()))
        self.assertTrue(self.journal.write({DAY: {
            "status": "publishing", "container_id": "22", "text": text, "prepared_at": prepared_at,
            "source_url": url,
        }}, None))
        self.threads.status.return_value = "PUBLISHED"
        self.threads.find_post.return_value = "33"

        reconciled = deliver(self.journal, self.threads, Mock(), NOW, write=select_draft)

        self.assertEqual(reconciled["status"], "reconciled")
        self.threads.find_post.assert_called_once_with(text, prepared_at, link_attachment=url)
        self.threads.publish.assert_not_called()

    def test_generated_story_keeps_its_sources_and_publishes_with_the_topic(self):
        original = story()
        alternate = story(url="https://mirror.example/story")
        text = f"{DAY}\n• 模型研究"
        created = Draft(original["id"], original["title_id"], text, (alternate["id"],), made_with_ai=True,
                        source_url=original["url"], source_urls=(original["url"],))
        deliver(self.journal, self.threads, lambda _used: result(original), NOW, write=Mock(return_value=created))
        saved = self.journal.read()[0][DAY]
        self.assertEqual(saved["source_urls"], [original["url"]])
        self.assertTrue(saved["made_with_ai"])
        seen = Mock(return_value=None)
        collect = Mock(return_value=result(alternate))
        deliver(self.journal, self.threads, collect, NOW + timedelta(days=1), write=seen)
        self.assertIn(alternate["id"], collect.call_args.args[0])
        self.assertIn(alternate["id"], seen.call_args.args[1])
        self.threads.create.assert_called_once_with(text, topic_tag="AI Threads")

    def test_concurrent_runs_can_only_publish_from_one_saved_container(self):
        ready = Barrier(2, timeout=3)

        def create(text, *, topic_tag):
            return str(20 + ready.wait())

        self.threads.create.side_effect = create

        def run():
            try:
                return deliver(LocalJournal(self.path, "11"), self.threads, lambda _used: result(story()), NOW, write=select_draft)["status"]
            except ThreadsError as error:
                self.assertIn("unresolved", str(error))
                return "unresolved"

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = [pool.submit(run) for _ in range(2)]
            self.assertIn("published", [first.result(), second.result()])

        posts, _ = self.journal.read()
        self.assertEqual(posts[DAY]["status"], "published")
        self.threads.publish.assert_called_once_with(posts[DAY]["container_id"])

    def test_draft_retains_source_and_skips_thin_or_oversize_stories(self):
        reading = story("閱讀一篇研究", "https://example.com/paper", section="reading")
        items = {**result(reading, story(summary="  "), story("🦀" * 200)), "collected_at": NOW.isoformat()}
        draft = select_draft(items, set())
        self.assertEqual(draft.text, f"{DAY} | 每日 AI 摘要\n\n- 閱讀一篇研究")
        self.assertEqual(draft.source_url, reading["url"])

    def test_preview_skips_a_title_that_would_exceed_the_post_limit(self):
        stories = [
            story(f"研究題目{label}" + "文" * 95, f"https://example.com/{index}")
            for index, label in enumerate("甲乙丙丁戊")
        ]
        short = story("短篇研究", "https://example.com/short")
        items = {**result(*stories, short), "collected_at": NOW.isoformat()}

        draft = select_draft(items, set())

        self.assertEqual(draft.source_urls, tuple(item["url"] for item in [*stories[:4], short]))
        self.assertEqual(len(draft.text.splitlines()), 7)
        self.assertLessEqual(len(draft.text), 500)

    def test_preview_uses_no_credentials_or_journal_and_reports_collection_errors(self):
        output = io.StringIO()
        with patch.dict("os.environ", {}, clear=True), patch("feedroom.cli.open_journal") as journal:
            with patch("feedroom.cli.collect_from_args", return_value=result(errors=[{"source": "Feed", "error": "timeout"}])), redirect_stdout(output):
                self.assertEqual(main(["preview"]), 1)
            journal.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["status"], "collection_incomplete")

    def test_account_mismatch_stops_before_opening_publish_state(self):
        with patch.dict("os.environ", {"THREADS_ACCESS_TOKEN": "synthetic", "THREADS_ACCOUNT_ID": "11"}, clear=True):
            with patch.object(Threads, "request", return_value={"id": "12"}) as request, patch("feedroom.cli.open_journal") as journal, redirect_stderr(io.StringIO()):
                self.assertEqual(main(["publish"]), 1)
        request.assert_called_once_with("me", {"fields": "id"})
        journal.assert_not_called()

    def test_credentials_stay_out_of_request_url_and_errors(self):
        threads = Threads("synthetic", "11")
        threads.opener = Mock()
        threads.opener.open.return_value = io.BytesIO(b'{"id":"22"}')
        self.assertEqual(threads.create("新聞", topic_tag="AI Threads"), "22")
        request = threads.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://graph.threads.com/v1.0/11/threads")
        self.assertEqual(request.get_header("Authorization"), "Bearer synthetic")
        self.assertIn(b"text=", request.data)
        self.assertNotIn(b"auto_publish_text", request.data)
        threads.opener.open.side_effect = OSError("synthetic")
        with self.assertRaises(ThreadsError) as caught:
            threads.publish("22")
        self.assertNotIn("synthetic", str(caught.exception))

    def _paper_draft(self, item):
        text = f"{DAY} | 今日讀一篇\n\n{item['title']}\n研究探討推論延遲。"
        return Draft(item["id"], item["title_id"], text, (), made_with_ai=True,
                     source_url=item["url"], source_urls=(item["url"],))

    def test_paper_publish_replies_with_the_source_url(self):
        item = story("Efficient inference", "https://arxiv.org/abs/2611.00001")
        draft = self._paper_draft(item)
        self.threads.create_reply.return_value = "23"
        self.threads.publish.side_effect = ["33", "34"]

        published = deliver(self.journal, self.threads, lambda _used: result(item), NOW,
                            write=lambda *_args, **_kwargs: draft, slot="paper")

        self.assertEqual(published, {"status": "published", "day": DAY, "post_id": "33", "collection_errors": []})
        saved = self.journal.read()[0][f"{DAY}:paper"]
        self.assertEqual(saved["reply_post_id"], "34")
        self.threads.create.assert_called_once_with(draft.text, topic_tag="AI Threads")
        self.threads.create_reply.assert_called_once_with(item["url"], reply_to_id="33")
        self.assertEqual(self.threads.publish.call_args_list, [call("22"), call("23")])

    def test_paper_reply_resumes_after_the_root_is_published(self):
        item = story("Efficient inference", "https://arxiv.org/abs/2611.00001")
        draft = self._paper_draft(item)
        self.threads.create_reply.side_effect = [ThreadsError("Disconnected before reply"), "23"]
        self.threads.publish.side_effect = ["33", "34"]
        write = lambda *_args, **_kwargs: draft

        with self.assertRaisesRegex(ThreadsError, "Disconnected before reply"):
            deliver(self.journal, self.threads, lambda _used: result(item), NOW, write=write, slot="paper")
        saved = self.journal.read()[0][f"{DAY}:paper"]
        self.assertEqual((saved["status"], saved["post_id"]), ("reply_pending", "33"))

        resumed = deliver(self.journal, self.threads, lambda _used: result(item), NOW, write=write, slot="paper")

        self.assertEqual(resumed["post_id"], "33")
        self.assertEqual(self.journal.read()[0][f"{DAY}:paper"]["reply_post_id"], "34")
        self.threads.create.assert_called_once()

    def test_failed_reply_container_does_not_repost_the_root(self):
        item = story("Efficient inference", "https://arxiv.org/abs/2611.00001")
        draft = self._paper_draft(item)
        self.threads.create_reply.return_value = "23"
        self.threads.status.side_effect = ["FINISHED", "ERROR"]
        write = lambda *_args, **_kwargs: draft

        with self.assertRaisesRegex(ThreadsError, "ended in ERROR"):
            deliver(self.journal, self.threads, lambda _used: result(item), NOW, write=write, slot="paper")
        saved = self.journal.read()[0][f"{DAY}:paper"]
        self.assertEqual((saved["status"], saved["post_id"]), ("failed", "33"))

        with self.assertRaisesRegex(ThreadsError, "marked failed"):
            deliver(self.journal, self.threads, lambda _used: result(item), NOW, write=write, slot="paper")
        self.threads.create.assert_called_once()
        self.threads.publish.assert_called_once_with("22")
        seen = used_story_keys(self.journal.read()[0], "2026-11-21")
        self.assertIn(item["id"], seen)
        self.assertIn(item["title_id"], seen)
        self.assertIn(arxiv_story_key(item["url"]), seen)

    def test_failed_reply_keeps_a_published_root_seen_and_skips_unpublished_failures(self):
        item = story("Efficient inference", "https://arxiv.org/abs/2611.00001")
        unpublished = story("Other paper", "https://arxiv.org/abs/2611.00002")
        self.assertTrue(self.journal.write({
            f"{DAY}:paper": {
                "status": "reply_publishing", "post_id": "33", "reply_container_id": "23",
                "source_url": item["url"], "candidate_id": item["id"], "title_id": item["title_id"],
                "text": "paper", "prepared_at": "1",
            },
            "2026-11-19": {
                "status": "failed", "candidate_id": unpublished["id"], "title_id": unpublished["title_id"],
                "source_url": unpublished["url"],
            },
        }, None))
        self.threads.status.return_value = "ERROR"

        with self.assertRaisesRegex(ThreadsError, "ended in ERROR"):
            deliver(self.journal, self.threads, lambda _used: result(item), NOW, write=lambda *_args, **_kwargs: None,
                    slot="paper")

        saved = self.journal.read()[0][f"{DAY}:paper"]
        self.assertEqual((saved["status"], saved["post_id"]), ("failed", "33"))
        self.threads.publish.assert_not_called()
        self.threads.create.assert_not_called()
        seen = used_story_keys(self.journal.read()[0], "2026-11-21")
        self.assertIn(item["id"], seen)
        self.assertIn(arxiv_story_key(item["url"]), seen)
        self.assertNotIn(unpublished["id"], seen)
        self.assertNotIn(arxiv_story_key(unpublished["url"]), seen)

    def test_lost_reply_publish_is_recovered_without_a_second_root(self):
        item = story("Efficient inference", "https://arxiv.org/abs/2611.00001")
        draft = self._paper_draft(item)
        self.threads.create_reply.return_value = "23"
        self.threads.publish.side_effect = ["33", ThreadsError("Disconnected after POST")]
        write = lambda *_args, **_kwargs: draft

        with self.assertRaisesRegex(ThreadsError, "Disconnected"):
            deliver(self.journal, self.threads, lambda _used: result(item), NOW, write=write, slot="paper")
        self.assertEqual(self.journal.read()[0][f"{DAY}:paper"]["status"], "reply_publishing")

        self.threads.status.return_value = "FINISHED"
        with self.assertRaisesRegex(ThreadsError, "unresolved"):
            deliver(self.journal, self.threads, lambda _used: result(item), NOW, write=write, slot="paper")
        self.assertEqual(self.threads.publish.call_count, 2)

        self.threads.status.return_value = "PUBLISHED"
        self.threads.find_reply.return_value = "34"
        recovered = deliver(self.journal, self.threads, lambda _used: result(item), NOW, write=write, slot="paper")

        self.assertEqual(recovered["status"], "reconciled")
        self.assertEqual(recovered["post_id"], "33")
        self.assertEqual(self.journal.read()[0][f"{DAY}:paper"]["reply_post_id"], "34")
        self.threads.create.assert_called_once()
        self.threads.find_reply.assert_called_once_with("33", item["url"])

    def test_daily_publish_is_not_blocked_by_an_unfinished_paper_reply(self):
        url = "https://arxiv.org/abs/2611.00001"
        self.assertTrue(self.journal.write({f"{DAY}:paper": {
            "status": "reply_pending", "post_id": "90", "text": "paper", "source_url": url,
            "candidate_id": "paper-id", "prepared_at": "1",
        }}, None))

        published = deliver(self.journal, self.threads, lambda _used: result(story()), NOW, write=select_draft)

        self.assertEqual(published["status"], "published")
        self.threads.create_reply.assert_not_called()
        self.assertEqual(self.journal.read()[0][f"{DAY}:paper"]["status"], "reply_pending")

    def test_morning_run_keeps_a_published_paper_root_ready_for_its_reply(self):
        url = "https://arxiv.org/abs/2611.00001"
        text = f"{DAY} | 今日讀一篇\n\nTitle\n介紹。"
        self.assertTrue(self.journal.write({f"{DAY}:paper": {
            "status": "publishing", "container_id": "22", "text": text, "prepared_at": "1",
            "source_url": url, "candidate_id": "paper",
        }}, None))
        self.threads.status.side_effect = ["PUBLISHED", "FINISHED"]
        self.threads.find_post.return_value = "33"
        self.threads.publish.return_value = "44"

        published = deliver(self.journal, self.threads, lambda _used: result(story()), NOW, write=select_draft)

        self.assertEqual(published["post_id"], "44")
        paper = self.journal.read()[0][f"{DAY}:paper"]
        self.assertEqual((paper["status"], paper["post_id"]), ("reply_pending", "33"))
        self.threads.create_reply.assert_not_called()
