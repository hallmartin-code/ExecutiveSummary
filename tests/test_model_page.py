"""The one-page download follows the training document's form, format and content.

The deck is the bundled sample, which describes a fictional company.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from src.ai.anthropic_provider import AnthropicProvider
from src.ai.prompts import MODEL_PAGE
from src.analysis.reference_analyzer import default_template
from src.config import SAMPLE_DECK, PipelineConfig
from src.pipeline import generate_executive_summary
from src.rendering.fonts import italic_of, usable
from src.rendering.layout import LayoutEngine, ScaleState, split_paragraphs, styled_runs


def _v(value: str, *slides: int) -> dict:
    return {"value": value, "source_slides": list(slides)}


STRUCTURE = {
    "company": {
        "company_name": _v("BrightFurrow Analytics", 1),
        "contact_email": _v("founders@brightfurrow.example", 1),
        "contact_phone": _v("512-555-0199", 1),  # not printed anywhere in the deck
    },
    "market": {"tam": _v("$1.3B", 7), "sam": _v("$408M", 7), "som": _v("$19M ARR", 7)},
    "traction": {"arr": _v("$640,000", 5)},
    "fundraising": {
        "raise_amount": _v("$3.0M", 11), "instrument": _v("SAFE", 11),
        "potential_acquirers": [_v("Equipment makers", 12)],
    },
}

DRAFT = {
    "tagline": "Crop-yield forecasting for mid-size grain farms",
    "sidebar": {
        "stage": "Seed round (SAFE)",
        "raise": "$3.0M SAFE",
        "terms": "$15M post-money cap · $900,000 committed",
        "industry": "Agriculture — yield analytics",
        "market_size": "$1.3B TAM (310M US row-crop acres); $408M SAM",
        "use_of_funds": "Sales expansion & product",
    },
    "contact": {"name": "Dana Whitlock", "role": "CEO",
                "email": "invented@elsewhere.example", "phone": "512-555-0199"},
    "not_stated": ["mailing address", "company website", "patent position"],
    "corporate_summary": (
        "BrightFurrow forecasts crop yield field by field for grain farms of 500 to 5,000 "
        "acres, combining satellite imagery, soil sensors and local weather models. It targets "
        "$1.4M ARR by Q4 2027 in a $408M serviceable market."
    ),
    "key_facts": [
        "Over-buying: a 2,000-acre farm over-buys $60,000 of fertilizer in a typical season.",
        "Yield swings: weather moves yields 12% to 18% year to year on mid-size farms.",
        "Tool gap: enterprise suites cost $40,000+ a year and are built for farms above "
        "10,000 acres.",
    ],
    "innovative_solution": (
        "Why now: 3 meter satellite imagery became free in 2024, fertilizer prices are up 40% "
        "since 2021, and 73% of mid-size farms already use a farm app. BrightFurrow updates "
        "estimates weekly and shows how much nitrogen to apply, field by field."
    ),
    "products_platform": (
        "Field-level yield forecasts arrive 90 days before harvest, with set-up in one "
        "afternoon and no new hardware where soil probes exist. Business model (subscription): "
        "$4.25 per acre, billed annually; $15,200 average contract (74% gross margin). "
        "Unit economics: $9,800 acquisition cost, repaid from gross margin in 10 months."
    ),
    "target_markets": [
        "Core — mid-size grain farms: TAM $1.3B (310M acres) · SAM $408M (96M acres) · "
        "SOM $19M ARR (4.5M acres within five years).",
        "Geography: Texas, Oklahoma and Kansas today; Nebraska and Iowa are next.",
    ],
    "competitive_advantages": [
        "Field-level detail vs. the county-level data in free extension tools.",
        "Works with any machinery; equipment-maker dashboards cover one brand only.",
        "Cost position vs. incumbents: $4.25 per acre · enterprise suites $40,000+ a year.",
    ],
    "commercial_validation": [
        "Growth: ARR rose from $210,000 to $640,000 in the year to Nov 30, 2026.",
        "Customers: 42 paying farms (150,000 acres), 121% net revenue retention, 4% logo churn.",
        "Pilot result: 14% less nitrogen with no yield loss on 11 farms in the 2025 season.",
        "Pipeline: 900 farms have signed letters of intent.",  # not in the deck
    ],
    "projected_financials": {
        "columns": ["", "2025", "2026", "2027", "2028"],
        "rows": [["Revenue", "$160,000", "$430,000", "–", "–"],
                 ["ARR", "$210,000", "$640,000", "$1.4M", "$3.2M"]],
        "caption": "2027 and 2028 are year-end forecasts. Breakeven at about $2.6M ARR.",
    },
    "financing_opportunity": (
        "BrightFurrow is raising $3.0M on a SAFE to reach Series A — $15M post-money cap, "
        "$900,000 committed, with a lead investor being finalized and two angel groups in "
        "diligence. The round funds 24 months of runway. Exit: likely acquirers are equipment "
        "makers, crop input suppliers and ag-data platforms."
    ),
    "use_of_funds": (
        "Sales into Nebraska and Iowa 45% ($1.35M); product 35% ($1.05M); working capital 20% "
        "($0.60M). Milestones: 65 farms (Q2 2027); $1.4M ARR (Q4 2027); Series A at $2.5M+ ARR "
        "(second half 2028)."
    ),
    "management_team": [
        "Dana Whitlock — CEO. Nine years in ag-lending at a regional farm credit bank.",
        "Ravi Menon — CTO. Former remote-sensing engineer; six papers on yield modeling.",
        "Luis Ortega — Head of Sales. Built a 300-farm co-op network for a seed company.",
        "Advisors: Dr. Helen Grady (retired state extension agronomist).",
    ],
    "investment_thesis": (
        "A $408M serviceable market has no field-level tool priced for it. BrightFurrow offers "
        "74% gross margin, 121% net revenue retention and a $3.0M raise to reach Series A."
    ),
}
REVIEW = {"passed": True, "issues": [], "warnings": [], "revisions": {}}


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    replies = [STRUCTURE, DRAFT, REVIEW]

    def create(**_):
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(replies.pop(0)))],
            stop_reason="end_turn", usage=None,
        )

    original = AnthropicProvider.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self._client = SimpleNamespace(messages=SimpleNamespace(create=create))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(AnthropicProvider, "__init__", init)
        yield generate_executive_summary(PipelineConfig(
            deck_path=SAMPLE_DECK, output_dir=tmp_path_factory.mktemp("model_page"),
            use_vision=False, vision_slide_budget=0, api_key_override="test-key",
        ))


@pytest.fixture(scope="module")
def page_text(result) -> str:
    with pymupdf.open(result.pdf_path) as doc:
        assert len(doc) == 1
        return " ".join(doc[0].get_text().split())


def test_every_section_of_the_reference_is_on_the_page(result, page_text: str) -> None:
    for section in default_template().sections:
        assert section.heading in page_text, section.heading
    assert "Not stated in source deck" in page_text


def test_nothing_is_cut_from_a_draft_of_the_expected_length(page_text: str) -> None:
    for ending in ("ag-data platforms.", "(second half 2028).", "raise to reach Series A.",
                   "extension agronomist).", "in 10 months.", "2025 season."):
        assert ending in page_text, ending


def test_claims_and_contacts_missing_from_the_deck_are_left_out(page_text: str) -> None:
    assert "founders@brightfurrow.example" in page_text
    assert "invented@elsewhere.example" not in page_text
    assert "555-0199" not in page_text
    assert "900 farms" not in page_text


def test_reference_typeface_is_embedded(result) -> None:
    with pymupdf.open(result.pdf_path) as doc:
        names = {font[3] for font in doc[0].get_fonts()}
    assert all("Carlito" in name for name in names if "Helvetica" not in name)
    assert any("Carlito-Bold" in name for name in names)
    assert any("Carlito-Italic" in name for name in names)


def test_missing_font_falls_back(monkeypatch) -> None:
    assert usable("Carlito-Bold") == "Carlito-Bold"
    monkeypatch.setattr("src.rendering.fonts.pdfmetrics.getRegisteredFontNames", lambda: [])
    assert usable("Carlito-Bold") == "Helvetica-Bold"
    assert italic_of("Carlito") == "Carlito-Italic"


def test_bold_lead_ins() -> None:
    team = styled_runs("Ann Lee, MS — CEO. Ten years in retail.", "management_team")
    assert team == [("bold", "Ann Lee, MS — CEO."), ("body", "Ten years in retail.")]
    deal = styled_runs(
        "Acme is raising capital to reach launch — on a SAFE. Exit: a trade sale.",
        "financing_opportunity",
    )
    assert [r for r in deal if r[0] == "bold"] == [
        ("bold", "Acme is raising capital to reach launch"), ("bold", "Exit:")]
    note = styled_runs("Funds the launch. [Note: no line-item budget.]", "use_of_funds")
    assert note[-1] == ("note", "[Note: no line-item budget.]")
    assert len(split_paragraphs("One device. Pricing: monthly.", "products_platform")) == 2


def test_shortening_never_leaves_a_fragment() -> None:
    engine = LayoutEngine(default_template())
    sentence = "One long sentence " + "with many words " * 12 + "ends here."
    assert engine._trim(sentence + " A second.", ScaleState(trim_ratio=0.5)) == sentence


def test_model_page_holds_no_company_facts() -> None:
    lowered = MODEL_PAGE.lower()
    for token in ("ventilat", "resuscitat", "brightfurrow"):
        assert token not in lowered
    assert "$1" not in MODEL_PAGE and "@" not in MODEL_PAGE
