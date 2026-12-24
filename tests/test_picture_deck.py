"""Decks exported as pictures: every slide must be read, or the run must stop.

A 39-slide picture deck once came out as one garbled slide: only 14 slides could be
sent to the model, those calls failed, and the page was built from leftovers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from src.ai.anthropic_provider import AnthropicProvider
from src.ai.base import AIStepError
from src.ai.prompts import SLIDE_VISION_PROMPT, STRUCTURE_PROMPT, SUMMARY_PROMPT
from src.analysis.deck_analyzer import _infer_company_name
from src.config import SAMPLE_DECK, PipelineConfig
from src.ingestion.document import DeckDocument, SlideContent
from src.pipeline import generate_executive_summary
from tests.test_model_page import DRAFT, REVIEW, STRUCTURE

COPIES = 3  # 36 slides, longer than the old limit of 14


@pytest.fixture(scope="module")
def picture_deck(tmp_path_factory) -> tuple[Path, list[str]]:
    """The sample deck as images with no text layer, plus the text of each slide."""
    path = tmp_path_factory.mktemp("pictures") / "deck.pdf"
    texts: list[str] = []
    with pymupdf.open(SAMPLE_DECK) as source, pymupdf.open() as out:
        for _ in range(COPIES):
            for page in source:
                texts.append(page.get_text())
                new = out.new_page(width=page.rect.width, height=page.rect.height)
                new.insert_image(new.rect, pixmap=page.get_pixmap(dpi=50))
        out.set_metadata({"title": "Pitcher Name"})
        out.save(path)
    return path, texts


def _run(monkeypatch, tmp_path: Path, deck: Path, texts: list[str], fail=lambda n: False):
    seen: list[int] = []

    def create(system, messages, **_):
        if system == SLIDE_VISION_PROMPT:
            number = int(re.match(r"Slide (\d+)\.", messages[0]["content"][1]["text"]).group(1))
            seen.append(number)
            if fail(number):
                raise ValueError("unreadable")
            payload = {"slide": number, "text": texts[number - 1], "metrics": [],
                       "confidence": 0.9}
        else:
            payload = {STRUCTURE_PROMPT: STRUCTURE, SUMMARY_PROMPT: DRAFT}.get(system, REVIEW)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(payload))],
            stop_reason="end_turn", usage=None,
        )

    original = AnthropicProvider.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self._client = SimpleNamespace(messages=SimpleNamespace(create=create))

    monkeypatch.setattr(AnthropicProvider, "__init__", init)
    result = generate_executive_summary(PipelineConfig(
        deck_path=deck, output_dir=tmp_path, api_key_override="test-key",
    ))
    return result, seen


def test_every_picture_slide_is_read(monkeypatch, tmp_path, picture_deck) -> None:
    deck, texts = picture_deck
    result, seen = _run(monkeypatch, tmp_path, deck, texts)
    assert sorted(seen) == list(range(1, len(texts) + 1))
    assert result.company_name == "BrightFurrow Analytics"
    with pymupdf.open(result.pdf_path) as doc:
        text = " ".join(doc[0].get_text().split())
    for heading in ("Key Facts", "Target Markets", "Projected Financials",
                    "Financing Opportunity", "Key Management Team", "Investment Thesis"):
        assert heading in text
    assert "Pitcher Name" not in text and "PITCHER NAME" not in text


def test_a_few_unread_slides_are_reported(monkeypatch, tmp_path, picture_deck) -> None:
    deck, texts = picture_deck
    result, _ = _run(monkeypatch, tmp_path, deck, texts, fail=lambda n: n in (30, 31))
    assert any("30, 31" in w for w in result.ai_warnings)
    assert result.outcome == "Review"


def test_a_mostly_unread_deck_stops_the_run(monkeypatch, tmp_path, picture_deck) -> None:
    deck, texts = picture_deck
    with pytest.raises(AIStepError, match="slides are pictures"):
        _run(monkeypatch, tmp_path, deck, texts, fail=lambda n: n > 5)
    assert not list(tmp_path.glob("*.pdf"))


@pytest.mark.parametrize("title", ["Pitcher Name", "Company Name", "Untitled deck",
                                   "PowerPoint Presentation", "[Company Name]"])
def test_template_titles_are_not_company_names(title: str) -> None:
    deck = DeckDocument(source_path="d.pdf", source_format="pdf", slide_count=1,
                        slides=[SlideContent(slide=1, title=title)], metadata={"title": title})
    assert _infer_company_name(deck)[0] is None
