"""When a required AI step fails, the run must stop instead of shipping a stand-in page."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from src.ai.anthropic_provider import AnthropicProvider
from src.ai.base import AIStepError
from src.analysis.deck_analyzer import _find_market_size
from src.config import AVAILABLE_MODELS, DEFAULT_MODEL, PipelineConfig
from src.pipeline import generate_executive_summary

STRUCTURE = {
    "company": {"company_name": {"value": "Nimbus Freight", "source_slides": [1]}},
    "market": {"tam": {"value": "$12.5B", "source_slides": [4]}},
    "traction": {"arr": {"value": "$3.2M", "source_slides": [6]}},
    "customers": {"customer_count": {"value": "47 customers", "source_slides": [6]}},
}
DRAFT = {
    "tagline": "Freight brokerage automation for mid-market shippers",
    "corporate_summary": "Nimbus Freight automates load matching for mid-market shippers.",
    "commercial_validation": ["The company has 47 customers and $3.2M in ARR."],
}
REVIEW = {"passed": True, "issues": [], "warnings": [], "revisions": {}}


def _reply(payload, stop_reason: str = "end_turn"):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""),
                 SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason, usage=None,
    )


def _retired_model_error() -> anthropic.NotFoundError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return anthropic.NotFoundError(
        "not found", response=httpx.Response(404, request=request), body=None
    )


@pytest.fixture
def run(monkeypatch, tmp_path: Path, sample_pdf_deck: Path):
    """Run the pipeline with scripted replies: structuring, drafting, review."""

    def _run(*replies):
        queue = list(replies)

        def create(**kwargs):
            assert "temperature" not in kwargs
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        original = AnthropicProvider.__init__

        def init(self, *args, **kwargs):
            original(self, *args, **kwargs)
            self._client = SimpleNamespace(messages=SimpleNamespace(create=create))

        monkeypatch.setattr(AnthropicProvider, "__init__", init)
        return generate_executive_summary(PipelineConfig(
            deck_path=sample_pdf_deck, output_dir=tmp_path / "out",
            use_vision=False, vision_slide_budget=0, api_key_override="test-key",
        ))

    _run.output = tmp_path / "out"
    return _run


def test_default_model_is_current() -> None:
    from src.ai import anthropic_provider

    assert DEFAULT_MODEL == anthropic_provider.DEFAULT_MODEL == "claude-sonnet-5-6"
    assert DEFAULT_MODEL in AVAILABLE_MODELS


@pytest.mark.parametrize("replies, message", [
    ([_retired_model_error()], "not available"),
    ([_reply(STRUCTURE), _retired_model_error()], "not available"),
    ([_reply("", "refusal")], "declined"),
    ([_reply("not json")], "could not be read"),
    ([_reply({"market": {"tam": {"value": "$999B"}}})], "no facts"),
    ([_reply(STRUCTURE), _reply({"metrics": []})], "usable draft"),
])
def test_failed_step_stops_the_run_without_a_pdf(run, replies, message) -> None:
    with pytest.raises(AIStepError, match=message):
        run(*replies)
    assert not list(run.output.glob("*.pdf"))


def test_missing_key_is_an_error(monkeypatch, tmp_path, sample_pdf_deck) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(AIStepError, match="API key"):
        generate_executive_summary(
            PipelineConfig(deck_path=sample_pdf_deck, output_dir=tmp_path)
        )


def test_good_replies_produce_a_valid_page(run) -> None:
    result = run(_reply(STRUCTURE), _reply(DRAFT), _reply(REVIEW))
    assert result.succeeded, result.validation.issues
    assert result.summary.corporate_summary == DRAFT["corporate_summary"]
    assert result.ai_warnings == []


def test_skipped_review_is_reported(run) -> None:
    result = run(_reply(STRUCTURE), _reply(DRAFT), _retired_model_error())
    assert result.succeeded
    assert any("review" in w for w in result.ai_warnings)


def test_failed_quality_control_is_not_success(run) -> None:
    result = run(_reply(STRUCTURE), _reply(DRAFT), _reply(REVIEW))
    result.qa.passed = False
    assert not result.succeeded


CARDS = """$1.3B
TAM: 310M US row-crop acres x $4.25 per acre
$408M
SAM: 96M acres on grain farms of 500 to 5,000 acres x $4.25
$19M ARR
SOM: 4.5M acres within five years x $4.25"""


@pytest.mark.parametrize("text, label, expected", [
    (CARDS, "tam", "$1.3B"), (CARDS, "sam", "$408M"), (CARDS, "som", "$19M"),
    ("TAM $12.5B", "tam", "$12.5B"),
    ("TAM of $1,300,000,000", "tam", "$1,300,000,000"),
    ("TAM: 310M acres x $4.25", "tam", None),
    ("TAM\n$1B\nSAM\n$400M", "sam", None),
])
def test_market_size_is_never_a_unit_price(text, label, expected) -> None:
    assert _find_market_size(text, label) == expected
