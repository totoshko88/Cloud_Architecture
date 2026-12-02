"""WCAG 2.x contrast helpers and the ``text-contrast`` / ``line-contrast`` checks.

Pure functions, no I/O. A colour that cannot be resolved (``default``,
``light-dark(...)``, an unknown name, a malformed hex) makes the check skip the
cell instead of guessing.

Backdrop model (conservative; the limits are the ones a style string can show):

* the page background is white (``#FFFFFF``); the parsed ``Page`` carries no
  ``background`` attribute, so a page with a dark background is out of scope;
* text drawn INSIDE a shape sits on that shape's ``fillColor`` when it is a
  concrete colour, else on the page background;
* text drawn OUTSIDE the shape (``verticalLabelPosition=bottom|top`` or
  ``labelPosition=left|right``, the layout of every service icon) sits on
  ``labelBackgroundColor`` when set, else on the page background;
* a parent container's fill is not looked at.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

RGB = tuple[int, int, int]

#: WCAG 2.x SC 1.4.3 (text) and 1.4.11 (graphical objects, here edge strokes).
TEXT_MIN_RATIO = 4.5
LARGE_TEXT_MIN_RATIO = 3.0
LINE_MIN_RATIO = 3.0

PAGE_BACKGROUND: RGB = (255, 255, 255)
#: draw.io's default text colour when a style sets no ``fontColor``.
DEFAULT_FONT: RGB = (0, 0, 0)
#: draw.io's default edge stroke when a style sets no ``strokeColor``.
DEFAULT_STROKE: RGB = (0, 0, 0)

_NAMED: dict[str, RGB] = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "green": (0, 128, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "orange": (255, 165, 0),
    "purple": (128, 0, 128),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "silver": (192, 192, 192),
    "navy": (0, 0, 128),
    "teal": (0, 128, 128),
}


def parse_color(value: str | None) -> RGB | None:
    """``#RGB`` / ``#RRGGBB`` / a small CSS name table -> ``(r, g, b)``; else ``None``."""
    if not value:
        return None
    text = value.strip().lower()
    if text in _NAMED:
        return _NAMED[text]
    if not text.startswith("#"):
        return None
    digits = text[1:]
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    if len(digits) != 6:
        return None
    try:
        return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))
    except ValueError:
        return None


def _channel(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: RGB) -> float:
    """WCAG relative luminance, in [0, 1]."""
    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast_ratio(a: RGB, b: RGB) -> float:
    """WCAG contrast ratio in [1, 21]; symmetric in its arguments."""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = (la, lb) if la >= lb else (lb, la)
    return (hi + 0.05) / (lo + 0.05)


def _is_none(value: str | None) -> bool:
    return value is not None and value.strip().lower() == "none"


def _resolve(value: str | None, absent: RGB | None) -> RGB | None | str:
    """Colour, ``"none"`` (transparent), or ``None`` (unresolvable). ``absent``
    is what a missing token means (``None`` = nothing drawn, the caller decides)."""
    if value is None:
        return absent
    if _is_none(value):
        return "none"
    return parse_color(value)


def _text_outside_shape(style: Mapping[str, str]) -> bool:
    return (
        style.get("verticalLabelPosition", "").lower() in ("bottom", "top")
        or style.get("labelPosition", "").lower() in ("left", "right")
        or style.get("shape") == "image"
    )


def _is_large_text(style: Mapping[str, str]) -> bool:
    try:
        size = float(style.get("fontSize", "12"))
    except ValueError:
        return False
    try:
        bold = int(style.get("fontStyle", "0")) & 1 == 1
    except ValueError:
        bold = False
    return size >= 18 or (size >= 14 and bold)


def text_contrast_of(style: Mapping[str, str], is_edge: bool = False) -> tuple[float, bool] | None:
    """``(ratio, large_text)`` of a cell's label, or ``None`` when not judged.

    Not judged: the text colour or the backdrop cannot be resolved, or the text
    is translucent (``textOpacity`` below 100).
    """
    try:
        if float(style.get("textOpacity", "100")) < 100:
            return None
    except ValueError:
        return None
    fg = _resolve(style.get("fontColor"), DEFAULT_FONT)
    if not isinstance(fg, tuple):
        return None
    backdrop: RGB | None | str = PAGE_BACKGROUND
    label_bg = style.get("labelBackgroundColor")
    if label_bg is not None and not _is_none(label_bg):
        backdrop = parse_color(label_bg)
    elif not is_edge and not _text_outside_shape(style) and "fillColor" in style:
        backdrop = _resolve(style.get("fillColor"), None)
        if backdrop == "none":
            backdrop = PAGE_BACKGROUND
    if not isinstance(backdrop, tuple):
        return None
    return contrast_ratio(fg, backdrop), _is_large_text(style)


def line_contrast_of(style: Mapping[str, str]) -> float | None:
    """Contrast of an edge stroke against the page background, or ``None``."""
    stroke = _resolve(style.get("strokeColor"), DEFAULT_STROKE)
    if not isinstance(stroke, tuple):
        return None
    return contrast_ratio(stroke, PAGE_BACKGROUND)


def text_contrast_findings(cells: Iterable[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """``(cell id, reason)`` for every labelled cell below its WCAG threshold.

    Each ``cells`` entry is ``{"id", "edge": bool, "label": bool, "style": mapping}``.
    """
    out: list[tuple[str, str]] = []
    for cell in cells:
        if not cell.get("label"):
            continue
        res = text_contrast_of(cell["style"], bool(cell.get("edge")))
        if res is None:
            continue
        ratio, large = res
        need = LARGE_TEXT_MIN_RATIO if large else TEXT_MIN_RATIO
        if ratio < need:
            out.append((str(cell["id"]), f"text-contrast:{ratio:.2f}<{need:g}"))
    return sorted(out)


def line_contrast_findings(cells: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """``(edge id, reason)`` for every edge stroke below 3:1 against the page."""
    out: list[tuple[str, str]] = []
    for cell in cells:
        if not cell.get("edge"):
            continue
        ratio = line_contrast_of(cell["style"])
        if ratio is not None and ratio < LINE_MIN_RATIO:
            out.append((str(cell["id"]), f"line-contrast:{ratio:.2f}<{LINE_MIN_RATIO:g}"))
    return sorted(out)
