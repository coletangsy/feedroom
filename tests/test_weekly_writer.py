import json
from datetime import UTC, datetime
from unittest import TestCase
from unittest.mock import patch

from feedroom.collector import candidate
from feedroom.evidence import ArticleReader
from feedroom.weekly_writer import format_weekly_post, write_weekly_draft
from feedroom.writer import EditorialError


START = datetime(2026, 11, 16, tzinfo=UTC)
CUTOFF = datetime(2026, 11, 22, 10, tzinfo=UTC)


def story(label, *, day="2026-11-19", score=8, source="Fixture"):
    return candidate(
        source,
        f"{label} release report",
        f"https://example.com/{label.lower().replace(' ', '-')}",
        day,
        f"{label} introduced a new method with 72% accuracy.",
        score,
        section="latest",
    )


def evidence(item, *, article=""):
    return {
        "publisher": item["source"],
        "title": item["title"],
        "source_date": item["published_at"],
        "snippet": item["summary_or_snippet"],
        "article_excerpt": article,
    }


class WeeklyWriterTests(TestCase):
    def test_week_label_uses_the_iso_week_of_the_hong_kong_cutoff(self):
        start = datetime(2026, 12, 28, 16, tzinfo=UTC)
        cutoff = datetime(2027, 1, 3, 10, tzinfo=UTC)
        text = format_weekly_post([("甲項研究", "https://example.com/a")], cutoff=cutoff, start=start)
        self.assertEqual(text, "2026-W53 | 一週回看\n\n- 甲項研究")

    def test_builds_adjacent_same_headline_cards_and_weekly_caption(self):
        first = story("Alpha")
        first["title_id"] = "stored-weekly-title-id"
        second = story("Bravo", day="2026-11-20")
        reply = {
            "items": [
                {
                    "event_id": "W1",
                    "headline": "Alpha 推出新方法",
                    "summary": "團隊介紹新方法，並報告準確率有 72%。",
                    "detail": "測試摘要交代方法表現，讀者可以按原文條件理解結果。",
                },
                {
                    "event_id": "W2",
                    "headline": "Bravo 更新模型",
                    "summary": "團隊公布模型更新，並補充實驗條件。",
                    "detail": None,
                },
            ]
        }
        with (
            patch("feedroom.weekly_writer.source_evidence", side_effect=[evidence(first), evidence(second)]),
            patch("feedroom.weekly_writer._complete_weekly", return_value=reply),
        ):
            draft = write_weekly_draft(
                [([first], True), ([second], True)], start=START, cutoff=CUTOFF,
            )

        self.assertIsNotNone(draft)
        self.assertEqual(
            draft.text,
            "2026-W47 | 一週回看\n"
            "\n"
            "- Alpha 推出新方法\n"
            "- Bravo 更新模型",
        )
        self.assertEqual([card.headline for card in draft.cards], [
            "Alpha 推出新方法", "Alpha 推出新方法", "Bravo 更新模型",
        ])
        self.assertEqual(draft.cards[1].summary, reply["items"][0]["detail"])
        self.assertEqual(draft.source_urls, (first["url"], second["url"]))
        self.assertEqual(draft.title_id, "stored-weekly-title-id")
        self.assertIn(second["id"], draft.related_ids)
        self.assertIn(second["title_id"], draft.related_ids)

    def test_accepts_number_writing_without_token_matching(self):
        first = story("Alpha")
        first["summary_or_snippet"] = "Alpha introduced a new method used by 35K users."
        reply = {
            "items": [{
                "event_id": "W1",
                "headline": "Alpha 新方法服務咗 3.5萬名用戶",
                "summary": "團隊交代新方法服務咗 3.5萬名用戶。",
                "detail": "研究用另一套條件測試，結果同樣服務咗 3.5萬名用戶。",
            }]
        }
        with (
            patch("feedroom.weekly_writer.source_evidence", return_value=evidence(first)),
            patch("feedroom.weekly_writer._complete_weekly", return_value=reply) as model,
        ):
            draft = write_weekly_draft([([first], True)], start=START, cutoff=CUTOFF)

        self.assertIsNotNone(draft)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(draft.cards[0].summary, reply["items"][0]["summary"])

    def test_final_draft_keeps_valid_stories_and_drops_invalid_stories(self):
        first, second = story("Alpha"), story("Bravo")
        valid = {
            "event_id": "W1", "headline": "Alpha 發布研究",
            "summary": "團隊交代研究方法。", "detail": None,
        }
        invalid = {
            "event_id": "W2", "headline": "Bravo 更新研究",
            "summary": "團隊交代另一項方法。", "detail": "not a Cantonese sentence",
        }
        with (
            patch("feedroom.weekly_writer.source_evidence", side_effect=[evidence(first), evidence(second)]),
            patch("feedroom.weekly_writer._complete_weekly", side_effect=[
                {"items": [invalid]}, {"items": [valid, invalid]},
            ]) as model,
        ):
            draft = write_weekly_draft([([first], True), ([second], True)], start=START, cutoff=CUTOFF)

        self.assertIsNotNone(draft)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(draft.source_urls, (first["url"],))

    def test_selects_at_most_three_stories_and_one_supplement(self):
        stories = [story("Alpha", score=12), story("Bravo", score=11), story("Charlie", score=10)]
        supplement = story("Supplement", score=20, source="Supplement")
        reply = {"items": [
            {"event_id": "W1", "headline": "Alpha 發布新方法", "summary": "團隊交代新方法。", "detail": None},
            {"event_id": "W2", "headline": "Bravo 更新系統", "summary": "團隊交代系統更新。", "detail": None},
            {"event_id": "W4", "headline": "Supplement 補充研究", "summary": "來源補充研究細節。", "detail": None},
        ]}
        with (
            patch("feedroom.weekly_writer.source_evidence", side_effect=lambda item, *_args, **_kw: evidence(item)),
            patch("feedroom.weekly_writer._complete_weekly", return_value=reply) as model,
        ):
            draft = write_weekly_draft(
                [([stories[0]], True), ([stories[1]], True), ([stories[2]], True), ([supplement], False)],
                start=START,
                cutoff=CUTOFF,
            )

        payload = model.call_args.args[0]
        self.assertEqual(len(payload["events"]), 4)
        self.assertEqual([event["event_id"] for event in payload["events"]], ["W1", "W2", "W3", "W4"])
        self.assertEqual(len(draft.cards), 3)

    def test_returns_none_when_a_shortlisted_story_has_no_evidence(self):
        old = story("Old", day="2026-11-01")
        with patch("feedroom.weekly_writer.source_evidence", return_value={
            **evidence(old), "snippet": "", "article_excerpt": "",
        }), patch("feedroom.weekly_writer._complete_weekly") as model:
            self.assertIsNone(write_weekly_draft([([old], True)], start=START, cutoff=CUTOFF))
        model.assert_not_called()

    def test_retries_malformed_card_summaries(self):
        primary = story("Alpha")
        alternate = story("Alpha alternate", source="Alternate")
        alternate["summary_or_snippet"] = "The method only works offline and achieves 95%."
        dated = story("Dated", day="2026-11-19T05:22:00Z")
        valid = {"event_id": "W1", "headline": "Alpha 推出新方法", "summary": "團隊交代新方法。", "detail": None}
        for group, malformed in (([primary], "結果有 95%"), ([primary, alternate], "結果有 95%"),
                                 ([dated], "團隊將部署時間減少 22 日")):
            replies = [{"items": [{**valid, "summary": malformed}]}, {"items": [valid]}]
            with (self.subTest(group=[item["title"] for item in group]),
                  patch.object(ArticleReader, "text", return_value=""),
                  patch("feedroom.weekly_writer._complete_weekly", side_effect=replies) as model):
                draft = write_weekly_draft([(group, True)], start=START, cutoff=CUTOFF)
                self.assertEqual(model.call_count, 2)
                self.assertEqual(draft.cards[0].summary, valid["summary"])
                payload, feedback = model.call_args.args
                self.assertIn("complete summary sentences", feedback)
                event = payload["events"][0]
                self.assertEqual(event["primary_source"]["url"], group[0]["url"])
                self.assertNotIn("only works offline", json.dumps(event))

    def test_long_source_urls_stay_out_of_the_caption(self):
        stories = [candidate("Example", f"Topic {index}", f"https://example.com/{index}/" + "x" * 135,
                             "2026-11-19", "The report explains a new method.", 8, section="latest") for index in range(3)]
        reply = {"items": [{"event_id": f"W{index}", "headline": f"{headline}嘅新研究",
                            "summary": "研究員公布評測方法。", "detail": "團隊公開測試條件。"}
                           for index, headline in enumerate(("甲", "乙", "丙"), 1)]}
        with (patch.object(ArticleReader, "text", return_value=""),
              patch("feedroom.weekly_writer._complete_weekly", return_value=reply) as model):
            draft = write_weekly_draft([([item], index < 2) for index, item in enumerate(stories)], start=START, cutoff=CUTOFF)

        self.assertEqual(draft.source_urls, tuple(item["url"] for item in stories))
        self.assertEqual(len(draft.cards), 6)
        self.assertIn(stories[2]["id"], draft.related_ids)
        self.assertNotIn("https://", draft.text)
        self.assertNotIn("source_link_chars", model.call_args.args[0]["events"][0])
        model.assert_called_once()

    def test_a_source_link_that_does_not_fit_in_the_reply_is_skipped(self):
        huge = candidate("Example", "Huge link", "https://example.com/" + "x" * 500,
                         "2026-11-19", "The report explains a new method.", 8, section="latest")
        short = candidate("Example", "Short link", "https://example.com/short",
                          "2026-11-19", "The report explains a new method.", 8, section="latest")
        reply = {"items": [
            {"event_id": "W1", "headline": "甲項研究", "summary": "研究員公布評測方法。", "detail": None},
            {"event_id": "W2", "headline": "乙項研究", "summary": "團隊公開測試條件。", "detail": None},
        ]}
        with (patch.object(ArticleReader, "text", return_value=""),
              patch("feedroom.weekly_writer._complete_weekly", return_value=reply)):
            draft = write_weekly_draft([([huge], True), ([short], True)], start=START, cutoff=CUTOFF)
        self.assertEqual(draft.source_urls, (short["url"],))
        self.assertNotIn("https://", draft.text)

    def test_supplement_primary_can_be_read_after_eight_daily_candidates_are_shortlisted(self):
        def article(index):
            return candidate("OpenAI", f"Topic {index}", f"https://openai.com/index/topic-{index}",
                             "2026-11-19", "", 8, section="latest")

        with (patch.object(ArticleReader, "fetch", return_value=b"User-agent: *\nDisallow:"),
              patch.object(ArticleReader, "_article_page", return_value=b"Article body") as fetch_article,
              patch("feedroom.evidence.extract", return_value="Source explains the method. " * 30),
              patch("feedroom.weekly_writer._complete_weekly", return_value={"items": []}) as model):
            write_weekly_draft([([article(index)], index < 8) for index in range(9)], start=START, cutoff=CUTOFF)

        self.assertEqual(fetch_article.call_count, 8)
        self.assertTrue(any(not event["daily_backed"] for event in model.call_args.args[0]["events"]))

    def test_three_summary_sentences_are_allowed_for_a_weekly_story(self):
        summary = "研究員公開測試條件。團隊測試三款工具。報告列出限制。"
        reply = {"items": [{"event_id": "W1", "headline": "團隊推出新方法", "summary": summary, "detail": None}]}
        with patch("feedroom.weekly_writer._complete_weekly", return_value=reply) as model:
            draft = write_weekly_draft([([story("Alpha")], True)], start=START, cutoff=CUTOFF)
        model.assert_called_once()
        self.assertEqual(draft.cards[0].summary, summary)

    def test_rejects_invalid_weekly_selections(self):
        labels = ("Alpha", "Bravo", "Charlie", "Delta")
        cases = (
            (
                "repeat headline",
                [([story("Alpha")], True)],
                {"items": [{"event_id": "W1", "headline": "團隊推出新方法！",
                            "summary": "團隊推出新方法。", "detail": None}]},
                "add a concrete detail",
            ),
            (
                "question",
                [([story("Alpha")], True)],
                {"items": [{"event_id": "W1", "headline": "團隊推出新方法",
                            "summary": "點解值得留意？", "detail": None}]},
                "no question",
            ),
            (
                "too many stories",
                [([story(label)], True) for label in labels],
                {"items": [{"event_id": f"W{index}", "headline": f"{label} 發布研究",
                             "summary": "團隊交代研究方法。", "detail": None}
                            for index, label in enumerate(labels, 1)]},
                "at most 3 weekly stories",
            ),
        )
        for label, groups, reply, error in cases:
            with self.subTest(case=label), patch("feedroom.weekly_writer._complete_weekly", return_value=reply) as model:
                if label in {"question", "repeat headline"}:
                    self.assertIsNone(write_weekly_draft(groups, start=START, cutoff=CUTOFF))
                    self.assertIn(error, model.call_args.args[1])
                else:
                    with self.assertRaisesRegex(EditorialError, error):
                        write_weekly_draft(groups, start=START, cutoff=CUTOFF)
                self.assertEqual(model.call_count, 2)
