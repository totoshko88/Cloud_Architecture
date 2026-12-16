"""The ``slide`` diagram class (1.20.0, opt-in): config block and pt maths.

A diagram whose companion declares ``diagram_class: slide`` is a figure that is
placed on a presentation slide at a known printed width. Everything else in the
engine treats it as ``flow``; only the ``slide-*`` lint rules read this module.

The companion may carry an optional ``slide:`` block::

    diagram_class: slide
    slide:
      figure_width_in: 8.75     # printed width of the figure on the slide
      min_pt: 10                # smallest on-slide size for captions and labels
      furniture_min_pt: 8       # Flow / Legend / title (default min_pt - 2)
      aspect: [1.6, 2.3]        # allowed model width / height
      max_model_width: 1600     # px, default = the flow raster budget
      title: metadata           # metadata | visible (default visible)

A slide figure is scaled to ``figure_width_in`` inches, so a text of ``font_px``
in a model ``model_width`` px wide is printed at
``font_px * figure_width_in * 72 / model_width`` points.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

DIAGRAM_CLASS_SLIDE = "slide"

#: Defaults (the design doc, section 2.2).
DEFAULT_MIN_PT = 10.0
DEFAULT_ASPECT = (1.6, 2.4)
DEFAULT_MAX_MODEL_WIDTH = 1600.0
POINTS_PER_INCH = 72.0

_KEYS = (
    "figure_width_in",
    "min_pt",
    "furniture_min_pt",
    "aspect",
    "max_model_width",
    "title",
)
_TITLE_MODES = ("metadata", "visible")


@dataclass(frozen=True)
class SlideSpec:
    """A validated ``slide:`` block (all fields have the documented defaults)."""

    figure_width_in: float | None = None
    min_pt: float = DEFAULT_MIN_PT
    furniture_min_pt: float = DEFAULT_MIN_PT - 2.0
    aspect: tuple[float, float] = DEFAULT_ASPECT
    max_model_width: float = DEFAULT_MAX_MODEL_WIDTH
    title: str = "visible"


def pt_for(font_px: float, model_width_px: float, figure_width_in: float) -> float:
    """On-slide point size of a ``font_px`` text in a ``model_width_px`` figure."""
    if model_width_px <= 0:
        return 0.0
    return font_px * figure_width_in * POINTS_PER_INCH / model_width_px


def font_px_for(pt: float, model_width_px: float, figure_width_in: float) -> float:
    """Inverse of :func:`pt_for`: the model font that prints at ``pt`` points."""
    if figure_width_in <= 0:
        return 0.0
    return pt * model_width_px / (figure_width_in * POINTS_PER_INCH)


@dataclass(frozen=True)
class SlideFonts:
    """Model font sizes (px) that print at the slide's target points (1.22.0).

    ``label_px`` (node captions, container captions, callouts) and
    ``marker_px`` print at ``min_pt``; ``furniture_px`` (Flow / Legend),
    ``title_px`` and ``edge_text_px`` at ``furniture_min_pt``. Every size is
    rounded UP to a whole px, so the printed size is never below its target."""

    label_px: float
    marker_px: float
    furniture_px: float
    title_px: float
    edge_text_px: float


def slide_fonts(spec: SlideSpec, model_width_px: float) -> SlideFonts:
    """Derive the font sizes for a figure ``model_width_px`` wide (FB-26/58/87).

    Needs ``spec.figure_width_in``; the sizes never go below the 12px engine
    floor. The model width is the width the finished figure will have, so a
    caller that does not know it yet builds once, reads the width and rebuilds
    (the sizes only move text, not the layout the caller placed)."""
    if spec.figure_width_in is None:
        raise ValueError("slide_fonts needs slide.figure_width_in")

    def px(pt: float) -> float:
        return float(max(12, math.ceil(font_px_for(pt, model_width_px, spec.figure_width_in or 0))))

    label = px(spec.min_pt)
    furniture = px(spec.furniture_min_pt)
    return SlideFonts(label, label, furniture, furniture, furniture)


def slide_skin(fonts: SlideFonts, base: Any = None, captions: bool = False) -> Any:
    """A :class:`~rule_engine.diagram_layout.Skin` carrying ``fonts``.

    ``base`` (an existing Skin) keeps its colour and badge choices. The skin
    also turns on ``measured_text`` so Flow / Legend heights are measured with
    the conservative caption advance. ``captions=True`` (1.23.0, opt-in) also
    sets node caption fonts to ``fonts.label_px`` (``Skin.label_px``); the
    default keeps node captions at their renderer's 12px."""
    from dataclasses import replace

    from rule_engine.diagram_layout import DEFAULT_SKIN

    return replace(
        base if base is not None else DEFAULT_SKIN,
        font_px=fonts.furniture_px,
        title_px=fonts.title_px,
        marker_px=fonts.marker_px,
        edge_text_px=fonts.edge_text_px,
        measured_text=True,
        label_px=fonts.label_px if captions else None,
    )


def _number(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


def _positive(block: Mapping[str, Any], key: str, errors: list[str]) -> float | None:
    if key not in block:
        return None
    val = _number(block[key])
    if val is None or val <= 0:
        errors.append(f"{key}-not-positive-number")
        return None
    return val


def _aspect(block: Mapping[str, Any], errors: list[str]) -> tuple[float, float]:
    if "aspect" not in block:
        return DEFAULT_ASPECT
    raw = block["aspect"]
    ok = isinstance(raw, (list, tuple)) and len(raw) == 2
    lo = _number(raw[0]) if ok else None
    hi = _number(raw[1]) if ok else None
    if lo is None or hi is None or not 0 < lo <= hi:
        errors.append("aspect-not-ascending-pair")
        return DEFAULT_ASPECT
    return (lo, hi)


def parse_slide_block(fm: Mapping[str, Any] | None) -> tuple[SlideSpec | None, tuple[str, ...]]:
    """Read and validate the companion ``slide:`` block.

    Returns ``(spec, errors)``. ``spec`` is ``None`` when the companion is not
    ``diagram_class: slide``; a slide with no block gets the defaults. ``errors``
    are short reasons (an unknown key, a non-positive number, a bad ``title``);
    an invalid value falls back to its default so the other rules still run."""
    if not fm or str(fm.get("diagram_class", "") or "").strip().lower() != DIAGRAM_CLASS_SLIDE:
        return None, ()
    block = fm.get("slide")
    if block is None:
        return SlideSpec(), ()
    if not isinstance(block, Mapping):
        return SlideSpec(), ("slide-block-not-a-mapping",)
    errors = [f"unknown-key:{k}" for k in sorted(str(k) for k in block) if k not in _KEYS]
    width = _positive(block, "figure_width_in", errors)
    if width is None and "figure_width_in" not in block:
        errors.append("figure_width_in-missing")
    min_pt = _positive(block, "min_pt", errors) or DEFAULT_MIN_PT
    furniture = _positive(block, "furniture_min_pt", errors) or max(min_pt - 2.0, 1.0)
    max_w = _positive(block, "max_model_width", errors) or DEFAULT_MAX_MODEL_WIDTH
    title = str(block.get("title", "visible")).strip().lower()
    if title not in _TITLE_MODES:
        errors.append(f"title-not-{'-or-'.join(_TITLE_MODES)}")
        title = "visible"
    spec = SlideSpec(
        figure_width_in=width,
        min_pt=min_pt,
        furniture_min_pt=furniture,
        aspect=_aspect(block, errors),
        max_model_width=max_w,
        title=title,
    )
    return spec, tuple(errors)
