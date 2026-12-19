"""Shared candidate and model fixtures for daily writing and card previews."""

from feedroom.collector import candidate

COLLECTED_AT = "2026-11-19T17:00:00Z"
CARD_LINES = {"card_title": "模型評測", "card_focus": "準確率有幾高？"}
HEADLINES = ("甲項研究", "乙項研究", "丙項研究", "丁項研究", "戊項研究", "己項研究")


def story(title, url, summary):
    return candidate("Fixture", title, url, "2026-11-19T00:00:00Z", summary, 8, section="latest")


def collected(*articles):
    return {"collected_at": COLLECTED_AT, "collection_errors": [], "candidates": list(articles)}


def daily_stories(count):
    labels = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot")
    return [story(f"Research topic {labels[index]} report", f"https://example.com/{labels[index]}",
                  f"Source summary for {labels[index]}.") for index in range(count)]


def editorial(headline="研究團隊發佈新模型", body="呢個結果對實際開發工作有參考價值。", **extra):
    if "summary" in extra:
        extra = {**CARD_LINES, **extra}
    return {"items": [{"event_id": "E1", "headline": headline, "body": body, **extra}]}
