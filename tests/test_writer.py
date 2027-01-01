import io
import json
from functools import partial
from unittest import TestCase
from unittest.mock import patch
from urllib.robotparser import RobotFileParser

from editorial_support import CARD_LINES, HEADLINES, collected, daily_stories, editorial, story
from feedroom.briefing import select_draft
from feedroom.collector import DAILY_READING_SLOTS, candidate, title_id
from feedroom.evidence import ArticleReader
from feedroom.weekly_writer import _complete_weekly
from feedroom.writer import EditorialError, complete, read_prompt, write_draft


ARTICLE = story("Open model inference benchmark release", "https://example.com/story", "Researchers report 72% accuracy.")
ALTERNATE = story("Open model inference benchmark release today", "https://example.org/alternate", "Independent coverage of the benchmark.")
OTHER = story("Database provider announces backup tool", "https://example.net/other", "The project reports 95% accuracy.")
DRAFT = {
    "items": [{
        "event_id": "E1",
        "headline": "研究團隊發佈新模型，指準確率有 72%",
        "body": "研究團隊報告準確率有 72%。",
    }],
}
TEXT = "研究團隊發佈新模型，指準確率有 72%\n\n研究團隊報告準確率有 72%。"


class WriterTests(TestCase):
    def test_curated_paper_reaches_editorial_draft_and_card(self):
        paper = candidate("DAIR.AI Papers", "Evaluating agent memory", "https://arxiv.org/abs/2611.12346",
                          "2026-11-15", "A study of agent memory.", 7, section="reading")
        reply = editorial("研究團隊評估代理記憶", "研究對象係代理嘅記憶。", summary="研究對象係代理嘅記憶。")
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

    def test_numeric_writing_does_not_use_coverage_dates_as_a_validation_gate(self):
        paper = candidate("DAIR.AI Papers", "Evaluating agent memory", "https://arxiv.org/abs/2611.12346",
                          "2026-11-15", "The team reported 72% accuracy.", 7, section="reading")
        valid = {**CARD_LINES, "event_id": "E1", "headline": "研究團隊評估代理記憶",
                 "body": "研究團隊報告準確率有 72%。", "summary": "研究團隊報告準確率有 72%。"}
        cases = (("headline", "團隊喺 2026-11-15 發表研究"),
                 ("body", "團隊於 2026-11-15 發表研究。"),
                 ("summary", "團隊於 2026-11-15 發表研究。"))
        for field, dated_text in cases:
            with (
                self.subTest(field=field),
                patch.object(ArticleReader, "text", return_value=""),
                patch("feedroom.writer.complete_json", return_value={"items": [{**valid, field: dated_text}]}) as model,
            ):
                draft = write_draft(collected(paper), set(), include_cards=True)

                self.assertEqual(model.call_count, 1)
                expected_headline = dated_text if field == "headline" else valid["headline"]
                self.assertEqual(draft.text.splitlines()[0], expected_headline)
                self.assertEqual(draft.cards[0].headline, "模型評測\n準確率有幾高？")
                self.assertEqual(draft.cards[0].summary, dated_text if field == "summary" else valid["summary"])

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

    def test_daily_selection_prompt_prefers_recognizable_brands_and_builder_angles(self):
        prompt = read_prompt("threads")
        for phrase in ("Claude／Anthropic", "OpenAI", "Google／Gemini", "Cursor", "DeepSeek",
                       "coding agents", "AWS SageMaker", "SDK／library", "香港粵語", "items"):
            self.assertIn(phrase, prompt)
        self.assertIn("連結", read_prompt("paper"))
        self.assertIn("原文連結", read_prompt("weekly"))

    def test_daily_writer_keeps_papers_to_a_small_minority_of_the_shortlist(self):
        news = [story(f"Vendor{index} ships Product{index} Model{index}", f"https://example.com/news-{index}",
                      "A new API model release.") for index in range(10)]
        papers = [candidate("Hugging Face Daily Papers", f"Study{index} measures Dataset{index} Metric{index}",
                            f"https://arxiv.org/abs/2611.{index:05d}", "2026-11-15",
                            "A study of agent memory.", 7, section="reading", upvotes=120)
                  for index in range(6)]
        with (
            patch.object(ArticleReader, "text", return_value=""),
            patch("feedroom.writer.complete", return_value=DRAFT) as model,
        ):
            write_draft(collected(*papers, *news), set())

        events = model.call_args.args[0]["events"]
        self.assertEqual(len(events), 12)
        self.assertEqual(sum(event["lane"] == "reading" for event in events), DAILY_READING_SLOTS)
        self.assertEqual(sum(event["lane"] == "latest" for event in events), 9)

    def test_retries_grounding_errors_without_using_numbers_from_other_events(self):
        valid = editorial(DRAFT["items"][0]["headline"])
        wrong = editorial(event_id="E9", headline="研究團隊指準確率有 95%")
        with patch("feedroom.writer.complete", side_effect=[wrong, valid]) as model:
            result = write_draft(collected(ARTICLE, OTHER), set())
        self.assertIn("72%", result.text)
        self.assertNotIn("95%", result.text)
        self.assertIn("supplied evidence", model.call_args.args[1])

    def test_uses_a_valid_card_summary_from_the_third_attempt(self):
        valid = {**CARD_LINES, "event_id": "E1", "headline": "研究團隊發佈新模型",
                 "body": "模型準確率有 72%。", "summary": "模型準確率有 72%。"}
        with patch("feedroom.writer.complete_json", side_effect=[
            {"items": [{**valid, "headline": "研究團隊指準確率有 95%" * 5}]},
            {"items": [{**valid, "summary": None}]},
            {"E1": valid["summary"]},
        ]) as model:
            draft = write_draft(collected(ARTICLE), set(), include_cards=True)

        self.assertEqual(model.call_count, 3)
        self.assertIn("40 characters", model.call_args_list[1].args[2])
        self.assertEqual(set(model.call_args_list[2].args[1]["cards"]), {"E1"})
        self.assertEqual(draft.cards[0].summary, valid["summary"])

    def test_third_full_draft_keeps_an_empty_card_without_an_extra_model_call(self):
        final = {"items": [{**DRAFT["items"][0], **CARD_LINES, "summary": None}]}
        invalid = {"items": [{**final["items"][0], "headline": "研究團隊指準確率有 95%" * 5}]}
        with patch("feedroom.writer.complete_json", side_effect=[invalid, invalid, final]) as model:
            draft = write_draft(collected(ARTICLE), set(), include_cards=True)
        self.assertEqual([req.kwargs["schema_name"] for req in model.call_args_list], ["threads_post"] * 3)
        self.assertEqual(draft.text, TEXT)
        self.assertIsNone(draft.cards[0].summary)
        self.assertEqual(draft.cards[0].summary_omission_reason, "model_returned_null")

    def test_accepts_number_writing_without_token_matching(self):
        first = {**ARTICLE, "summary_or_snippet": "Researchers report 35K users for the benchmark."}
        reply = editorial("研究團隊發佈新模型", "模型服務咗 3.5萬名用戶。",
                                summary="測試準確率有 95%。")
        with patch("feedroom.writer.complete_json", return_value=reply) as model:
            draft = write_draft(collected(first, OTHER), set(), include_cards=True)

        self.assertEqual(model.call_count, 1)
        self.assertEqual(draft.text, "研究團隊發佈新模型\n\n模型服務咗 3.5萬名用戶。")
        self.assertEqual(draft.source_urls, (ARTICLE["url"],))
        self.assertEqual([card.summary for card in draft.cards], ["測試準確率有 95%。"])

    def test_final_invalid_story_is_skipped_after_three_attempts(self):
        cases = (
            (False, editorial(body="not a Cantonese sentence"), "original context"),
            (True, editorial("資料庫推出備份工具", "not a Cantonese sentence", summary="資料庫工具補充資料。"), "original context"),
            (True, editorial(event_id="E9", summary="模型摘要。"), "supplied evidence"),
            (True, editorial(summary="團隊公布條件。實驗測試三款工具。報告列出限制。"), "one or two"),
            (False, editorial("團隊公布結果！", "團隊公布結果。"), "original context"),
        )
        for cards, reply, feedback in cases:
            with self.subTest(reply=reply), patch("feedroom.writer.complete_json", return_value=reply) as model:
                result = collected(ARTICLE, OTHER) if cards else collected(ARTICLE)
                self.assertIsNone(write_draft(result, set(), include_cards=cards))
                self.assertEqual(model.call_count, 3)
                self.assertIn(feedback, model.call_args.args[2])

    def test_daily_evidence_uses_the_first_supported_source_and_keeps_the_group(self):
        thin = {**ARTICLE, "summary_or_snippet": ""}
        for size, primary, related in ((499, ALTERNATE, thin), (500, thin, ALTERNATE), (501, thin, ALTERNATE)):
            with (self.subTest(size=size), patch.object(ArticleReader, "text", side_effect=["x" * size, ""]),
                  patch("feedroom.writer.complete", return_value=DRAFT) as model):
                draft = write_draft(collected(thin, ALTERNATE), set())
                self.assertEqual(draft.source_url, primary["url"])
                self.assertIn(related["id"], draft.related_ids)
                sources = model.call_args.args[0]["events"][0]["sources"]
                self.assertEqual(sources[0]["title"], primary["title"])
                self.assertEqual(len(sources), 1 if size < 500 else 2)

    def test_retries_edition_headers_and_allows_decimal_openings_with_a_question(self):
        valid = editorial("3.5 萬人用過呢個工具", "團隊公布咗用戶數目。你會點量度實際使用情況？")
        for header in ("每日 AI 摘要", "今日最值得留意", "2026-11-20 | 每日 AI 摘要", "- 工具更新"):
            with self.subTest(header=header), patch("feedroom.writer.complete", side_effect=[
                editorial(header), valid,
            ]) as model:
                draft = write_draft(collected(ARTICLE), set())
                self.assertEqual(model.call_count, 2)
                self.assertTrue(draft.text.startswith("3.5 萬人"))
                self.assertTrue(draft.text.endswith("？"))

    def test_rejects_header_bullet_link_and_multiline_bodies(self):
        cases = (
            "2026-11-20 今日值得留意呢個結果。",
            "- 呢個結果值得留意。",
            "參考 https://example.com 後再實作。",
            "第一句講清楚結果。\n第二句補充實際影響。",
        )
        for body in cases:
            with self.subTest(body=body), patch("feedroom.writer.complete", return_value=editorial(body=body)) as model:
                self.assertIsNone(write_draft(collected(ARTICLE), set()))
            self.assertEqual(model.call_count, 3)

    def test_rejects_a_post_that_exceeds_the_weighted_threads_limit(self):
        body = "補充" + "∑" * 170 + "。"
        with patch("feedroom.writer.complete", return_value=editorial(body=body)) as model:
            self.assertIsNone(write_draft(collected(ARTICLE), set()))
        self.assertEqual(model.call_count, 3)

    def test_retries_long_headlines_and_preserves_independent_card_copy(self):
        headline = "研究團隊發佈新模型"
        summary = "研究團隊報告準確率有 72%。"
        long = editorial(headline + "，" + "補充研究內容" * 8, summary, summary=summary)
        short = editorial(headline, summary, summary=summary)
        with patch("feedroom.writer.complete", side_effect=[long, short]) as model:
            draft = write_draft(collected(ARTICLE), set(), include_cards=True)

        self.assertIn("40 characters", model.call_args.args[1])
        self.assertEqual(draft.text, f"{headline}\n\n{summary}")
        self.assertEqual(draft.cards[0].headline, "模型評測\n準確率有幾高？")
        self.assertEqual(draft.cards[0].summary, summary)

    def test_invalid_card_lines_retry_without_changing_the_caption(self):
        valid = editorial(card_title="Kimi-K3 kernel", card_focus="達預估上限 97%", summary="測試記錄咗推理速度。")
        for value in ("", "一行\n兩行", "字" * 15, "https://example.com", "- 項目", "達預估上限 97%", None):
            wrong = {"items": [{**valid["items"][0], "card_title": value}]}
            with self.subTest(value=value), patch("feedroom.writer.complete", side_effect=[wrong, valid]) as model:
                draft = write_draft(collected(ARTICLE), set(), include_cards=True)
                self.assertEqual(model.call_count, 2)
                self.assertEqual(draft.cards[0].headline, "Kimi-K3 kernel\n達預估上限 97%")
                self.assertNotIn("Kimi-K3", draft.text)

    def test_card_summary_cannot_echo_the_caption_or_either_card_line(self):
        valid = editorial(summary="測試記錄咗推理速度。")
        for field in ("headline", "card_title", "card_focus"):
            repeated = editorial(summary=valid["items"][0][field].rstrip("？") + "。")
            with self.subTest(field=field), patch("feedroom.writer.complete", side_effect=[repeated, valid]) as model:
                draft = write_draft(collected(ARTICLE), set(), include_cards=True)
                self.assertEqual(model.call_count, 2)
                self.assertEqual(draft.cards[0].summary, "測試記錄咗推理速度。")

    def test_selects_one_story_and_tracks_only_that_source(self):
        stories = daily_stories(3)
        reply = editorial(HEADLINES[0])
        with patch("feedroom.writer.complete", return_value=reply):
            result = write_draft(collected(*stories), set())

        self.assertEqual(result.text, f"{HEADLINES[0]}\n\n呢個結果對實際開發工作有參考價值。")
        self.assertEqual(result.source_url, stories[0]["url"])
        self.assertEqual(result.source_urls, (stories[0]["url"],))
        self.assertEqual(result.related_ids, ())

    def test_selects_an_unseen_alternative_when_first_story_is_used(self):
        stories = daily_stories(2)
        reply = editorial(HEADLINES[0])
        with patch("feedroom.writer.complete", return_value=reply) as model:
            result = write_draft(collected(*stories), {stories[0]["id"]})

        self.assertEqual(result.source_url, stories[1]["url"])
        self.assertEqual(model.call_args.args[0]["events"][0]["event_id"], "E1")

    def test_seen_alternate_excludes_the_whole_story_before_reading_sources(self):
        result = collected(ARTICLE, ALTERNATE, OTHER)
        used = {ALTERNATE["title_id"]}
        with (patch.object(ArticleReader, "text", return_value="") as read,
              patch("feedroom.writer.complete", return_value=editorial("資料庫推出備份工具"))):
            preview = select_draft(result, used)
            draft = write_draft(result, used)
        self.assertEqual(preview.source_url, OTHER["url"])
        self.assertEqual(draft.source_url, OTHER["url"])
        read.assert_called_once_with(OTHER["url"])

    def test_retries_duplicate_event_selection(self):
        stories = daily_stories(2)
        duplicate = {"items": [
            {"event_id": "E1", "headline": HEADLINES[0], "body": "第一件事嘅實際影響。"},
            {"event_id": "E1", "headline": HEADLINES[1], "body": "第二件事嘅實際影響。"},
        ]}
        with patch("feedroom.writer.complete", return_value=duplicate) as model:
            with self.assertRaisesRegex(EditorialError, "at most 1"):
                write_draft(collected(*stories), set())

        self.assertEqual(model.call_count, 3)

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
            "body": "開發者可以再核對測試條件。",
        }]}) as model:
            self.assertIsNone(write_draft(collected(ARTICLE), set()))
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
        headline = {"event_id": "string", "headline": "string", "body": "string"}
        optional = ["string", "null"]
        cards = partial(complete, include_cards=True)
        cases = [
            (complete, "threads_post", 1, headline, ["香港粵語"], DRAFT),
            (cards, "threads_post", 1, {**headline, "card_title": "string", "card_focus": "string", "summary": optional}, ["圖卡模式"],
             {"items": [{**DRAFT["items"][0], **CARD_LINES, "summary": None}]}),
            (_complete_weekly, "weekly_threads_post", 3,
             {"event_id": "string", "headline": "string", "summary": "string", "detail": optional},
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
