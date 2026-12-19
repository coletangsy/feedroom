from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cli_support import cli_json
from editorial_support import HEADLINES, collected, daily_stories, editorial
from feedroom.briefing import select_draft
from feedroom.cli import main
from feedroom.writer import EditorialError, write_draft


class CardPreviewTests(TestCase):
    def test_one_edited_item_shares_text_card_and_png_content(self):
        stories = daily_stories(3)
        reply = editorial(HEADLINES[1], "研究介紹呢項技術嘅實際做法。", event_id="E2", summary="研究介紹呢項技術嘅做法。")
        with TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "cards"
            images = (output_dir / "01.png",)
            with (patch("feedroom.cli.collect_from_args", return_value=collected(*stories)),
                  patch("feedroom.writer.complete", return_value=reply),
                  patch("feedroom.cli.render_cards", return_value=images) as render,
                  patch("feedroom.cli.open_journal") as journal):
                response = cli_json("preview", "--editorial", "--cards-dir", str(output_dir))
        journal.assert_not_called()
        draft = response["draft"]
        self.assertEqual(draft["text"].splitlines(), [HEADLINES[1], "", "研究介紹呢項技術嘅實際做法。"])
        self.assertEqual([card["headline"] for card in draft["cards"]], ["模型評測\n準確率有幾高？"])
        self.assertEqual([card["source_url"] for card in draft["cards"]], [stories[1]["url"]])
        self.assertEqual([card["summary"] for card in draft["cards"]], [reply["items"][0]["summary"]])
        self.assertEqual(response["card_images"], list(map(str, images)))
        rendered_cards, rendered_dir = render.call_args.args
        self.assertEqual([card.headline for card in rendered_cards], ["模型評測\n準確率有幾高？"])
        self.assertEqual(rendered_dir, output_dir)

    def test_source_preview_limits_excerpts_and_preserves_missing_article_date(self):
        story = daily_stories(1)[0]
        story.update(source="TLDR AI", summary_or_snippet="第一句。第二句。第三句。")
        draft = select_draft(collected(story), set(), include_cards=True)
        self.assertEqual(draft.cards[0].summary, "第一句。第二句。")
        self.assertIsNone(draft.cards[0].source_date)
        self.assertEqual(draft.cards[0].source_url, story["url"])
        self.assertEqual(draft.text, story["title"])

    def test_card_summary_validation_retries_malformed_summaries(self):
        stories = daily_stories(2)
        stories[0]["summary_or_snippet"] = "The first model achieves 72% accuracy."
        stories[1]["summary_or_snippet"] = "The second model achieves 95% accuracy."
        valid_item = editorial(HEADLINES[0], summary="模型準確率有 72%。")["items"][0]
        for wrong in ("not a Cantonese sentence", "第一句。第二句。第三句。"):
            with (self.subTest(summary=wrong),
                  patch("feedroom.writer.complete_json", side_effect=[
                      {"items": [{**valid_item, "summary": wrong}]},
                      {"items": [valid_item]},
                  ]) as model):
                draft = write_draft(collected(*stories), set(), include_cards=True)
                self.assertEqual(model.call_count, 2)
                self.assertEqual(draft.cards[0].summary, valid_item["summary"])
                self.assertNotIn("72%", draft.text)

    def test_failed_targeted_repairs_leave_the_reason_on_the_card(self):
        story = daily_stories(1)[0]
        initial = editorial(HEADLINES[0], summary=None)
        for repair, reason in (
            ({"E1": None}, "model_returned_null"), ({"E9": "其他事件。"}, "invalid_repair_response"),
            ({"E1": "第一句。第二句。第三句。"}, "invalid_summary"),
            (EditorialError("Model unavailable"), "repair_unavailable"),
        ):
            with self.subTest(reason=reason), patch("feedroom.writer.complete_json",
                                                  side_effect=[initial, repair, repair]) as model:
                draft = write_draft(collected(story), set(), include_cards=True)
                attempts = 1 if reason == "repair_unavailable" else 2
                self.assertEqual([req.kwargs["schema_name"] for req in model.call_args_list],
                                 ["threads_post", *(["daily_card_summaries"] * attempts)])
                self.assertEqual(draft.text, f"{HEADLINES[0]}\n\n{initial['items'][0]['body']}")
                self.assertEqual(len(draft.cards), 1)
                self.assertIsNone(draft.cards[0].summary)
                self.assertEqual(draft.cards[0].summary_omission_reason, reason)
                self.assertEqual(draft.cards[0].source_date, "2026-11-19")

    def test_existing_output_stops_before_reading_sources_or_calling_editor(self):
        with (TemporaryDirectory() as output,
              patch("feedroom.cli.collect_from_args") as collect,
              patch("feedroom.cli.write_draft") as write,
              patch("builtins.print")):
            self.assertEqual(main(["preview", "--editorial", "--cards-dir", output]), 1)
        collect.assert_not_called()
        write.assert_not_called()

    def test_empty_selection_does_not_call_renderer(self):
        with (patch("feedroom.cli.collect_from_args", return_value=collected()),
              patch("feedroom.cli.render_cards") as render):
            result = cli_json("preview", "--cards-dir", "unused")
        render.assert_not_called()
        self.assertEqual(result["card_images"], [])
