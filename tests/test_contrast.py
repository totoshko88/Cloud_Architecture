"""Contrast helpers and the ``text-contrast`` / ``line-contrast`` rules."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import contrast as c
from rule_engine.linter import Artifact, lint

rgb = st.tuples(*[st.integers(0, 255)] * 3)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("#fff", (255, 255, 255)),
        ("#FFFFFF", (255, 255, 255)),
        ("#232F3E", (0x23, 0x2F, 0x3E)),
        ("white", (255, 255, 255)),
        ("default", None),
        ("light-dark(#000,#fff)", None),
        ("#12345", None),
        ("#GGGGGG", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_color(value, expected):
    assert c.parse_color(value) == expected


def test_known_wcag_pairs():
    assert c.contrast_ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0)
    assert c.contrast_ratio((119, 119, 119), (255, 255, 255)) == pytest.approx(4.48, abs=0.01)
    assert c.contrast_ratio((118, 118, 118), (255, 255, 255)) >= 4.5  # #767676 is the AA grey


@given(rgb, rgb)
def test_ratio_symmetric_and_bounded(a, b):
    r = c.contrast_ratio(a, b)
    assert r == c.contrast_ratio(b, a)
    assert 1.0 <= r <= 21.0 + 1e-9


@given(rgb)
def test_equal_colours_give_one(a):
    assert c.contrast_ratio(a, a) == pytest.approx(1.0)


def _art(cells):
    return Artifact(kind="diagram", is_drawio=True, style_cells=cells)


def _rules(art):
    return {f["rule"]: f for f in lint(art)["findings"]}


def test_low_contrast_text_is_flagged_with_offender():
    art = _art([{"id": "n1", "edge": False, "label": True, "style": {"fontColor": "#777777"}}])
    f = _rules(art)["text-contrast"]
    assert f["offenders"] == ["n1"] and f["severity"] == "WARNING"
    assert f["reason"] == "text-contrast:4.48<4.5"


def test_default_black_text_passes():
    assert "text-contrast" not in _rules(
        _art([{"id": "n", "edge": False, "label": True, "style": {}}])
    )


def test_large_text_uses_three_to_one():
    style = {"fontColor": "#777777", "fontSize": "18"}
    assert "text-contrast" not in _rules(
        _art([{"id": "n", "edge": False, "label": True, "style": style}])
    )


def test_inside_label_uses_fill_outside_label_uses_page():
    inside = {"fontColor": "#FFFFFF", "fillColor": "#FFFF00"}
    outside = {**inside, "verticalLabelPosition": "bottom"}
    assert c.text_contrast_of(inside)[0] < 1.5
    assert c.text_contrast_of(outside)[0] == pytest.approx(1.0)  # white on white page


def test_fill_none_means_page_background():
    assert c.text_contrast_of({"fontColor": "#000000", "fillColor": "none"})[0] == pytest.approx(
        21.0
    )


@pytest.mark.parametrize(
    "style",
    [
        {"fontColor": "default"},
        {"fontColor": "#000", "fillColor": "light-dark(#fff,#000)"},
        {"fontColor": "#fff", "textOpacity": "50"},
    ],
)
def test_unresolvable_or_translucent_is_skipped(style):
    assert c.text_contrast_of(style) is None


def test_unlabelled_cell_is_not_text_judged():
    assert (
        c.text_contrast_findings(
            [{"id": "n", "edge": False, "label": False, "style": {"fontColor": "#fff"}}]
        )
        == []
    )


def test_edge_label_background_is_used():
    style = {"fontColor": "#FFFFFF", "labelBackgroundColor": "#000000"}
    assert c.text_contrast_of(style, is_edge=True)[0] == pytest.approx(21.0)


def test_line_contrast():
    pale = {"id": "e1", "edge": True, "label": False, "style": {"strokeColor": "#CCCCCC"}}
    dark = {"id": "e2", "edge": True, "label": False, "style": {}}
    unknown = {"id": "e3", "edge": True, "label": False, "style": {"strokeColor": "default"}}
    vertex = {"id": "v", "edge": False, "label": False, "style": {"strokeColor": "#EEEEEE"}}
    assert [i for i, _ in c.line_contrast_findings([pale, dark, unknown, vertex])] == ["e1"]
    f = _rules(_art([pale, dark]))["line-contrast"]
    assert f["offenders"] == ["e1"] and f["severity"] == "WARNING"


def test_artifact_without_style_cells_is_unjudged():
    assert not {"text-contrast", "line-contrast"} & set(_rules(Artifact(kind="diagram")))
