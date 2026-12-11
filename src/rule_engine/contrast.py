"""WCAG 2.x contrast helpers and the ``text-contrast`` / ``line-contrast`` checks.

Pure functions, no I/O. A colour that cannot be resolved (``default``,
``light-dark(...)``, an unknown name, a malformed hex) makes the check skip the
cell instead of guessing.

Backdrop model (conservative; the limits are the ones a style string can show):

* the page background is ``mxGraphModel@background`` when it is a concrete
  colour, white when it is absent or ``none``, and unknown (the cell is skipped)
  when it is any other unresolvable value;
* the *base* backdrop of a cell is the fill of its nearest ancestor container
  (by ``parent``) that sets a concrete ``fillColor``, else the page background
  (``backdrop_for``). An ancestor whose fill is unresolvable makes it unknown;
* text drawn INSIDE a shape sits on that shape's ``fillColor`` when it is a
  concrete colour, else on the base backdrop;
* text drawn OUTSIDE the shape (``verticalLabelPosition=bottom|top`` or
  ``labelPosition=left|right``, the layout of every service icon) sits on
  ``labelBackgroundColor`` when set, else on the base backdrop;
* edge strokes are judged against the base backdrop.

Known gap: containment is structural (``parent``), not geometric, so a node drawn
on top of a filled box but parented to the root layer still sees the page.
"""

from __future__ import annotations

import colorsys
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


def darken_to_contrast(
    color: str, backdrop: RGB = (255, 255, 255), minimum: float = 4.5
) -> str:
    """Darken ``color`` until it reaches ``minimum``:1 on ``backdrop`` (1.21.0).

    Deterministic HSL-lightness walk: hue and saturation are kept, lightness
    drops in 1 % steps until the WCAG ratio reaches ``minimum``. A colour that
    already passes, or that cannot be parsed, is returned unchanged (as given).
    Only meant for dark text on a light backdrop; the walk ends at black."""
    rgb = parse_color(color)
    if rgb is None or contrast_ratio(rgb, backdrop) >= minimum:
        return color
    h, lightness, sat = colorsys.rgb_to_hls(*(c / 255.0 for c in rgb))
    for step in range(int(lightness * 100), -1, -1):
        r, g, b = (round(c * 255) for c in colorsys.hls_to_rgb(h, step / 100.0, sat))
        if contrast_ratio((r, g, b), backdrop) >= minimum:
            return f"#{r:02X}{g:02X}{b:02X}"
    return "#000000"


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


_NO_BACKDROP: Any = object()  # sentinel: "use the white page default"


def page_backdrop(background: str | None) -> RGB | None:
    """Page colour for ``mxGraphModel@background``: white when absent/``none``,
    the colour when concrete, ``None`` (unknown, skip) when unresolvable."""
    if background is None or _is_none(background) or not background.strip():
        return PAGE_BACKGROUND
    return parse_color(background)


def backdrop_for(cells: Mapping[str, Any], cell_id: str, background: str | None) -> RGB | None:
    """Base backdrop of ``cell_id``: nearest filled ancestor, else the page."""
    seen: set[str] = set()
    cur = cells.get(cell_id)
    while cur is not None and cur.parent and cur.parent not in seen:
        seen.add(cur.parent)
        anc = cells.get(cur.parent)
        if anc is None:
            break
        fill = anc.style_map.get("fillColor")
        if anc.vertex and fill is not None and not _is_none(fill):
            return parse_color(fill)
        cur = anc
    return page_backdrop(background)


def text_contrast_of(
    style: Mapping[str, str], is_edge: bool = False, base: Any = _NO_BACKDROP
) -> tuple[float, bool] | None:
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
    page: RGB | None = PAGE_BACKGROUND if base is _NO_BACKDROP else base
    if page is None:
        return None
    backdrop: RGB | None | str = page
    label_bg = style.get("labelBackgroundColor")
    if label_bg is not None and not _is_none(label_bg):
        backdrop = parse_color(label_bg)
    elif not is_edge and not _text_outside_shape(style) and "fillColor" in style:
        backdrop = _resolve(style.get("fillColor"), None)
        if backdrop == "none":
            backdrop = page
    if not isinstance(backdrop, tuple):
        return None
    return contrast_ratio(fg, backdrop), _is_large_text(style)


def line_contrast_of(style: Mapping[str, str], base: Any = _NO_BACKDROP) -> float | None:
    """Contrast of an edge stroke against its base backdrop, or ``None``."""
    page: RGB | None = PAGE_BACKGROUND if base is _NO_BACKDROP else base
    if page is None:
        return None
    stroke = _resolve(style.get("strokeColor"), DEFAULT_STROKE)
    if not isinstance(stroke, tuple):
        return None
    return contrast_ratio(stroke, page)


def text_contrast_findings(cells: Iterable[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """``(cell id, reason)`` for every labelled cell below its WCAG threshold.

    Each ``cells`` entry is ``{"id", "edge": bool, "label": bool, "style": mapping}``
    plus an optional ``"backdrop"`` (RGB, or ``None`` = unknown); absent means white.
    """
    out: list[tuple[str, str]] = []
    for cell in cells:
        if not cell.get("label"):
            continue
        res = text_contrast_of(
            cell["style"], bool(cell.get("edge")), cell.get("backdrop", _NO_BACKDROP)
        )
        if res is None:
            continue
        ratio, large = res
        need = LARGE_TEXT_MIN_RATIO if large else TEXT_MIN_RATIO
        if ratio < need:
            out.append((str(cell["id"]), f"text-contrast:{ratio:.2f}<{need:g}"))
    return sorted(out)


def line_contrast_findings(cells: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """``(edge id, reason)`` for every edge stroke below 3:1 against its backdrop."""
    out: list[tuple[str, str]] = []
    for cell in cells:
        if not cell.get("edge"):
            continue
        ratio = line_contrast_of(cell["style"], cell.get("backdrop", _NO_BACKDROP))
        if ratio is not None and ratio < LINE_MIN_RATIO:
            out.append((str(cell["id"]), f"line-contrast:{ratio:.2f}<{LINE_MIN_RATIO:g}"))
    return sorted(out)
