"""Properties of the font-aware text metrics (1.20.0, C-PR6).

At 12 px every metric must equal the legacy fixed-constant value exactly, so a
diagram that sets no ``fontSize`` measures byte-identically to the 12 px engine.
At other sizes the horizontal and vertical estimates scale linearly.
"""

from __future__ import annotations

import re

from hypothesis import given
from hypothesis import strategies as st

from rule_engine import text_metrics as tm
from rule_engine.diagram_layout import Skin, text_cell
from rule_engine.geometry import (
    CAPTION_LINE_H,
    CONTAINER_LABEL_BAND,
    LABEL_BAND,
    Box,
    caption_band,
    container_caption_need,
    container_caption_rect,
    node_caption_box,
)

labels = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="<>&;\r\x00"),
    max_size=60,
).map(lambda s: s.replace("\n", "<br>"))
sizes = st.floats(min_value=6.0, max_value=72.0, allow_nan=False)
styles = st.sampled_from(
    ["", "spacingLeft=30;align=left", "align=left;spacing=4;spacingRight=6", "grIcon=x;spacing=2"]
)


def _legacy_longest(label: str) -> int:
    return max((len(ln) for ln in tm.text_lines(label)), default=0)


@given(labels, styles)
def test_caption_width_at_12_is_legacy(label, style):
    legacy = _legacy_longest(label) * 7.0
    assert tm.caption_text_width(label) == legacy
    assert tm.caption_text_width(label, style) == legacy
    assert tm.caption_text_width(label, style + ";fontSize=12") == legacy
    assert tm.caption_text_width(label, font_px=12.0) == legacy


@given(labels, styles)
def test_container_extent_at_12_is_legacy(label, style):
    spacing = 2.0
    m = re.search(r"spacing=([0-9.]+)", style)
    if m:
        spacing = float(m.group(1))
    left = 0.0
    m = re.search(r"spacingLeft=([0-9.]+)", style)
    if m:
        left = float(m.group(1))
    if "grIcon=" in style:
        left = max(left, 25.0)
    assert tm.container_caption_extent(label, style) == (
        left + 2 * spacing + _legacy_longest(label) * 7.0
    )


@given(labels, st.integers(0, 120))
def test_node_caption_box_at_12_is_legacy(label, label_band):
    box = Box("n", 10.0, 20.0, 78.0, 78.0)
    cap = node_caption_box(box, label, label_band)
    w = max(78.0, _legacy_longest(label) * 7.0)
    n = len(tm.text_lines(label))
    h = label_band if label_band <= 0 else label_band + 16.0 * max(0, n - 1)
    assert (cap.x, cap.y, cap.w, cap.h) == (10.0 + 39.0 - w / 2.0, 98.0, w, h)
    assert caption_band(label, LABEL_BAND) == LABEL_BAND + 16.0 * max(0, n - 1)


@given(labels, styles)
def test_container_rect_and_need_at_12_are_legacy(label, style):
    box = Box("c", 0.0, 0.0, 400.0, 200.0)
    lines = tm.text_lines(label)
    rect = container_caption_rect(label, style, box)
    if not lines:
        assert rect is None and container_caption_need(label, style) == 0.0
        return
    assert rect is not None
    assert rect.w == max(len(ln) for ln in lines) * 7.0
    assert rect.h == CONTAINER_LABEL_BAND + CAPTION_LINE_H * (len(lines) - 1)


@given(st.integers(0, 500), st.floats(0, 100, allow_nan=False))
def test_scalars_at_12_are_identity(n, f):
    assert tm.scaled(n, 12.0) == n and tm.scaled(f, 12.0) == f
    assert tm.char_w(12.0) == 7.0 and tm.furniture_char_w(12.0) == 5.6
    assert tm.font_scale(12.0) == 1.0


@given(labels, sizes)
def test_width_scales_linearly_with_font(label, px):
    base = tm.caption_text_width(label, font_px=12.0)
    scaled = tm.caption_text_width(label, f"fontSize={px!r}")
    assert abs(scaled - base * (px / 12.0)) <= 1e-6 * max(1.0, scaled)


@given(labels, st.sampled_from([8.0, 18.0, 24.0, 36.0]))
def test_node_caption_scales_with_box_font(label, px):
    cap12 = node_caption_box(Box("n", 0.0, 0.0, 78.0, 78.0), label)
    capx = node_caption_box(Box("n", 0.0, 0.0, 78.0, 78.0, px), label)
    assert capx.h == caption_band(label, LABEL_BAND, px)
    if _legacy_longest(label):
        assert (capx.w >= cap12.w) == (px >= 12.0) or capx.w == cap12.w == 78.0


@given(st.text(alphabet="fontSiz=;1234.-x", max_size=30))
def test_font_px_of_is_always_positive(style):
    assert tm.font_px_of(style) > 0


def test_font_px_of_defaults_and_reads_token():
    assert tm.font_px_of(None) == 12.0
    assert tm.font_px_of("a=b") == 12.0
    assert tm.font_px_of("a=b;fontSize=22;c=d") == 22.0
    assert tm.font_px_of("fontSize=0") == 12.0
    assert tm.font_px_of("fontSize=big") == 12.0


def test_skin_font_px_default_keeps_furniture_style():
    legacy = text_cell("t", ["Flow", "1. a"], 0, 0)
    assert text_cell("t", ["Flow", "1. a"], 0, 0, skin=Skin()) == legacy
    assert "fontSize=12;" in legacy
    assert "fontSize=20;" in text_cell("t", ["Flow"], 0, 0, skin=Skin(font_px=20.0))
