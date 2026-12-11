"""1.21.0 (FB-FDE-16 item 16): group caption text reaches 4.5:1; strokes keep brand colour."""
from __future__ import annotations

import re

import pytest

from rule_engine import diagram_layout as dl
from rule_engine.contrast import contrast_ratio, darken_to_contrast, parse_color

_WHITE = (255, 255, 255)
# AWS family colours from the steering table (diagram-standards "Icon Styles").
_FAMILY = ["#ED7100", "#7AA116", "#01A88D", "#527FFF", "#E7157B", "#8C4FFF", "#DD344C"]


def _ratio(c: str) -> float:
    rgb = parse_color(c)
    assert rgb is not None
    return contrast_ratio(rgb, _WHITE)


def test_ratios_before_and_after_are_listed():
    rows = []
    for c in _FAMILY:
        d = darken_to_contrast(c)
        rows.append((c, round(_ratio(c), 2), d, round(_ratio(d), 2)))
        assert _ratio(d) >= 4.5, rows[-1]
    # the two colours the owner reported
    by = {r[0]: r for r in rows}
    assert by["#ED7100"][1] == 3.02 and by["#7AA116"][1] == 3.03
    print(rows)


@pytest.mark.parametrize("c", _FAMILY)
def test_passing_colour_is_unchanged(c):
    d = darken_to_contrast(c)
    assert darken_to_contrast(d) == d


def test_unparsable_colour_returned_as_is():
    assert darken_to_contrast("light-dark(#000,#fff)") == "light-dark(#000,#fff)"


def test_darkening_keeps_hue_family():
    d = parse_color(darken_to_contrast("#ED7100"))
    assert d is not None and d[0] > d[1] > d[2]  # still orange


def _group(style: str) -> str:
    n = dl.Node("a", "api", 100, 100, render=dl.builtin_icon("shape=mxgraph.aws4.lambda"))
    return dl.band_group_cells([("Compute", ["a"])], [n], {"bandgroup-0": style})


@pytest.mark.parametrize("c", ["#ED7100", "#7AA116"])
def test_band_group_caption_darkened_stroke_kept(c):
    out = _group(f"rounded=0;dashed=1;fillColor=none;strokeColor={c};fontColor={c};fontSize=12")
    assert f"strokeColor={c}" in out
    font = re.search(r"fontColor=(#[0-9A-F]{6})", out).group(1)
    assert font != c and _ratio(font) >= 4.5


def test_band_group_with_passing_caption_is_byte_inert():
    style = "rounded=0;dashed=1;fillColor=none;strokeColor=#232F3E;fontColor=#232F3E;fontSize=12"
    assert f'style="{style}"' in _group(style)
