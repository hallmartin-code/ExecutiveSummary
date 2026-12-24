"""Register Carlito, the open-licence font with the same letter widths as Calibri."""

from __future__ import annotations

from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from ..utils.logging import get_logger

log = get_logger("fonts")

FONT_DIR = Path(__file__).resolve().parents[2] / "assets" / "fonts"
_FILES = {
    "Carlito": "Carlito-Regular.ttf",
    "Carlito-Bold": "Carlito-Bold.ttf",
    "Carlito-Italic": "Carlito-Italic.ttf",
}
_FALLBACK = {
    "Carlito": "Helvetica",
    "Carlito-Bold": "Helvetica-Bold",
    "Carlito-Italic": "Helvetica-Oblique",
}

for _name, _file in _FILES.items():
    try:
        pdfmetrics.registerFont(TTFont(_name, str(FONT_DIR / _file)))
    except Exception as exc:  # pragma: no cover - only if the asset is missing
        log.warning("Could not load %s (%s); using %s", _file, exc, _FALLBACK[_name])


def usable(font: str) -> str:
    """Return *font*, or its built-in stand-in when the file did not load."""
    if font in _FALLBACK and font not in pdfmetrics.getRegisteredFontNames():
        return _FALLBACK[font]
    return font


def italic_of(body_font: str) -> str:
    return "Carlito-Italic" if body_font == "Carlito" else "Helvetica-Oblique"
