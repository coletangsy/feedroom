from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from functools import partial
from http.client import IncompleteRead
import importlib.util
import io
import json
import subprocess
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import Mock, call, patch

from feedroom.briefing import Card, CardDraft, Draft, select_draft
from feedroom.cli import main
from feedroom.collector import DAILY_PAPERS, candidate
from feedroom.evidence import arxiv_story_key
from feedroom.journal import LocalJournal
from feedroom.media import R2Media
from feedroom.publishing import deliver, used_story_keys
from feedroom.threads import Threads, ThreadsError
from cli_support import cli_json

NOW = datetime(2026, 11, 19, 17, tzinfo=UTC)
DAY = "2026-11-20"


def story(title="AI model research", url="https://example.com/story", summary="Source summary", section="latest"):
    return candidate("Source", title, url, NOW.isoformat(), summary, 8, section=section)


def result(*stories, errors=()):
    return {"candidates": list(stories), "collection_errors": list(errors)}


def legacy_card_draft(collected, _used, *, day=None):
    """Build the pre-issue-66 multi-card shape for recovery regressions."""

    stories = collected["candidates"]
    if not stories:
        return None
    day = day or DAY
    cards = tuple(
        Card(
            story["title"], None, story["source"],
            story.get("published_at", "")[:10] or None, story["url"],
        )
        for story in stories
    )
    text = "\n".join([f"{day} | 每日 AI 摘要", "", *(f"- {card.headline}" for card in cards)])
    return CardDraft(
        stories[0]["id"], stories[0]["title_id"], text,
        tuple(story["id"] for story in stories[1:]),
        source_url=stories[0]["url"], source_urls=tuple(story["url"] for story in stories),
        cards=cards,
    )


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

    def _deliver(self, collect=None, now=NOW, *, write=select_draft, **options):
        collect = collect or (lambda _used: result(story()))
        return deliver(self.journal, self.threads, collect, now, write=write, **options)

    def _paper_run(self, item):
        return self._deliver(lambda _used: result(item), write=Mock(return_value=self._paper_draft(item)), slot="paper")

    def _card_batch(self, image_ids=("54", "13")):
        lead = story("模型動態", "https://example.com/model")
        other = story("資料平台", "https://example.org/platform")
        media = Mock()
        urls = ("https://cards.example/01.png", "https://cards.example/02.png")
        media.upload.return_value = urls
        self.threads.create_image.side_effect = image_ids
        return lead, other, media, urls, legacy_card_draft

    def _save_posts(self, posts):
        self.assertTrue(self.journal.write(posts, None))

    @staticmethod
    def _paper_post(status, **fields):
        return {**dict(status=status, text="paper", prepared_at="1",
                       source_url="https://arxiv.org/abs/2611.00001", candidate_id="paper"), **fields}

    def test_repeated_run_reuses_post_and_history_has_no_14_day_expiry(self):
        original = story()
        collect = Mock(return_value={**result(original), "collected_at": "2026-11-19T10:00:00Z"})
        post = self._deliver(collect)
        self.assertEqual(post, {"status": "published", "day": DAY, "post_id": "33", "collection_errors": []})
        self.threads.create.assert_called_once_with(original["title"], topic_tag="AI Threads")

        self.journal = LocalJournal(self.path, "11")
        self.assertEqual(self._deliver(collect)["status"], "already_published")
        candidates = result(story(), story(url="https://mirror.example/story"))
        self.assertEqual(self._deliver(lambda _used: candidates, NOW + timedelta(days=20))["status"], "no_story")
        collect.assert_called_once()
        self.threads.publish.assert_called_once_with("22")

    def test_one_daily_post_uses_one_story_and_leaves_other_stories_available(self):
        lead = story("Open model inference benchmark", "https://example.com/lead")
        alternate = story("Open model inference benchmark released", "https://mirror.example/lead")
        other_stories = [story(f"研究消息 {index}", f"https://example.com/story-{index}") for index in range(1, 7)]
        collect = Mock(return_value=result(lead, alternate, *other_stories))

        published = self._deliver(collect)

        expected_text = lead["title"]
        self.assertEqual(published["status"], "published")
        self.assertEqual(self.journal.read()[0][DAY]["source_urls"], [lead["url"]])
        self.threads.create.assert_called_once_with(expected_text, topic_tag="AI Threads")
        self.threads.publish.assert_called_once_with("22")

        next_day = Mock(return_value=result(alternate, *other_stories[:5]))
        self.threads.create.reset_mock()
        self.threads.publish.reset_mock()
        published_next = self._deliver(next_day, NOW + timedelta(days=1))
        self.assertEqual(published_next["status"], "published")
        self.assertEqual(self.journal.read()[0]["2026-11-21"]["candidate_id"], other_stories[0]["id"])
        self.threads.create.assert_called_once_with(other_stories[0]["title"], topic_tag="AI Threads")
        self.threads.publish.assert_called_once_with("22")

    def test_waits_for_processing_container_before_publishing(self):
        statuses = iter(("IN_PROGRESS", "FINISHED"))

        def status(container_id):
            self.assertEqual(container_id, "22")
            self.assertEqual(self.journal.read()[0][DAY]["status"], "ready")
            self.threads.publish.assert_not_called()
            return next(statuses)

        self.threads.status.side_effect = status
        post = self._deliver()

        self.assertEqual(post["status"], "published")
        self.assertEqual(self.sleep.call_args_list, [call(30), call(60)])
        self.threads.publish.assert_called_once_with("22")

    def test_daily_journal_uses_the_post_timestamp_after_success(self):
        self.threads.publication_time = Mock(return_value="2026-11-19T17:09:00+00:00")
        self._deliver()
        self.assertEqual(self.journal.read()[0][DAY]["published_at"], "2026-11-19T17:09:00+00:00")
        self.threads.publication_time.assert_called_once_with("33")

    def test_unavailable_post_timestamp_does_not_retry_publication(self):
        self.threads.publication_time = Mock(side_effect=ThreadsError("Timestamp unavailable"))
        self.assertEqual(self._deliver()["status"], "published")
        self.assertIsNone(self.journal.read()[0][DAY]["published_at"])
        self.assertEqual(self._deliver()["status"], "already_published")
        self.threads.publish.assert_called_once_with("22")

    def test_truncated_timestamp_response_keeps_confirmed_post(self):
        client = Threads("fixture-token", "11")
        self.threads.publication_time.side_effect = client.publication_time
        for recover in (False, True):
            with self.subTest(recover=recover):
                self.journal = LocalJournal(self.path, f"fixture-{recover}")
                self.threads.publish.reset_mock(side_effect=True)
                self.threads.status.return_value = "FINISHED"
                if recover:
                    self.threads.publish.side_effect = ThreadsError("Disconnected after POST")
                    with self.assertRaisesRegex(ThreadsError, "Disconnected"):
                        self._deliver()
                    self.threads.status.return_value = "PUBLISHED"
                    self.threads.find_post.return_value = "33"

                def truncated_read(*_args, **_kwargs):
                    saved = self.journal.read()[0][DAY]
                    self.assertEqual((saved["status"], saved["post_id"]), ("published", "33"))
                    raise IncompleteRead(b'{"timestamp":', 20)

                with patch.object(client.opener, "open", side_effect=truncated_read):
                    self.assertEqual(self._deliver()["status"], "reconciled" if recover else "published")
                    self.assertIsNone(self.journal.read()[0][DAY]["published_at"])
                    self.assertEqual(self._deliver()["status"], "already_published")
                self.threads.publish.assert_called_once_with("22")

    def test_known_timestamp_preserves_concurrent_journal_updates(self):
        def after_confirmation(_post_id):
            posts, revision = self.journal.read()
            self.assertEqual(posts[DAY]["status"], "published")
            self.assertTrue(self.journal.write({**posts, "2026-11-21": {"status": "claimed"}}, revision))
            return "2026-11-19T17:09:00+00:00"

        self.threads.publication_time.side_effect = after_confirmation
        delivered = self._deliver()
        self.assertEqual(delivered["post_id"], "33")
        self.assertEqual(self.journal.read()[0][DAY]["published_at"], "2026-11-19T17:09:00+00:00")
        self.assertEqual(self.journal.read()[0]["2026-11-21"]["status"], "claimed")

    def test_card_digest_creates_children_in_order_and_publishes_only_the_carousel(self):
        lead, other, media, urls, write = self._card_batch()
        self.threads.create_carousel.return_value = "22"
        with patch("feedroom.publishing.render_cards", return_value=(Path("01.png"), Path("02.png"))) as render:
            result_ = self._deliver(lambda _: result(lead, other), write=write, media=media)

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
                self._deliver(collect, write=partial(select_draft, include_cards=True), media=media)
        self.assertEqual(self.journal.read()[0][DAY]["status"], "ready")
        self.threads.create_image.assert_called_once_with(
            "https://cards.example/01.png", alt_text="模型動態\nSource",
            text="模型動態", topic_tag="AI Threads",
        )
        self.threads.create.assert_not_called()
        self.threads.publish.assert_not_called()
        self.threads.status.return_value = "FINISHED"
        with self.assertRaisesRegex(ThreadsError, "resume|Resume"):
            self._deliver(collect)
        self.threads.publish.assert_not_called()
        self.assertEqual(self._deliver(collect, media=media)["status"], "published")
        self.threads.publish.assert_called_once_with("22")
        self.threads.create_image.assert_called_once()

    @unittest.skipUnless(which("pango-view") and importlib.util.find_spec("PIL"),
                         "Pango and Pillow are required to render cards")
    def test_deliver_sends_rendered_pngs_to_r2_and_threads(self):
        lead = story("香港研究團隊公開新模型 🤖", "https://example.com/model", "團隊公佈新版工具。")
        other = story("資料平台改善向量檢索", "https://example.org/platform", "用戶可以自行託管。")
        s3 = Mock()
        urls = ("https://cards.example/01.png", "https://cards.example/02.png")
        s3.generate_presigned_url.side_effect = urls
        self.threads.create_image.side_effect = ("54", "13")
        self.threads.create_carousel.return_value = "22"

        with patch("feedroom.card_render.run", wraps=subprocess.run) as render_text:
            published = self._deliver(lambda _: result(lead, other), write=legacy_card_draft,
                                      media=R2Media(s3, "cards"))
        self.assertEqual(sum("--text=每日 AI 摘要" in req.args[0] for req in render_text.call_args_list), 2)

        self.assertEqual(published["status"], "published")
        writes = [request.kwargs for request in s3.put_object.call_args_list]
        self.assertEqual(len(writes), 2)
        for index, request in enumerate(writes, 1):
            self.assertTrue(request["Key"].startswith(f"threads/{DAY}/{index:02d}-"))
            self.assertEqual(request["ContentType"], "image/png")
        self.assertEqual([request.args[0] for request in self.threads.create_image.call_args_list], list(urls))
        self.threads.publish.assert_called_once_with("22")

    def test_saved_single_roundup_uses_legacy_layout(self):
        lead, _, media, urls, write = self._card_batch(("54",))
        media.upload.return_value = urls[:1]
        with patch("feedroom.publishing.render_cards", return_value=(Path("01.png"),)) as render:
            self._deliver(lambda _: result(lead), write=write, media=media)
        self.assertTrue(render.call_args.kwargs["legacy_daily"])
        self.threads.create_carousel.assert_not_called()

    def test_carousel_retry_reuses_confirmed_image_children(self):
        first, second, media, urls, write = self._card_batch(("54", ThreadsError("Second image unavailable"), "13"))
        collect = Mock(return_value=result(first, second))
        self.threads.create_carousel.return_value = "22"

        with patch("feedroom.publishing.render_cards", return_value=(Path("01.png"), Path("02.png"))) as render:
            with self.assertRaisesRegex(ThreadsError, "Second image unavailable"):
                self._deliver(collect, write=write, media=media)
            saved, revision = self.journal.read()
            self.assertEqual(saved[DAY]["card_children"], ["54"])
            # Resume a carousel saved by the previous release.
            for card in saved[DAY]["cards"]:
                del card["summary_omission_reason"]
            self.assertTrue(self.journal.write(saved, revision))
            self.threads.publish.assert_not_called()
            published = self._deliver(collect, write=write, media=media)
            self.assertTrue(render.call_args.kwargs["legacy_daily"])

        self.assertEqual(published["status"], "published")
        self.assertEqual([request.args[0] for request in self.threads.create_image.call_args_list], [urls[0], urls[1], urls[1]])
        self.threads.create_carousel.assert_called_once_with(
            f"{DAY} | 每日 AI 摘要\n\n- {first['title']}\n- {second['title']}", ("54", "13"), topic_tag="AI Threads",
        )
        self.threads.publish.assert_called_once_with("22")

    def test_cli_card_publish_uses_the_separate_media_store_and_writes_card_drafts(self):
        stories = [story("甲團隊公開工具", "https://example.com/0", "工具支援離線運作。")]
        initial = {"items": [
            {"event_id": "E1", "headline": stories[0]["title"],
             "card_title": "甲團隊新工具", "card_focus": "離線都用到",
             "body": "工具支援離線運作。", "summary": None},
        ]}
        media = Mock()
        media.upload.return_value = ("url-1",)
        self.threads.create_image.return_value = "51"
        with (
            patch.dict("os.environ", {"THREADS_ACCESS_TOKEN": "synthetic", "THREADS_ACCOUNT_ID": "11"}, clear=True),
            patch("feedroom.cli.Threads", return_value=self.threads),
            patch("feedroom.cli.open_journal", return_value=self.journal),
            patch("feedroom.cli.open_media", return_value=media),
            patch("feedroom.cli.collect_daily", return_value=result(*stories)),
            patch("feedroom.publishing.render_cards", return_value=("01.png",)) as render,
            patch("feedroom.writer.complete_json", side_effect=[
                initial, {"E1": "工具支援離線運作。"},
            ]) as model,
        ):
            outcome = cli_json("publish", "--with-cards")

        self.assertEqual(outcome["status"], "published")
        day = outcome["day"]
        media.upload.assert_called_once_with(day, render.return_value)
        requests = model.call_args_list
        self.assertEqual([req.kwargs["schema_name"] for req in requests],
                         ["threads_post", "daily_card_summaries"])
        self.assertEqual(set(requests[1].args[1]["cards"]), {"E1"})
        self.assertEqual(set(requests[1].kwargs["schema"]["required"]), {"E1"})
        self.assertEqual(requests[1].args[1]["cards"]["E1"]["source"]["snippet"], stories[0]["summary_or_snippet"])
        cards = self.journal.read()[0][day]["cards"]
        self.assertEqual([card["summary_omission_reason"] for card in cards], [None])
        self.assertEqual([card["source_url"] for card in cards], [stories[0]["url"]])
        self.assertEqual([card.summary for card in render.call_args.args[0]],
                         ["工具支援離線運作。"])
        self.assertEqual([req.kwargs["alt_text"] for req in self.threads.create_image.call_args_list], [
            "甲團隊新工具\n離線都用到\n工具支援離線運作。\nSource",
        ])
        self.threads.create_image.assert_called_once_with(
            "url-1", alt_text="甲團隊新工具\n離線都用到\n工具支援離線運作。\nSource",
            text="甲團隊公開工具\n\n工具支援離線運作。",
            topic_tag="AI Threads",
        )

    def test_retry_checks_a_container_that_was_still_processing(self):
        collect = Mock(return_value=result(story()))
        self.threads.status.return_value = "IN_PROGRESS"

        with self.assertRaisesRegex(ThreadsError, "not ready"):
            self._deliver(collect)

        self.assertEqual(self.journal.read()[0][DAY]["status"], "ready")
        self.assertEqual(self.threads.status.call_count, 5)
        self.threads.publish.assert_not_called()

        self.threads.status.return_value = "FINISHED"
        post = self._deliver(collect)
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
        with (
            patch.dict("os.environ", {"THREADS_ACCESS_TOKEN": "synthetic", "THREADS_ACCOUNT_ID": "11",
                                      "FEEDROOM_STATE_DB": str(self.path)}, clear=True),
            patch("feedroom.cli.datetime") as clock,
            patch("feedroom.cli.Threads", return_value=self.threads),
            patch("feedroom.cli.open_journal", return_value=self.journal),
            patch("feedroom.cli.write_draft", side_effect=select_draft),
            patch.multiple("feedroom.collector", FEEDS=(), GITHUB_RELEASES=(),
                           tldr_entries=Mock(return_value=[]), hn_entries=Mock(return_value=[]),
                           paper_candidates=Mock(return_value=papers), dair_entries=Mock(return_value=[])),
        ):
            clock.now.return_value = NOW
            payload = cli_json("publish")

        self.assertEqual(payload["status"], "published")
        self.assertEqual(self.journal.read()[0][DAY]["candidate_id"], papers[-1]["id"])

    def test_ambiguous_publish_reads_existing_container_and_never_resends(self):
        original = story()
        collect = Mock(return_value=result(original))
        self.threads.publish.side_effect = ThreadsError("Disconnected after POST")
        with self.assertRaisesRegex(ThreadsError, "Disconnected"):
            self._deliver(collect)

        self.threads.status.return_value = "FINISHED"
        with self.assertRaisesRegex(ThreadsError, "unresolved"):
            self._deliver(collect, NOW + timedelta(days=1))
        self.threads.status.return_value = "PUBLISHED"
        self.threads.find_post.return_value = "33"
        self.threads.publication_time = Mock(return_value="2026-11-19T17:02:00+00:00")
        reconciled = self._deliver(collect, NOW + timedelta(days=1))

        self.assertEqual(reconciled, {"status": "no_story", "day": "2026-11-21", "collection_errors": []})
        self.threads.status.assert_called_with("22")
        self.threads.find_post.assert_called_once_with(
            original["title"], str(int(NOW.timestamp())), link_attachment=None,
        )
        self.threads.publish.assert_called_once_with("22")
        (posts, _) = self.journal.read()
        self.assertEqual(posts[DAY]["post_id"], "33")
        self.assertEqual(posts[DAY]["published_at"], "2026-11-19T17:02:00+00:00")
        self.assertEqual(posts[DAY]["status"], "published")
        self.assertEqual(collect.call_count, 2)

    def test_failed_root_stops_only_the_matching_slot(self):
        for key in (DAY, f"{DAY}:paper", f"{DAY}:weekly"):
            with self.subTest(key=key):
                self.journal = LocalJournal(self.path, key)
                self._save_posts({key: {"status": "publishing", "container_id": "old"}})
                self.threads.status.return_value = "EXPIRED"
                collect = Mock(return_value=result())
                if key == DAY:
                    with self.assertRaisesRegex(ThreadsError, f"Threads container for {DAY} ended in EXPIRED"):
                        self._deliver(collect)
                    collect.assert_not_called()
                else:
                    self.assertEqual(self._deliver(collect)["status"], "no_story")
                    collect.assert_called_once_with(set())
                saved = self.journal.read()[0][key]
                self.assertEqual((saved["status"], saved["reason"]), ("failed", "EXPIRED"))
                self.threads.publish.assert_not_called()

    def test_prior_day_reconciliation_continues_with_current_daily_post(self):
        previous_day = "2026-11-19"
        previous_post = {
            "status": "publishing",
            "container_id": "old-container",
            "text": "2026-11-19 | 每日 AI 摘要\n\n- Yesterday's model research",
            "prepared_at": "1763552400",
        }
        self._save_posts({previous_day: previous_post})
        self.threads.status.side_effect = ["PUBLISHED", "FINISHED"]
        self.threads.find_post.return_value = "old-post"
        current = story("Today's model research")
        collect = Mock(return_value=result(current))

        published = self._deliver(collect)

        self.assertEqual(published["status"], "published")
        self.assertEqual(published["day"], DAY)
        self.assertEqual(self.journal.read()[0][previous_day]["status"], "published")
        self.assertEqual(self.journal.read()[0][previous_day]["post_id"], "old-post")
        self.assertEqual(self.journal.read()[0][DAY]["status"], "published")
        collect.assert_called_once()
        self.threads.find_post.assert_called_once()
        self.threads.publish.assert_called_once_with("22")

    def test_reconciles_legacy_journal_entries(self):
        cases = (
            ("模型研究。\n\n原文：https://example.com/story", None),
            (f"{DAY}\n• 模型研究", "https://example.com/story"),
        )
        prepared_at = str(int(NOW.timestamp()))
        for index, (text, url) in enumerate(cases):
            with self.subTest(link_attachment=url):
                self.journal = LocalJournal(self.path, f"legacy-{index}")
                self.threads.reset_mock()
                self.threads.status.return_value = "PUBLISHED"
                self.threads.find_post.return_value = "33"
                entry = {"status": "publishing", "container_id": "22", "text": text, "prepared_at": prepared_at}
                if url:
                    entry["source_url"] = url
                self.assertTrue(self.journal.write({DAY: entry}, None))

                reconciled = self._deliver(Mock())

                self.assertEqual(reconciled["status"], "reconciled")
                self.threads.find_post.assert_called_once_with(text, prepared_at, link_attachment=url)
                self.threads.publish.assert_not_called()

    def test_generated_story_keeps_its_sources_and_publishes_with_the_topic(self):
        original = story()
        alternate = story(url="https://mirror.example/story")
        text = f"{DAY}\n• 模型研究"
        created = Draft(original["id"], original["title_id"], text, (alternate["id"],), made_with_ai=True,
                        source_url=original["url"], source_urls=(original["url"],))
        self._deliver(lambda _used: result(original), write=Mock(return_value=created))
        saved = self.journal.read()[0][DAY]
        self.assertEqual(saved["source_urls"], [original["url"]])
        self.assertTrue(saved["made_with_ai"])
        seen = Mock(return_value=None)
        collect = Mock(return_value=result(alternate))
        self._deliver(collect, NOW + timedelta(days=1), write=seen)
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
                return deliver(LocalJournal(self.path, "11"), self.threads, lambda _used: result(story()), NOW,
                               write=select_draft)["status"]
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
        self.assertEqual(draft.text, "閱讀一篇研究")
        self.assertEqual(draft.source_url, reading["url"])

    def test_preview_skips_a_title_that_would_exceed_the_post_limit(self):
        stories = [story("文" * 501, "https://example.com/oversize")]
        short = story("短篇研究", "https://example.com/short")
        self.assertEqual(len(stories[0]["title"]), 501)
        items = {**result(*stories, short), "collected_at": NOW.isoformat()}

        draft = select_draft(items, set())

        self.assertEqual(draft.source_urls, (short["url"],))
        self.assertEqual(draft.text, short["title"])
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

    def test_reply_creation_that_loses_the_journal_write_never_sends_its_container(self):
        key = f"{DAY}:paper"
        self._save_posts({key: self._paper_post("reply_pending", post_id="33")})
        other = LocalJournal(self.path, "11")

        def create_reply(text, *, reply_to_id):
            posts, revision = other.read()
            posts[key].update(status="reply_ready", reply_container_id="24")
            self.assertTrue(other.write(posts, revision))
            return "23"

        self.threads.create_reply.side_effect = create_reply
        self.threads.publish.return_value = "34"
        self.assertEqual(self._deliver(slot="paper")["post_id"], "33")
        self.threads.publish.assert_called_once_with("24")
        self.threads.create.assert_not_called()
        self.assertEqual(other.read()[0][key]["reply_post_id"], "34")

    def test_confirmation_retries_the_write_without_republishing(self):
        other = LocalJournal(self.path, "11")
        write = self.journal.write
        concurrent = {f"{DAY}:paper": self._paper_post("reply_pending", post_id="90")}

        def race(posts, revision):
            if posts[DAY]["status"] == "published" and len(posts) == 1:
                current, current_revision = other.read()
                self.assertTrue(other.write({**current, **concurrent}, current_revision))
            return write(posts, revision)

        with patch.object(self.journal, "write", side_effect=race):
            self.assertEqual(self._deliver()["status"], "published")
        saved = other.read()[0]
        self.assertEqual(saved[DAY]["post_id"], "33")
        self.assertEqual(saved[f"{DAY}:paper"], concurrent[f"{DAY}:paper"])
        self.threads.publish.assert_called_once_with("22")

    def test_late_confirmation_cannot_overwrite_another_post_or_reply(self):
        timestamp = "2026-11-19T17:09:00+00:00"
        for slot, key, field in (("daily", DAY, "post_id"), ("paper", f"{DAY}:paper", "reply_post_id")):
            for confirmed in ("33", "44"):
                with self.subTest(slot=slot, confirmed=confirmed):
                    account = f"{slot}-{confirmed}"
                    self.journal = LocalJournal(self.path, account)
                    other = LocalJournal(self.path, account)
                    if slot == "paper":
                        post = self._paper_post("reply_ready", post_id="32", reply_container_id="22")
                    else:
                        post = {"status": "ready", "container_id": "22"}
                    self._save_posts({key: post})

                    def confirm_elsewhere(container):
                        posts, revision = other.read()
                        posts[key].update(status="published", published_at=timestamp, **{field: confirmed})
                        self.assertTrue(other.write(posts, revision))
                        return "33"

                    self.threads.reset_mock()
                    self.threads.publish.side_effect = confirm_elsewhere
                    if confirmed == "33":
                        self.assertEqual(self._deliver(slot=slot)["status"], "published")
                    else:
                        with self.assertRaisesRegex(ThreadsError, "changed while Threads was publishing"):
                            self._deliver(slot=slot)
                    saved, revision = other.read()
                    self.assertEqual(revision, "3")
                    self.assertEqual((saved[key][field], saved[key]["published_at"]), (confirmed, timestamp))
                    if slot == "paper":
                        self.assertEqual(saved[key]["post_id"], "32")
                    self.threads.publish.assert_called_once_with("22")
                    self.threads.publication_time.assert_not_called()

    def test_paper_reply_resumes_after_the_root_is_published(self):
        item = story("Efficient inference", "https://arxiv.org/abs/2611.00001")
        self.threads.create_reply.side_effect = [ThreadsError("Disconnected before reply"), "23"]
        self.threads.publish.side_effect = ["33", "34"]

        with self.assertRaisesRegex(ThreadsError, "Disconnected before reply"):
            self._paper_run(item)
        saved = self.journal.read()[0][f"{DAY}:paper"]
        self.assertEqual((saved["status"], saved["post_id"]), ("reply_pending", "33"))

        resumed = self._paper_run(item)

        self.assertEqual(resumed["post_id"], "33")
        self.assertEqual(self.journal.read()[0][f"{DAY}:paper"]["reply_post_id"], "34")
        self.threads.create.assert_called_once()

    def test_failed_reply_container_does_not_repost_the_root(self):
        item = story("Efficient inference", "https://arxiv.org/abs/2611.00001")
        self.threads.create_reply.return_value = "23"
        self.threads.status.side_effect = ["FINISHED", "ERROR"]

        with self.assertRaisesRegex(ThreadsError, "ended in ERROR"):
            self._paper_run(item)
        saved = self.journal.read()[0][f"{DAY}:paper"]
        self.assertEqual((saved["status"], saved["post_id"]), ("failed", "33"))

        with self.assertRaisesRegex(ThreadsError, "marked failed"):
            self._paper_run(item)
        self.threads.create.assert_called_once()
        self.threads.publish.assert_called_once_with("22")
        seen = used_story_keys(self.journal.read()[0], "2026-11-21")
        self.assertIn(item["id"], seen)
        self.assertIn(item["title_id"], seen)
        self.assertIn(arxiv_story_key(item["url"]), seen)

    def test_failed_reply_keeps_a_published_root_seen_and_skips_unpublished_failures(self):
        item = story("Efficient inference", "https://arxiv.org/abs/2611.00001")
        unpublished = story("Other paper", "https://arxiv.org/abs/2611.00002")
        self._save_posts({
            f"{DAY}:paper": self._paper_post(
                "reply_publishing", post_id="33", reply_container_id="23",
                source_url=item["url"], candidate_id=item["id"], title_id=item["title_id"],
            ),
            "2026-11-19": {
                "status": "failed", "candidate_id": unpublished["id"], "title_id": unpublished["title_id"],
                "source_url": unpublished["url"],
            },
        })
        self.threads.status.return_value = "ERROR"

        with self.assertRaisesRegex(ThreadsError, "ended in ERROR"):
            self._deliver(Mock(), write=Mock(return_value=None), slot="paper")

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
        self.threads.create_reply.return_value = "23"
        self.threads.publish.side_effect = ["33", ThreadsError("Disconnected after POST")]

        with self.assertRaisesRegex(ThreadsError, "Disconnected"):
            self._paper_run(item)
        self.assertEqual(self.journal.read()[0][f"{DAY}:paper"]["status"], "reply_publishing")

        self.threads.status.return_value = "FINISHED"
        with self.assertRaisesRegex(ThreadsError, "unresolved"):
            self._paper_run(item)
        self.assertEqual(self.threads.publish.call_count, 2)

        self.threads.status.return_value = "PUBLISHED"
        self.threads.find_reply.return_value = "34"
        recovered = self._paper_run(item)

        self.assertEqual(recovered["status"], "reconciled")
        self.assertEqual(recovered["post_id"], "33")
        self.assertEqual(self.journal.read()[0][f"{DAY}:paper"]["reply_post_id"], "34")
        self.threads.create.assert_called_once()
        self.threads.find_reply.assert_called_once_with("33", item["url"])

    def test_daily_publish_is_not_blocked_by_an_unfinished_paper_reply(self):
        self._save_posts({f"{DAY}:paper": self._paper_post("reply_pending", post_id="90", candidate_id="paper-id")})

        published = self._deliver()

        self.assertEqual(published["status"], "published")
        self.threads.create_reply.assert_not_called()
        self.assertEqual(self.journal.read()[0][f"{DAY}:paper"]["status"], "reply_pending")

    def test_morning_run_keeps_a_published_paper_root_ready_for_its_reply(self):
        text = f"{DAY} | 今日讀一篇\n\nTitle\n介紹。"
        self._save_posts({f"{DAY}:paper": self._paper_post("publishing", container_id="22", text=text)})
        self.threads.status.side_effect = ["PUBLISHED", "FINISHED"]
        self.threads.find_post.return_value = "33"
        self.threads.publish.return_value = "44"

        published = self._deliver()

        self.assertEqual(published["post_id"], "44")
        paper = self.journal.read()[0][f"{DAY}:paper"]
        self.assertEqual((paper["status"], paper["post_id"]), ("reply_pending", "33"))
        self.threads.create_reply.assert_not_called()
