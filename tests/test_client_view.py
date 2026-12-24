"""What a client sees: no technical settings, one verdict, and a working sample deck."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import src.config as app_config
import src.pipeline as pipeline
from src.config import SAMPLE_DECK, PipelineConfig
from src.notifications.emailer import build_summary

APP = str(Path(__file__).resolve().parent.parent / "app.py")
SAMPLE = "Try it with a sample deck"


@pytest.fixture
def sample_result(tmp_path: Path):
    """A real page from the sample deck, marked as if Claude had written it."""
    result = pipeline.generate_executive_summary(
        PipelineConfig(deck_path=SAMPLE_DECK, output_dir=tmp_path, use_ai=False)
    )
    assert result.outcome == "Review", "a page made without Claude needs a check"
    result.used_ai = True
    return result


@pytest.fixture
def open_app(monkeypatch):
    def _open(technical: bool, result=None):
        monkeypatch.setattr(app_config, "SHOW_TECHNICAL_SETTINGS", technical)
        monkeypatch.setattr(app_config, "APP_PASSWORD", None)
        monkeypatch.setattr(app_config, "ALLOW_USER_API_KEY", False)
        monkeypatch.setattr(app_config, "REQUIRE_USER_API_KEY", False)
        seen: list[PipelineConfig] = []

        def fake(config, progress=None):
            seen.append(config)
            return result

        monkeypatch.setattr(pipeline, "generate_executive_summary", fake)
        app = AppTest.from_file(APP, default_timeout=30).run()
        assert not app.exception
        return app, seen

    return _open


def _click_sample(app):
    next(b for b in app.button if b.label == SAMPLE).click().run()
    assert not app.exception
    return app


def _final_check(app) -> str:
    return next(m.value for m in app.metric if m.label == "Final check")


def test_client_sees_no_technical_settings(open_app, sample_result) -> None:
    app, _ = open_app(False, sample_result)
    assert not app.selectbox and not app.slider and not app.radio
    assert [c.label for c in app.checkbox] == ["Disclose missing data"]
    assert [t.label for t in app.text_input] == ["Filename", "Company name"]

    _click_sample(app)
    assert [t.label for t in app.tabs] == ["Preview", "Metrics", "Gaps", "Evidence"]
    assert not app.json


def test_admin_still_has_the_settings(open_app, sample_result) -> None:
    app, _ = open_app(True, sample_result)
    assert [s.label for s in app.selectbox] == ["Model"]
    _click_sample(app)
    assert "Diagnostics" in [t.label for t in app.tabs]


def test_sample_button_runs_the_sample_without_emailing(open_app, sample_result) -> None:
    app, seen = open_app(False, sample_result)
    next(t for t in app.text_input if t.label == "Company name").input("Acme").run()
    _click_sample(app)
    assert len(seen) == 1
    assert Path(seen[0].deck_path).name.endswith(SAMPLE_DECK.suffix)
    assert seen[0].company_name_override is None
    assert seen[0].send_notification is False


@pytest.mark.parametrize("change, verdict, banner", [
    (lambda r: None, "Pass", "success"),
    (lambda r: r.ai_warnings.append("The AI review did not run."), "Review", "warning"),
    (lambda r: r.validation.add("overlap", "critical", "Text overlaps."), "Fail", "error"),
    (lambda r: setattr(r.qa, "passed", False), "Fail", "error"),
])
def test_banner_label_and_email_agree(
    open_app, sample_result, change, verdict, banner
) -> None:
    change(sample_result)
    app, _ = open_app(False, sample_result)
    _click_sample(app)

    assert _final_check(app) == verdict
    text = {"success": "Generated in", "warning": "Check the page", "error": "final check"}
    for kind, phrase in text.items():
        shown = any(phrase in e.value for e in getattr(app, kind))
        assert shown == (kind == banner), f"{kind} banner contradicts {verdict}"

    subject, _, _ = build_summary(sample_result, PipelineConfig(api_key_override="k"))
    assert subject.startswith({"Pass": "[OK]", "Review": "[REVIEW]", "Fail": "[FAILED]"}[verdict])


def test_tagline_clears_the_company_name(sample_result) -> None:
    """These two overlapped, which failed validation on every page with a tagline."""
    assert sample_result.summary.tagline
    assert not [i for i in sample_result.validation.issues if i.check == "overlap"]
