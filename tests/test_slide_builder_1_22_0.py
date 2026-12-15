"""Slide builder: font model and text-measured sizes (FB-06/26/35/58/87/99/109, 1.22.0).

All opt-in. The default ``build_diagram`` output carries no new token, and a
``builtin_icon`` / ``Callout`` built the old way is byte-identical.
No icon pack is needed.
"""

from __future__ import annotations

import re

import pytest

from rule_engine.diagram_layout import (
    DEFAULT_SKIN,
    Callout,
    Edge,
    Node,
    build_diagram,
    builtin_icon,
    callout_cell,
    measure_callout,
    title_cell,
)
from rule_engine.slide import SlideSpec, font_px_for, pt_for, slide_fonts, slide_skin

_TITLE = "aws t — 1 / r | 2026-10-19 | v1"
_STYLE = "image;html=1;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top"


def _render(node: Node, parent_id: str) -> str:
    return (
        f'        <mxCell id="{node.id}" value="{node.label}" style="{_STYLE}" '
        f'vertex="1" parent="{parent_id}">\n'
        f'          <mxGeometry x="{node.x}" y="{node.y}" width="78" height="78" '
        'as="geometry" />\n        </mxCell>\n'
    )


def _build(skin=None, edge_marker: str = "1") -> str:
    return build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[],
        nodes=[
            Node(id="a", label="a", x=120, y=120, render=_render),
            Node(id="b", label="b", x=460, y=120, render=_render),
        ],
        edges=[Edge(id="e1", source="a", target="b", marker=edge_marker)],
        flow_lines=["Flow", "1. a calls b and then waits for the answer to come back"],
        legend_x=700,
        page_w=1200,
        page_h=400,
        skin=skin,
    )


def test_font_model_inverts_pt() -> None:
    spec = SlideSpec(figure_width_in=8.75, min_pt=10, furniture_min_pt=8)
    fonts = slide_fonts(spec, 2400)
    assert pt_for(fonts.label_px, 2400, 8.75) >= 10
    assert pt_for(fonts.furniture_px, 2400, 8.75) >= 8
    # one px less would miss the target: sizes are the smallest whole px that reach it
    assert pt_for(fonts.label_px - 1, 2400, 8.75) < 10
    assert fonts.label_px == pytest.approx(font_px_for(10, 2400, 8.75), abs=1)
    assert fonts.title_px == fonts.furniture_px


def test_font_model_needs_width_and_floors_at_12() -> None:
    with pytest.raises(ValueError):
        slide_fonts(SlideSpec(), 1200)
    tiny = slide_fonts(SlideSpec(figure_width_in=100.0), 1000)
    assert tiny.label_px == 12


def test_default_build_has_no_slide_tokens() -> None:
    text = _build()
    assert 'fontSize=16;fontStyle=1" vertex="1" parent="1"' in text
    assert text == _build(skin=DEFAULT_SKIN)
    assert re.search(r'id="title".*?height="30"', text, re.S)


def test_slide_skin_scales_title_markers_and_furniture() -> None:
    fonts = slide_fonts(SlideSpec(figure_width_in=8.75, min_pt=10, furniture_min_pt=8), 2400)
    text = _build(skin=slide_skin(fonts))
    m = re.search(r'id="title"[^>]*fontSize=(\d+)', text)
    assert m and float(m.group(1)) == fonts.title_px
    edge = re.search(r'<mxCell id="e1"[^>]*style="([^"]*)"', text)
    assert edge and f"fontSize={fonts.marker_px:g};" in edge.group(1)
    assert f"fontSize={fonts.furniture_px:g};" in text
    height = re.search(r'id="title".*?height="(\d+)"', text, re.S)
    assert height and int(height.group(1)) > 30


def test_edge_text_label_uses_edge_text_px() -> None:
    fonts = slide_fonts(SlideSpec(figure_width_in=8.75), 2400)
    text = _build(skin=slide_skin(fonts), edge_marker="Decrypt")
    edge = re.search(r'<mxCell id="e1"[^>]*style="([^"]*)"', text)
    assert edge and f"fontSize={fonts.edge_text_px:g};" in edge.group(1)


def test_measured_text_never_shorter_than_tight_estimate() -> None:
    from dataclasses import replace

    fonts = slide_fonts(SlideSpec(figure_width_in=8.75), 1200)
    tight = replace(DEFAULT_SKIN, font_px=fonts.furniture_px)
    measured = slide_skin(fonts)

    def flow_h(skin) -> int:
        text = _build(skin=skin)
        m = re.search(r'id="flow-legend".*?width="(\d+)" height="(\d+)"', text, re.S)
        assert m
        return int(m.group(1)) * 1000 + int(m.group(2))

    assert flow_h(measured) >= flow_h(tight)


def test_callout_auto_size_wraps_and_grows() -> None:
    text = "Secrets Manager rotates the database password every thirty days"
    plain = Callout(id="c", text=text, x=0, y=0, w=200, h=60)
    auto = Callout(id="c", text=text, x=0, y=0, w=200, h=60, auto_size=True)
    assert measure_callout(plain) == ([text], 60)
    lines, height = measure_callout(auto)
    assert len(lines) > 1 and height > 60
    assert " ".join(lines) == text
    assert f'height="{height}"' in callout_cell(auto)
    assert "&#10;" in callout_cell(auto)
    assert 'height="60"' in callout_cell(plain)


def test_callout_auto_size_font() -> None:
    c = Callout(id="c", text="one two", x=0, y=0, w=300, h=20, auto_size=True, font_px=30)
    assert "fontSize=30;" in callout_cell(c)
    # a long word is kept whole rather than split
    lines, _ = measure_callout(Callout(id="c", text="x" * 80, x=0, y=0, w=100, auto_size=True))
    assert lines == ["x" * 80]


def test_builtin_icon_caption_wrap_opt_out() -> None:
    node = Node(id="n", label="App A, App B", x=0, y=0)
    style = "shape=mxgraph.aws4.resourceIcon;whiteSpace=wrap;html=1"
    legacy = builtin_icon(style)(node, "1")
    assert "whiteSpace=wrap" in legacy
    assert legacy == builtin_icon(style, wrap_caption=True)(node, "1")
    free = builtin_icon(style, wrap_caption=False)(node, "1")
    assert "whiteSpace" not in free and "html=1" in free


def test_title_cell_default_unchanged() -> None:
    assert 'fontSize=16;fontStyle=1" vertex="1" parent="1"' in title_cell("t")
    assert 'height="30"' in title_cell("t")
