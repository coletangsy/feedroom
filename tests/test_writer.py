import io
import json
from functools import partial
from unittest import TestCase
from unittest.mock import patch
from urllib.robotparser import RobotFileParser

from feedroom.collector import candidate, title_id
from feedroom.evidence import ArticleReader, story_keys
from feedroom.weekly_writer import _complete_weekly
from feedroom.writer import EditorialError, complete, write_draft


def story(title, url, summary):
    return candidate("Fixture", title, url, "2026-11-19T00:00:00Z", summary, 8, section="latest")


ARTICLE = story("Open model inference benchmark release", "https://example.com/story", "Researchers report 72% accuracy.")
ALTERNATE = story("Open model inference benchmark release today", "https://example.org/alternate", "Independent coverage of the benchmark.")
OTHER = story("Database provider announces backup tool", "https://example.net/other", "The project reports 95% accuracy.")
COLLECTED_AT = "2026-11-19T17:00:00Z"
DRAFT = {
    "items": [{
        "event_id": "E1",
        "headline": "研究團隊發佈新模型，指準確率有 72%",
    }],
}
TEXT = "2026-11-20 | 每日 AI 摘要\n\n- 研究團隊發佈新模型，指準確率有 72%"
HEADLINES = ("甲項研究", "乙項研究", "丙項研究", "丁項研究", "戊項研究", "己項研究")


def collected(*articles):
    return {"collected_at": COLLECTED_AT, "collection_errors": [], "candidates": list(articles)}


def daily_stories(count):
    labels = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot")
    return [story(f"Research topic {labels[index]} report", f"https://example.com/{labels[index]}",
                  f"Source summary for {labels[index]}.") for index in range(count)]


def editorial(*headlines):
    return {"items": [{"event_id": f"E{index}", "headline": headline}
                       for index, headline in enumerate(headlines, 1)]}


class WriterTests(TestCase):
    def test_curated_paper_reaches_editorial_draft_and_card(self):
        paper = candidate("DAIR.AI Papers", "Evaluating agent memory", "https://arxiv.org/abs/2611.12346",
                          "2026-11-15", "A study of agent memory.", 7, section="reading")
        reply = {"items": [{"event_id": "E1", "headline": "研究團隊評估代理記憶", "summary": "研究對象係代理嘅記憶。"}]}
        with (
            patch.object(ArticleReader, "text", return_value=""),
            patch("feedroom.writer.complete", return_value=reply) as model,
        ):
            draft = write_draft(collected(paper), set(), include_cards=True)

        source = model.call_args.args[0]["events"][0]["sources"][0]
        self.assertEqual(source["publisher"], "DAIR.AI Papers")
        self.assertEqual(source["coverage_end_date"], "2026-11-15")
        self.assertEqual(draft.source_url, paper["url"])
        self.assertIsNone(draft.cards[0].source_date)

    def test_weekly_coverage_date_cannot_support_a_paper_headline_or_summary(self):
        paper = candidate("DAIR.AI Papers", "Evaluating agent memory", "https://arxiv.org/abs/2611.12346",
                          "2026-11-15", "The team reported 72% accuracy.", 7, section="reading")
        valid = {"event_id": "E1", "headline": "研究團隊評估代理記憶", "summary": "研究團隊報告準確率有 72%。"}
        cases = (
            ("headline", "團隊喺 2026-11-15 發表研究", "selected event"),
            ("summary", "團隊於 2026-11-15 發表研究。", "unsupported_figures"),
        )
        for field, dated_text, feedback in cases:
            with (
                self.subTest(field=field),
                patch.object(ArticleReader, "text", return_value=""),
                patch("feedroom.writer.complete_json", side_effect=[
                    {"items": [{**valid, field: dated_text}]},
                    {"E1": valid["summary"]} if field == "summary" else {"items": [valid]},
                ]) as model,
            ):
                draft = write_draft(collected(paper), set(), include_cards=True)

                self.assertEqual(model.call_count, 2)
                if field == "summary":
                    self.assertEqual(model.call_args.args[1]["cards"]["E1"]["reason"], feedback)
                else:
                    self.assertIn(feedback, model.call_args.args[2])
                self.assertEqual(draft.cards[0].headline, valid["headline"])
                self.assertEqual(draft.cards[0].summary, valid["summary"])

    def test_links_come_from_collector_and_duplicate_sources_are_grouped(self):
        with patch("feedroom.writer.complete", return_value=DRAFT) as model:
            result = write_draft(collected(ARTICLE, ALTERNATE, OTHER), set())

        payload, feedback = model.call_args.args
        self.assertIsNone(feedback)
        self.assertEqual([len(event["sources"]) for event in payload["events"]], [2, 1])
        self.assertNotIn("https://", json.dumps(payload))
        self.assertEqual(result.text, TEXT)
        self.assertEqual(result.source_url, ARTICLE["url"])
        self.assertEqual(result.source_urls, (ARTICLE["url"],))
        self.assertIn(ALTERNATE["id"], result.related_ids)
        self.assertIn(title_id(ALTERNATE["title"]), result.related_ids)
        self.assertTrue(result.made_with_ai)

    def test_retries_grounding_errors_without_using_numbers_from_other_events(self):
        valid = editorial(DRAFT["items"][0]["headline"], "資料庫工具")
        wrong = editorial("研究團隊指準確率有 95%", "資料庫工具")
        with patch("feedroom.writer.complete", side_effect=[wrong, valid]) as model:
            result = write_draft(collected(ARTICLE, OTHER), set())
        self.assertIn("72%", result.text)
        self.assertNotIn("95%", result.text)
        self.assertIn("selected event", model.call_args.args[1])

    def test_uses_a_valid_card_summary_from_the_third_attempt(self):
        valid = {"event_id": "E1", "headline": "研究團隊發佈新模型", "summary": "模型準確率有 72%。"}
        with patch("feedroom.writer.complete_json", side_effect=[
            {"items": [{**valid, "headline": "研究團隊指準確率有 95%"}]},
            {"items": [{**valid, "summary": "模型準確率有 95%。"}]},
            {"E1": valid["summary"]},
        ]) as model:
            draft = write_draft(collected(ARTICLE), set(), include_cards=True)

        self.assertEqual(model.call_count, 3)
        self.assertIn("selected event", model.call_args_list[1].args[2])
        self.assertEqual(set(model.call_args_list[2].args[1]["cards"]), {"E1"})
        self.assertEqual(draft.cards[0].summary, valid["summary"])

    def test_third_full_draft_keeps_an_empty_card_without_an_extra_model_call(self):
        final = {"items": [{**DRAFT["items"][0], "summary": None}]}
        invalid = {"items": [{**final["items"][0], "headline": "研究團隊指準確率有 95%"}]}
        with patch("feedroom.writer.complete_json", side_effect=[invalid, invalid, final]) as model:
            draft = write_draft(collected(ARTICLE), set(), include_cards=True)
        self.assertEqual([req.kwargs["schema_name"] for req in model.call_args_list], ["threads_post"] * 3)
        self.assertEqual(draft.text, TEXT)
        self.assertIsNone(draft.cards[0].summary)
        self.assertEqual(draft.cards[0].summary_omission_reason, "model_returned_null")

    def test_omits_only_the_card_summary_that_still_has_unsupported_figures_after_three_attempts(self):
        reply = {"items": [
            {"event_id": "E1", "headline": "研究團隊發佈新模型", "summary": "模型準確率有 95%。"},
            {"event_id": "E2", "headline": "資料庫推出備份工具", "summary": "測試準確率有 95%。"},
        ]}
        rejected = reply["items"][0]["summary"]
        with patch("feedroom.writer.complete_json", side_effect=[reply, {"E1": rejected}, {"E1": rejected}]) as model:
            draft = write_draft(collected(ARTICLE, OTHER), set(), include_cards=True)

        self.assertEqual(model.call_count, 3)
        self.assertEqual(set(model.call_args.args[1]["cards"]), {"E1"})
        self.assertEqual(model.call_args.args[1]["cards"]["E1"]["previous_summary"], rejected)
        self.assertEqual(draft.cards[0].summary_omission_reason, "unsupported_figures")
        self.assertEqual(draft.text.splitlines()[1:], [
            "", "- 研究團隊發佈新模型", "- 資料庫推出備份工具",
        ])
        self.assertEqual(draft.source_urls, (ARTICLE["url"], OTHER["url"]))
        self.assertEqual([card.summary for card in draft.cards], [None, "測試準確率有 95%。"])

    def test_omitting_an_unsupported_summary_still_rejects_an_unsupported_headline(self):
        reply = {"items": [
            {"event_id": "E1", "headline": "研究團隊發佈新模型", "summary": "模型準確率有 95%。"},
            {"event_id": "E2", "headline": "資料庫工具準確率有 72%", "summary": None},
        ]}
        with (patch("feedroom.writer.complete", return_value=reply),
              self.assertRaisesRegex(EditorialError, "selected event")):
            write_draft(collected(ARTICLE, OTHER), set(), include_cards=True)

    def test_retries_long_headlines_and_uses_the_same_short_title_on_the_card(self):
        headline = "研究團隊發佈新模型"
        summary = "研究團隊報告準確率有 72%。"
        long = {"items": [{"event_id": "E1", "headline": headline + "，" + "補充研究內容" * 8, "summary": summary}]}
        short = {"items": [{"event_id": "E1", "headline": headline, "summary": summary}]}
        with patch("feedroom.writer.complete", side_effect=[long, short]) as model:
            draft = write_draft(collected(ARTICLE), set(), include_cards=True)

        self.assertIn("40 characters", model.call_args.args[1])
        self.assertEqual(draft.text, f"2026-11-20 | 每日 AI 摘要\n\n- {headline}")
        self.assertEqual(draft.cards[0].headline, headline)
        self.assertEqual(draft.cards[0].summary, summary)

    def test_selects_five_or_six_ordered_headlines_and_tracks_each_source(self):
        for count in (5, 6):
            with self.subTest(count=count):
                stories = daily_stories(count)
                reply = editorial(*HEADLINES[:count])
                with patch("feedroom.writer.complete", return_value=reply):
                    result = write_draft(collected(*stories), set())

                expected_text = "2026-11-20 | 每日 AI 摘要\n\n" + "\n".join(
                    f"- {headline}" for headline in HEADLINES[:count])
                self.assertEqual(result.text, expected_text)
                self.assertEqual(result.source_url, stories[0]["url"])
                self.assertEqual(result.source_urls, tuple(item["url"] for item in stories))
                expected_related = {
                    key
                    for item in stories[1:]
                    for key in story_keys(item)
                }
                self.assertEqual(set(result.related_ids), expected_related)

    def test_retries_duplicate_event_selection(self):
        stories = daily_stories(2)
        duplicate = {"items": [
            {"event_id": "E1", "headline": HEADLINES[0]},
            {"event_id": "E1", "headline": HEADLINES[1]},
        ]}
        valid = editorial(*HEADLINES[:2])
        with patch("feedroom.writer.complete", side_effect=[duplicate, valid]) as model:
            result = write_draft(collected(*stories), set())

        self.assertEqual(result.source_urls, tuple(item["url"] for item in stories))
        self.assertEqual(model.call_count, 2)
        self.assertTrue(model.call_args.args[1])

    def test_model_request_failure_is_reported_after_one_attempt(self):
        with patch("feedroom.writer.complete", side_effect=EditorialError("Model unavailable")) as model:
            with self.assertRaisesRegex(EditorialError, "^Model unavailable$"):
                write_draft(collected(ARTICLE), set())
        model.assert_called_once()

    def test_accepts_an_empty_selection_for_a_short_day(self):
        with patch("feedroom.writer.complete", return_value={"items": []}) as model:
            self.assertIsNone(write_draft(collected(ARTICLE), set()))
        model.assert_called_once()

    def test_refuses_unverified_link_and_does_not_resubmit_a_seen_cluster(self):
        with patch("feedroom.writer.complete", return_value={"items": [{
            "event_id": "E1", "headline": "睇 https://example.net",
        }]}) as model:
            with self.assertRaises(EditorialError):
                write_draft(collected(ARTICLE), set())
            self.assertEqual(model.call_count, 3)
            model.reset_mock()
            self.assertIsNone(write_draft(collected(ARTICLE, ALTERNATE), {ALTERNATE["id"]}))
            model.assert_not_called()

    def test_fetcher_honors_robots_and_skips_unconfigured_hosts(self):
        reader = ArticleReader()
        robots = RobotFileParser()
        robots.parse(["User-agent: *", "Disallow: /private"])
        reader.robots["openai.com"] = robots
        with patch.object(reader, "fetch") as fetch:
            self.assertEqual(reader.text("https://openai.com/private"), "")
            self.assertEqual(reader.text("https://example.com/article"), "")
            fetch.assert_not_called()

    def test_cli_editorial_preview_uses_writer_without_opening_the_publish_journal(self):
        from feedroom.cli import main

        with (patch("feedroom.cli.collect_from_args", return_value=collected(ARTICLE)),
              patch("feedroom.writer.complete", return_value=DRAFT), patch("feedroom.cli.open_journal") as journal,
              patch("builtins.print") as output):
            self.assertEqual(main(["preview", "--editorial"]), 0)
        journal.assert_not_called()
        draft = json.loads(output.call_args.args[0])["draft"]
        self.assertEqual(draft["text"], TEXT)
        self.assertEqual(draft["source_url"], ARTICLE["url"])
        self.assertEqual(draft["source_urls"], [ARTICLE["url"]])

    def test_openrouter_request_uses_each_editions_packaged_prompt_and_strict_schema(self):
        headline = {"event_id": "string", "headline": "string"}
        optional = ["string", "null"]
        cards = partial(complete, include_cards=True)
        cases = [
            (complete, "threads_post", 6, headline, ["香港粵語"], DRAFT),
            (cards, "threads_post", 6, {**headline, "summary": optional}, ["圖卡模式"],
             {"items": [{**DRAFT["items"][0], "summary": None}]}),
            (_complete_weekly, "weekly_threads_post", 3, {**headline, "summary": "string", "detail": optional},
             ["每週", "一週回看", "帖文回覆"], {"items": []}),
        ]
        for writer, name, limit, fields, phrases, reply in cases:
            with (self.subTest(schema=name, fields=list(fields)),
                  patch.dict("os.environ", {"OPENROUTER_API_KEY": "fixture", "OPENROUTER_MODEL": "fixture/model"}),
                  patch("feedroom.writer.build_opener") as opener):
                response = {"choices": [{"message": {"content": json.dumps(reply)}}]}
                opener.return_value.open.return_value = io.BytesIO(json.dumps(response).encode())
                self.assertEqual(writer({"events": []}, None), reply)
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
                body = json.loads(request.data)
                self.assertTrue({"max_tokens", "max_completion_tokens"}.isdisjoint(body))
                schema = body["response_format"]["json_schema"]
                self.assertTrue(schema["strict"])
                self.assertEqual(schema["name"], name)
                self.assertEqual(schema["schema"]["required"], ["items"])
                items = schema["schema"]["properties"]["items"]
                self.assertEqual(items["maxItems"], limit)
                self.assertEqual(items["items"]["required"], list(fields))
                self.assertEqual({k: v["type"] for k, v in items["items"]["properties"].items()}, fields)
                prompt = body["messages"][0]["content"]
                for phrase in phrases:
                    self.assertIn(phrase, prompt)
                self.assertNotIn("source_link_chars", prompt)
