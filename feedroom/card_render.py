"""Render structured digest cards as 1080 by 1350 PNG files."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from pathlib import Path
import re
from subprocess import DEVNULL, CalledProcessError, TimeoutExpired, run
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from .briefing import Card

if TYPE_CHECKING:
    from PIL.Image import Image as PillowImage


CARD_WIDTH = 1080
CARD_HEIGHT = 1350
_CARD_PADDING = 79
_TEXT_WIDTH = CARD_WIDTH - (_CARD_PADDING * 2)
_DAILY_STORY_TOP = 264
_WEEKLY_STORY_TOP = 364
_STORY_BOTTOM = CARD_HEIGHT - _CARD_PADDING - 50
_STORY_GAP = 43
_HIGHLIGHT_SUMMARY_GAP = 66
_DATE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})")
ASSETS = Path(__file__).with_name("card_assets")
_INK = "#17161a"
_DAILY_PAPER = "#eee8db"
_ACCENT = "#99442b"
_DAILY_QUIET = "#524c44"
_WEEKLY_PAPER = "#e7ebdf"
_WEEKLY_QUIET = "#3e4b40"
_FONT = "Noto Sans CJK HK"
_TEXT_TIMEOUT = 10


@dataclass
class _CardLayout:
    headline: PillowImage
    summary: PillowImage | None
    metadata: PillowImage
    headline_size: int
    height: int


class _NativeRenderer:
    """Compose Pango text layers and Pillow images without a browser runtime."""

    def __init__(self, text_path: Path, *, legacy_daily: bool = False):
        self.legacy_daily = legacy_daily
        try:
            from PIL import Image, ImageChops, ImageDraw, ImageEnhance
        except ImportError as error:
            raise ValueError("Install feedroom[cards] to render cards with Pango and Pillow.") from error

        self.Image = Image
        self.ImageChops = ImageChops
        self.ImageDraw = ImageDraw
        self.ImageEnhance = ImageEnhance
        self.text_path = text_path
        logo_path = ASSETS / "brand.webp"
        if not logo_path.is_file():
            raise OSError(f"Feedroom card assets are unavailable: {logo_path}")
        with Image.open(logo_path) as image:
            self.logo = image.convert("RGB")

    def text_layer(
        self,
        text: str,
        *,
        size: int,
        color: str,
        weight: str = "",
        width: int | None = None,
        spacing: int = 0,
    ) -> PillowImage | None:
        if not text:
            return None
        font = f"{_FONT} {weight} {size}".strip()
        command = [
            "pango-view",
            "--no-display",
            "--pixels",
            "--margin=0",
            "--language=zh-hk",
            "--background=transparent",
            f"--foreground={color}",
            f"--font={font}",
            f"--spacing={spacing}",
            f"--text={text}",
            f"--output={self.text_path}",
        ]
        if width is not None:
            command.extend((f"--width={width}", "--wrap=word-char"))
        self.text_path.unlink(missing_ok=True)
        try:
            run(command, check=True, stdout=DEVNULL, stderr=DEVNULL, timeout=_TEXT_TIMEOUT)
        except FileNotFoundError as error:
            raise ValueError("Install the Pango tools (pango-view) to render cards.") from error
        except (CalledProcessError, OSError, TimeoutExpired, ValueError) as error:
            raise ValueError("Unable to render card text with Pango.") from error

        try:
            with self.Image.open(self.text_path) as rendered:
                image = rendered.convert("RGBA")
                bounds = image.getbbox()
                return image.crop(bounds) if bounds else None
        except (OSError, ValueError) as error:
            raise ValueError("Pango created an invalid card text image.") from error

    @staticmethod
    def _date(value: str | None) -> str:
        value = (value or "").strip()
        match = _DATE.match(value)
        return match[1] if match else value

    def _layout(self, item: Card, *, weekly: bool, headline_size: int | None = None) -> _CardLayout:
        quiet = _WEEKLY_QUIET if weekly else _DAILY_QUIET
        current_headline_size = headline_size or 97
        summary_size = 50
        metadata_size = 38
        max_height = _STORY_BOTTOM - (_WEEKLY_STORY_TOP if weekly else _DAILY_STORY_TOP)
        date = self._date(item.source_date)
        source = f"來源 {item.source_name.strip()}"
        attribution = f"{date} · {source}" if date else source
        # Only one size changes per pass. Reuse the other two layers for this layout.
        layer = lru_cache(maxsize=3)(self.text_layer)
        while True:
            headline = layer(
                item.headline.strip(), size=current_headline_size, weight="Bold",
                color=_INK, width=_TEXT_WIDTH,
            )
            summary = layer(
                (item.summary or "").strip(), size=summary_size, color=quiet,
                width=_TEXT_WIDTH, spacing=12,
            )
            metadata = layer(attribution, size=metadata_size, color=quiet, width=755)
            if headline is None:
                raise ValueError("Card headline cannot be empty.")
            height = headline.height + (_STORY_GAP + summary.height if summary is not None else 0)
            metadata_fits = metadata is not None and metadata.height <= 70
            if metadata_fits and height <= max_height:
                return _CardLayout(headline, summary, metadata, current_headline_size, height)
            if not metadata_fits and metadata_size > 26:
                metadata_size -= 2
            elif headline_size is None and current_headline_size > 57 and (
                not weekly or summary_size <= 42
            ):
                current_headline_size -= 4
            elif summary_size > 32:
                summary_size -= 2
            else:
                raise ValueError("Card text does not fit within 1080 × 1350 after font-size adjustment.")

    def _compose(self, layout: _CardLayout, *, weekly: bool) -> PillowImage:
        paper = _WEEKLY_PAPER if weekly else _DAILY_PAPER
        canvas = self.Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), paper)
        drawer = self.ImageDraw.Draw(canvas)
        logo = self.logo
        if weekly:
            logo = self.ImageChops.multiply(
                self.ImageEnhance.Brightness(logo).enhance(1.18),
                self.Image.new("RGB", logo.size, paper),
            )
        canvas.paste(logo, (866, 79))
        brand = self.text_layer("untitledagent", size=34, weight="Bold", color=paper)
        if brand is None:
            raise OSError("Card header could not be rendered.")
        pill_right = 97 + brand.width + 18
        drawer.rounded_rectangle((79, 79, pill_right, 136), radius=14, fill=_INK)
        canvas.paste(brand, (97, 93), brand)
        if weekly or self.legacy_daily:
            label = "一週回看" if weekly else "每日 AI 摘要"
            edition = self.text_layer(label, size=42, weight="Bold", color=_INK)
            if edition is None:
                raise OSError("Card header could not be rendered.")
            canvas.paste(edition, (pill_right + 24, 88), edition)
        canvas.paste(layout.metadata, (79, 159), layout.metadata)
        story_top = _WEEKLY_STORY_TOP if weekly else (_DAILY_STORY_TOP + _STORY_BOTTOM - layout.height) // 2
        canvas.paste(layout.headline, (79, story_top), layout.headline)
        if layout.summary is not None:
            canvas.paste(layout.summary, (79, story_top + layout.headline.height + _STORY_GAP), layout.summary)
        return canvas

    def _highlight_title(self, headline: str) -> tuple[PillowImage, PillowImage, int]:
        """Fit both editorial lines at one size without breaking a phrase."""
        lines = headline.split("\n")
        if len(lines) != 2 or not all(line.strip() for line in lines):
            raise ValueError("A highlight card needs two non-empty lines.")
        size = 83
        while size >= 40:
            lead = self.text_layer(lines[0], size=size, weight="Bold", color=_INK)
            focus = self.text_layer(lines[1], size=size, weight="Bold", color=_ACCENT)
            if lead is None or focus is None:
                raise ValueError("Card title could not be rendered.")
            width = max(lead.width, focus.width)
            if width <= _TEXT_WIDTH:
                return lead, focus, size // 3
            size = min(size - 1, size * _TEXT_WIDTH // width)
        raise ValueError("Card title is too wide for two lines.")

    def _highlight_summary(self, text: str, max_height: int) -> PillowImage:
        # Keep model identifiers and paired status codes intact on the card.
        text = re.sub(r"(?<=[A-Za-z0-9])-(?=[A-Za-z0-9])", "‑", text)
        text = re.sub(r"(?<=[A-Za-z0-9_])([／/])(?=[A-Za-z0-9_])", "\u2060" + r"\1" + "\u2060", text)
        for font_size in range(48, 31, -2):
            summary = self.text_layer(text, size=font_size, color="#433f39",
                                      width=_TEXT_WIDTH, spacing=font_size // 3)
            if not summary or summary.width > _TEXT_WIDTH or summary.height > max_height:
                continue
            # Avoid a final line containing only one or two characters.
            if font_size > 32 and summary.height > 2 * font_size:
                tail = summary.crop((0, summary.height - font_size, summary.width, summary.height))
                if tail.getbbox()[2] < _TEXT_WIDTH // 4:
                    continue
            return summary
        raise ValueError("Card summary does not fit.")

    def _highlight(self, item: Card) -> PillowImage:
        lead, focus, gap = self._highlight_title(item.headline)
        height = lead.height + gap + focus.height
        summary = None
        if item.summary:
            summary = self._highlight_summary(item.summary, 900 - height - _HIGHLIGHT_SUMMARY_GAP)
            height += _HIGHLIGHT_SUMMARY_GAP + summary.height

        canvas = self.Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), _DAILY_PAPER)
        draw = self.ImageDraw.Draw(canvas)
        left, right = _CARD_PADDING, CARD_WIDTH - _CARD_PADDING
        brand = self.text_layer("untitledagent", size=43, weight="Bold", color=_INK)
        if brand is None:
            raise OSError("Card header could not be rendered.")
        draw.rectangle((left, 104, left + 10, 147), fill=_ACCENT)
        canvas.paste(brand, (left + 34, 126 - brand.height // 2), brand)
        canvas.paste(self.logo.resize((108, 108)), (right - 108, 72))
        y = 670 - height // 2
        canvas.paste(lead, (left, y), lead)
        y += lead.height + gap
        canvas.paste(focus, (left, y), focus)
        if summary:
            canvas.paste(summary, (left, y + focus.height + _HIGHLIGHT_SUMMARY_GAP), summary)

        draw.line((left, 1187, right, 1187), fill="#b3a99b", width=2)
        date = self.text_layer(self._date(item.source_date), size=34, color=_DAILY_QUIET)
        if date:
            canvas.paste(date, (right - date.width, 1248 - date.height // 2), date)
        available = _TEXT_WIDTH - (date.width + 36 if date else 0)
        for font_size in (34, 30, 26):
            source = self.text_layer(item.source_name, size=font_size, weight="Bold",
                                     width=available, color=_DAILY_QUIET)
            if source and source.height <= 90 and source.width <= available:
                canvas.paste(source, (left, 1248 - source.height // 2), source)
                return canvas
        raise ValueError("Card source does not fit in the footer.")

    def render(
        self, item: Card, destination: Path, *, weekly: bool, headline_size: int | None = None,
    ) -> None:
        if not weekly and not self.legacy_daily and "\n" in item.headline:
            canvas = self._highlight(item)
        else:
            layout = self._layout(item, weekly=weekly, headline_size=headline_size)
            canvas = self._compose(layout, weekly=weekly)
        canvas.save(destination, format="PNG")
        if destination.stat().st_size == 0:
            raise OSError(f"Renderer created an empty image: {destination}")


def render_cards(cards: tuple[Card, ...], output_dir: Path, *, weekly: bool = False,
                 legacy_daily: bool = False) -> tuple[Path, ...]:
    """Render one image per card in order and atomically finalize the batch."""
    cards = tuple(cards)
    if not cards:
        raise ValueError("Render at least one card.")
    output_dir = Path(output_dir)
    if output_dir.exists():
        raise FileExistsError(f"Card output directory already exists: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(prefix=f".{output_dir.name}.tmp-", dir=output_dir.parent) as temporary:
        work = Path(temporary)
        staging = work / "cards"
        staging.mkdir()
        renderer = _NativeRenderer(work / "text.png", legacy_daily=legacy_daily)
        paths = []
        if weekly:
            groups = (
                tuple(group)
                for _, group in groupby(cards, key=lambda card: (card.source_url, card.headline))
            )
        else:
            groups = ((card,) for card in cards)
        for group in groups:
            shared_size = None
            if len(group) > 1:
                shared_size = min(renderer._layout(card, weekly=weekly).headline_size for card in group)
            for item in group:
                path = staging / f"{len(paths) + 1:02d}.png"
                renderer.render(item, path, weekly=weekly, headline_size=shared_size)
                paths.append(output_dir / path.name)

        try:
            output_dir.mkdir()
        except FileExistsError as error:
            raise FileExistsError(f"Card output path appeared while rendering: {output_dir}") from error
        try:
            staging.replace(output_dir)
        except OSError:
            if output_dir.is_dir() and not any(output_dir.iterdir()):
                output_dir.rmdir()
            raise
        return tuple(paths)
