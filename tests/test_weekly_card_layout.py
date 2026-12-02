import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from feedroom.briefing import Card
from feedroom.card_render import _render_card, render_cards


PLAYWRIGHT_AVAILABLE = importlib.util.find_spec("playwright") is not None


@skipUnless(PLAYWRIGHT_AVAILABLE, "Playwright is required for card layout tests")
class WeeklyCardLayoutTests(TestCase):
    def test_paired_weekly_cards_keep_headline_font_and_position(self):
        headline = "研究團隊發布新版工具評估跨語言模型喺長文本推理同實務情境嘅表現"
        short_summary = "團隊推出新版工具，協助研究員比較模型表現及實際應用啦。"
        long_summary = (
            "研究團隊詳細說明新版工具嘅設計、評估流程、跨語言測試結果，同埋喺長文本推理、資料分析及真實業務情境中觀察到嘅限制。"
            "研究亦比較唔同模型喺速度、準確度、成本同穩定性方面嘅差異，並提出後續驗證方向，方便研究員按需要選擇合適方法。"
            "測試資料涵蓋多種語言同任務，團隊會持續更新基準，方便日後比較結果。"
        )
        self.assertEqual(len(headline), 31)
        self.assertEqual(len(short_summary), 27)
        self.assertGreaterEqual(len(long_summary), 140)
        self.assertLessEqual(len(long_summary), 150)

        cards = (
            Card(headline, short_summary, "研究團隊", "2026-11-20", "https://example.com/story"),
            Card(headline, long_summary, "研究團隊", "2026-11-20", "https://example.com/story"),
        )

        metrics = []

        def capture_headline(page, item, destination, **kwargs):
            _render_card(page, item, destination, **kwargs)
            metrics.append(page.locator(".headline").evaluate(
                """element => {
                    const box = element.getBoundingClientRect();
                    return {fontSize: getComputedStyle(element).fontSize, x: box.x, y: box.y};
                }"""
            ))

        with (TemporaryDirectory() as temporary_directory,
              patch("feedroom.card_render._render_card", side_effect=capture_headline)):
            paths = render_cards(cards, Path(temporary_directory) / "cards", weekly=True)
            self.assertEqual([path.name for path in paths], ["01.png", "02.png"])

        self.assertEqual(metrics[0]["fontSize"], metrics[1]["fontSize"], metrics)
        self.assertAlmostEqual(metrics[0]["x"], metrics[1]["x"], places=3, msg=metrics)
        self.assertAlmostEqual(metrics[0]["y"], metrics[1]["y"], places=3, msg=metrics)

    def test_render_labels_editions_resets_optional_fields_and_keeps_markup_literal(self):
        cards = (
            Card("第一 <b>標題</b>", "摘要 <em>文字</em>", "研究團隊", "2026-11-20", "https://example.com/one"),
            Card("第二 <i>標題</i>", None, "另一來源", None, "https://example.com/two"),
        )
        observed = []

        def capture(page, item, destination, **kwargs):
            _render_card(page, item, destination, **kwargs)
            observed.append((page.locator(".card").get_attribute("data-edition"),
                             page.locator(".edition-label").text_content(),
                             page.locator(".headline").text_content(),
                             page.locator(".summary").text_content(),
                             page.locator(".summary").is_hidden(),
                             page.locator(".metadata-date").text_content(),
                             page.locator(".dated").is_hidden(),
                             page.locator(".metadata-source strong").text_content()))

        with TemporaryDirectory() as temporary_directory, patch("feedroom.card_render._render_card", side_effect=capture):
            root = Path(temporary_directory)
            render_cards(cards, root / "daily")
            render_cards((cards[0],), root / "weekly", weekly=True)

        self.assertEqual(observed, [
            ("daily", "每日 AI 摘要", "第一 <b>標題</b>", "摘要 <em>文字</em>", False, "2026-11-20", False, "研究團隊"),
            ("daily", "每日 AI 摘要", "第二 <i>標題</i>", "", True, "", True, "另一來源"),
            ("weekly", "一週回看", "第一 <b>標題</b>", "摘要 <em>文字</em>", False, "2026-11-20", False, "研究團隊"),
        ])
