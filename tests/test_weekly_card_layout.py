import importlib.util
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from feedroom.briefing import Card
from feedroom.card_render import _NativeRenderer, render_cards


NATIVE_RENDERER_AVAILABLE = (
    importlib.util.find_spec("PIL") is not None and shutil.which("pango-view") is not None
)


@skipUnless(NATIVE_RENDERER_AVAILABLE, "Pango and Pillow are required for card layout tests")
class NativeCardLayoutTests(TestCase):
    def test_daily_and_weekly_cards_are_1080_by_1350_pngs(self):
        from PIL import Image

        cards = (
            Card(
                "研究團隊發布新版工具評估跨語言模型喺長文本推理同實務情境嘅表現 🤖",
                "研究團隊詳細說明新版工具嘅設計、評估流程、跨語言測試結果，同埋後續驗證方向。",
                "研究團隊 · 한글",
                "2026-11-20",
                "https://example.com/story",
            ),
            Card(
                "第二張卡帶有 literal <b>標記</b> 同罕見字𠵱",
                None,
                "另一來源",
                None,
                "https://example.com/second",
            ),
        )

        with (TemporaryDirectory() as temporary,
              patch("feedroom.card_render.run", wraps=subprocess.run) as render_text):
            root = Path(temporary)
            for weekly in (False, True):
                paths = render_cards(cards, root / ("weekly" if weekly else "daily"), weekly=weekly)
                self.assertEqual([path.name for path in paths], ["01.png", "02.png"])
                self.assertEqual(
                    sorted(path.name for path in (root / ("weekly" if weekly else "daily")).iterdir()),
                    ["01.png", "02.png"],
                )
                for path in paths:
                    self.assertGreater(path.stat().st_size, 0)
                    header = path.read_bytes()[:24]
                    self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
                    self.assertEqual(struct.unpack(">II", header[16:24]), (1080, 1350))
                    paper = (231, 235, 223) if weekly else (238, 232, 219)
                    with Image.open(path) as image:
                        self.assertGreater(len(image.crop((866, 79, 1001, 214)).getcolors(100000)), 1)
                        if not weekly:
                            self.assertEqual(image.getpixel((90, 100)), paper)
        commands = [request.args[0] for request in render_text.call_args_list]
        self.assertFalse(any("--text=每日 AI 摘要" in command for command in commands))
        self.assertEqual(sum("--text=一週回看" in command for command in commands), 2)
        self.assertFalse(any("--text=untitledagent" in command for command in commands))
        for text in ("第二張卡帶有 literal <b>標記</b> 同罕見字𠵱", "來源 另一來源"):
            self.assertTrue(any(f"--text={text}" in command for command in commands))
        self.assertFalse(any("--markup" in command for command in commands))

    def test_highlight_title_has_two_intact_lines_and_a_separate_footer(self):
        from PIL import Image

        cards = (
            Card("SageMaker 推理推薦\n邊個配置達標？", "Kimi-K3 測試結果會標明 MET／NOT_MET。",
                 "AWS Machine Learning Blog", "2026-12-18", "https://example.com/one"),
            Card("研究團隊公開廣東話語音辨識測試\n達預估上限 97%", None,
                 "研究團隊", None, "https://example.com/two"),
        )
        with TemporaryDirectory() as tmp, patch("feedroom.card_render.run", wraps=subprocess.run) as render:
            paths = render_cards(cards, Path(tmp) / "highlight")
            for path in paths:
                with Image.open(path) as image:
                    self.assertEqual(image.size, (1080, 1350))
                    self.assertEqual(image.getpixel((79, 1187)), (179, 169, 155))
                    self.assertEqual(image.getpixel((80, 120)), (238, 232, 219))
                    self.assertNotEqual(image.getpixel((944, 126)), (238, 232, 219))
                    self.assertEqual(image.getpixel((140, 126)), (238, 232, 219))
                    colors = {c for _, c in image.crop((79, 215, 1001, 1150)).getcolors(100000)}
                    self.assertIn((153, 68, 43), colors)
                    self.assertIn((23, 22, 26), colors)
                    self.assertEqual(len(image.crop((1001, 215, 1080, 1150)).getcolors()), 1)
            commands = [request.args[0] for request in render.call_args_list]
            for title in (line for card in cards for line in card.headline.splitlines()):
                calls = [cmd for cmd in commands if f"--text={title}" in cmd]
                self.assertTrue(calls)
                self.assertFalse(any("--wrap=word-char" in cmd for cmd in calls))
            self.assertFalse(any("--text=untitledagent" in command for command in commands))
            self.assertEqual(sum("--text=2026-12-18" in cmd for cmd in commands), 1)
            summary = next(arg for cmd in commands for arg in cmd if arg.startswith("--text=Kimi"))
            self.assertIn("Kimi‑K3", summary)
            self.assertIn("MET\u2060／\u2060NOT_MET", summary)

    def test_fitting_a_long_card_renders_only_the_layers_that_change(self):
        card = Card("短標題", "團隊報告咗實驗結果。" * 16, "研究團隊", None, "https://example.com/one")
        with (TemporaryDirectory() as tmp, patch("feedroom.card_render.run", wraps=subprocess.run) as render):
            render_cards((card,), Path(tmp) / "weekly", weekly=True)
        commands = [req.args[0] for req in render.call_args_list]
        summaries = [cmd for cmd in commands if f"--text={card.summary}" in cmd]
        self.assertGreater(len(summaries), 1)
        self.assertEqual(len(summaries), len(set(map(tuple, summaries))))
        self.assertEqual(sum("--text=來源 研究團隊" in cmd for cmd in commands), 1)

    def test_failed_card_leaves_no_partial_batch(self):
        cards = (
            Card("研究團隊發布新版工具", None, "來源", None, "https://example.com/one"),
            Card("", None, "來源", None, "https://example.com/two"),
        )
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(ValueError, "headline cannot be empty"):
                render_cards(cards, root / "daily")
            self.assertEqual(list(root.iterdir()), [])

    def _render_weekly(self, cards):
        observed: list[int | None] = []
        original = _NativeRenderer.render

        def capture(renderer, item, destination, *, weekly, headline_size=None):
            observed.append(headline_size)
            return original(renderer, item, destination, weekly=weekly, headline_size=headline_size)

        temporary = self.enterContext(TemporaryDirectory())
        with patch.object(_NativeRenderer, "render", capture):
            paths = render_cards(cards, Path(temporary) / "weekly", weekly=True)
        return paths, observed

    def test_weekly_cards_with_the_same_story_share_headline_size(self):
        from PIL import Image, ImageChops

        headline = "研究團隊發布新版工具評估跨語言模型喺長文本推理同實務情境嘅實測表現、限制及後續方向"
        cards = (
            Card(
                headline,
                "團隊推出新版工具，協助研究員比較模型表現。",
                "研究團隊",
                "2026-11-20",
                "https://example.com/story",
            ),
            Card(
                headline,
                "研究團隊詳細說明新版工具嘅設計、評估流程、跨語言測試結果，同埋喺長文本推理、資料分析及真實業務情境中觀察到嘅限制。研究亦比較唔同模型喺速度、準確度、成本同穩定性方面嘅差異，並提出後續驗證方向，方便研究員按需要選擇合適方法。測試資料涵蓋多種語言同任務，團隊會持續更新基準，方便日後比較結果。亦記錄已知限制及後續測試安排。",
                "研究團隊",
                "2026-11-20",
                "https://example.com/story",
            ),
        )
        paths, observed = self._render_weekly(cards)
        self.assertEqual(len(observed), 2)
        self.assertIsNotNone(observed[0])
        self.assertEqual(observed[0], observed[1])
        self.assertLess(observed[0], 97)
        with Image.open(paths[0]) as first, Image.open(paths[1]) as second:
            band = (79, 364, 1001, 460)
            self.assertGreater(len(first.crop(band).getcolors(100000)), 1)
            self.assertIsNone(ImageChops.difference(first.crop(band), second.crop(band)).getbbox())

    def test_different_stories_do_not_share_headline_size(self):
        cards = (
            Card("第一個標題", "第一個摘要。", "來源", "2026-11-20", "https://example.com/one"),
            Card("第二個標題", "第二個摘要。", "來源", "2026-11-20", "https://example.com/two"),
        )
        _, observed = self._render_weekly(cards)
        self.assertEqual(observed, [None, None])
