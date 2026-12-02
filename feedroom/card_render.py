"""Render structured digest cards as 1080 by 1350 PNG files."""

from itertools import groupby
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .briefing import Card


CARD_WIDTH = 1080
CARD_HEIGHT = 1350
_DATE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})")
ASSETS = Path(__file__).with_name("card_assets")


def _load_and_fit_card(page, item: Card, *, headline_size: int | None = None) -> int:
    """Populate the template with literal text and shrink the card to fit."""
    date = (item.source_date or "").strip()
    if match := _DATE.match(date):
        date = match[1]
    result = page.evaluate(
        """
        async ([title, description, source, date, headlineSize]) => {
          const card = document.querySelector('.card');
          const story = card.querySelector('.story');
          const headline = story.querySelector('.headline');
          const summary = story.querySelector('.summary');
          const metadata = card.querySelector('.metadata');
          const time = metadata.querySelector('time');
          time.textContent = time.dateTime = date;
          metadata.querySelector('.dated').hidden = !date;
          metadata.querySelector('strong').textContent = source;
          summary.textContent = description;
          summary.hidden = !description;
          summary.style.fontSize = metadata.style.fontSize = '';
          headline.style.fontSize = headlineSize === null ? '' : `${headlineSize}px`;
          const weekly = card.dataset.edition === 'weekly';
          const segmenter = new Intl.Segmenter('zh-HK', { granularity: 'word' });
          headline.replaceChildren(...Array.from(segmenter.segment(title), ({ segment }) => {
            if (!/^\\p{Script=Han}{2,}$/u.test(segment)) return document.createTextNode(segment);
            const word = document.createElement('span');
            word.className = 'headline-word';
            word.textContent = segment;
            return word;
          }));
          await document.fonts.ready;
          const sizes = { headline: headlineSize ?? 97, summary: description ? 50 : 0, metadata: 38 };
          const cardBox = card.getBoundingClientRect();
          const elements = card.querySelectorAll('.brand, .story, .headline, .summary:not([hidden]), .brand-mark, .metadata');
          const contained = () => Array.from(elements).every(element => {
            const box = element.getBoundingClientRect();
            return box.top >= cardBox.top - 1 && box.bottom <= cardBox.bottom + 1 &&
              box.left >= cardBox.left - 1 && box.right <= cardBox.right + 1;
          });
          for (;;) {
            const inside = contained();
            if (inside && story.scrollHeight <= story.clientHeight + 1) return sizes.headline;
            if (!inside && sizes.metadata > 26) {
              sizes.metadata -= 2;
              metadata.style.fontSize = `${sizes.metadata}px`;
            } else if (headlineSize === null && sizes.headline > 57 && (!weekly || sizes.summary <= 42)) {
              sizes.headline -= 4;
              headline.style.fontSize = `${sizes.headline}px`;
            } else if (sizes.summary > 32) {
              sizes.summary -= 2;
              summary.style.fontSize = `${sizes.summary}px`;
            } else {
              return null;
            }
          }
        }
        """,
        [item.headline.strip(), (item.summary or "").strip(), item.source_name.strip(), date, headline_size],
    )
    if result is None:
        raise ValueError("Card text does not fit within 1080 × 1350 after font-size adjustment.")
    return result


def _render_card(page, item: Card, destination: Path, *, headline_size: int | None = None) -> None:
    _load_and_fit_card(page, item, headline_size=headline_size)
    page.locator(".card").screenshot(path=str(destination), type="png")
    if destination.stat().st_size == 0:
        raise OSError(f"Renderer created an empty image: {destination}")


def render_cards(cards: tuple[Card, ...], output_dir: Path, *, weekly: bool = False) -> tuple[Path, ...]:
    """Render one image per card in order and atomically finalize the batch.

    ``output_dir`` must not exist. Existing files and batches are never replaced.
    The Playwright import is intentionally delayed until cards are requested.
    """

    cards = tuple(cards)
    if not cards:
        raise ValueError("Render at least one card.")
    output_dir = Path(output_dir)
    if output_dir.exists():
        raise FileExistsError(f"Card output directory already exists: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)

    try:
        from playwright.sync_api import Error as PlaywrightError, sync_playwright
    except ImportError as error:
        raise ValueError("Install feedroom[cards] to render cards with Playwright.") from error

    with TemporaryDirectory(prefix=f".{output_dir.name}.tmp-", dir=output_dir.parent) as temporary:
        temp_dir = Path(temporary)
        browser_path = os.environ.get("FEEDROOM_BROWSER_PATH", "").strip() or None
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(headless=True, executable_path=browser_path)
            except Exception as error:
                raise ValueError(
                    "Unable to launch Chromium. Install feedroom[cards] browsers or set "
                    "FEEDROOM_BROWSER_PATH to a trusted Chromium executable."
                ) from error

            try:
                paths = []
                page = browser.new_page(viewport={"width": CARD_WIDTH, "height": CARD_HEIGHT}, device_scale_factor=1)
                assets = [ASSETS / name for name in ("card.html", "cards.css", "brand.webp")]
                for asset in assets:
                    if not asset.is_file():
                        raise OSError(f"Feedroom card assets are unavailable: {asset}")
                allowed = {asset.as_uri() for asset in assets}
                page.route("**/*", lambda route: route.continue_() if route.request.url in allowed else route.abort())
                page.goto(assets[0].as_uri())
                if not page.evaluate("getComputedStyle(document.querySelector('.card')).display === 'flex' && "
                                     "document.querySelector('.brand-mark').naturalWidth"):
                    raise OSError("Feedroom card assets are unavailable.")
                if weekly:
                    page.locator(".card").evaluate("card => card.dataset.edition = 'weekly'")
                    page.locator(".edition-label").evaluate("label => label.textContent = '一週回看'")
                    groups = (group for _, group in groupby(cards, key=lambda card: (card.source_url, card.headline)))
                else:
                    groups = ((card,) for card in cards)
                for group in groups:
                    group = tuple(group)
                    headline_size = min(_load_and_fit_card(page, item) for item in group) if len(group) > 1 else None
                    for item in group:
                        path = output_dir / f"{len(paths) + 1:02d}.png"
                        paths.append(path)
                        _render_card(page, item, temp_dir / path.name, headline_size=headline_size)
            except PlaywrightError as error:
                card_label = f" {len(paths):02d}" if paths else ""
                raise ValueError(f"Unable to render card{card_label}: {error}") from error
            finally:
                browser.close()

        try:
            output_dir.mkdir()
        except FileExistsError as error:
            raise FileExistsError(f"Card output path appeared while rendering: {output_dir}") from error
        try:
            temp_dir.replace(output_dir)
        except OSError:
            if output_dir.is_dir() and not any(output_dir.iterdir()):
                output_dir.rmdir()
            raise
        return tuple(paths)
