"""1.23.0 PR A1: one caption model (``geometry.caption_box``) for lint and geometry.

Defaults reproduce ``node_caption_box`` byte for byte; only an explicit
``verticalLabelPosition`` token moves the caption (FB-49, FB-120). Also pins the
``pin-crosses-caption`` reason, the ``verticalAlign=middle`` / rotated-side
container caption placement (FB-28) and the FB-27 ``pin-pulled`` report line.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import diagram_layout as dl
from rule_engine import geometry as geo
from rule_engine.geometry import Box, DiagramGeometry
from rule_engine.geometry.captions import (
    caption_box,
    caption_placement,
    node_caption_box,
    rotated_caption_side,
)
from rule_engine.geometry.model import EdgeGeom

_label = st.text(alphabet="abcdefghij -_<>/", max_size=60)
_box = st.builds(
    lambda x, y, w, h, f: Box("n", x, y, w, h, f),
    st.floats(0, 2000),
    st.floats(0, 2000),
    st.sampled_from([48.0, 64.0, 78.0, 100.0]),
    st.sampled_from([48.0, 64.0, 78.0, 100.0]),
    st.sampled_from([12.0, 14.0, 18.0]),
)
_DEFAULT_STYLES = st.sampled_from(
    [
        "",
        "image;html=1;aspect=fixed;fontSize=12",
        "image;html=1;spacingTop=10;fontSize=12",  # no label-position token: ignored (FB-120)
    ]
)


def _geo(box: Box, label: str, style: str) -> DiagramGeometry:
    g = DiagramGeometry()
    g.nodes["n"] = box
    g.node_labels["n"] = label
    g.node_styles["n"] = style
    return g


@given(_box, _label, _DEFAULT_STYLES)
def test_default_style_equals_node_caption_box(box, label, style):
    assert caption_box(_geo(box, label, style), "n") == node_caption_box(box, label)


@given(_box, _label)
def test_explicit_bottom_with_no_offset_equals_node_caption_box(box, label):
    style = "verticalLabelPosition=bottom;verticalAlign=top;align=center"
    assert caption_box(_geo(box, label, style), "n") == node_caption_box(box, label)


def test_unknown_node_is_none():
    assert caption_box(DiagramGeometry(), "x") is None


_ICON = Box("n", 100.0, 100.0, 78.0, 78.0)


@pytest.mark.parametrize(
    ("style", "check"),
    [
        ("verticalLabelPosition=top", lambda c: c.bottom == _ICON.y),
        ("verticalLabelPosition=bottom;spacingTop=10", lambda c: c.y == _ICON.bottom + 10),
        ("verticalLabelPosition=middle", lambda c: abs(c.y + c.h / 2 - (_ICON.y + 39)) < 1e-6),
        (
            "verticalLabelPosition=middle;labelPosition=right;align=left",
            lambda c: c.x == _ICON.right,
        ),
        (
            "verticalLabelPosition=middle;labelPosition=left",
            lambda c: c.right == _ICON.x,
        ),
        (
            "verticalLabelPosition=bottom;align=left",
            lambda c: c.x == _ICON.x and c.w > _ICON.w,
        ),
        (
            "verticalLabelPosition=bottom;align=right",
            lambda c: c.right == _ICON.right and c.w > _ICON.w,
        ),
    ],
)
def test_each_style_token(style, check):
    c = caption_box(_geo(_ICON, "a really long service caption", style), "n")
    assert c is not None and check(c), (style, c)


def test_text_only_drops_icon_floor():
    g = _geo(_ICON, "ab", "")
    assert caption_box(g, "n").w == _ICON.w
    assert caption_box(g, "n", text_only=True).w == pytest.approx(14.0)


# -- FB-49 / FB-120 through the lint checks ----------------------------------


def _two_nodes(style_b: str) -> DiagramGeometry:
    g = DiagramGeometry()
    g.nodes["a"] = Box("a", 100.0, 100.0, 78.0, 78.0)
    g.nodes["b"] = Box("b", 100.0, 400.0, 78.0, 78.0)
    g.nodes["c"] = Box("c", 400.0, 100.0, 78.0, 78.0)
    g.node_labels.update({"a": "aaa", "b": "bbb", "c": "ccc"})
    g.node_styles.update({"a": "", "b": style_b, "c": ""})
    # a -> c passes under node b's icon row? no: a horizontal run at y=215
    # sits in b's DEFAULT caption band only when b is above that y.
    g.nodes["b"] = Box("b", 250.0, 150.0, 78.0, 78.0)
    g.edges.append(
        EdgeGeom(
            "e", "a", "c", True, (1.0, 1.0), (0.0, 1.0), points=[(178.0, 250.0), (400.0, 250.0)]
        )
    )
    return g


def test_fb49_caption_above_icon_has_no_false_crossing():
    # b's default caption (y 228..258) is crossed by the run at y=250 ...
    assert geo.check_edge_crosses_label(_two_nodes(""), caption_width=True) == [("e", "b")]
    # ... a caption drawn above the icon is not.
    above = _two_nodes("verticalLabelPosition=top;verticalAlign=bottom")
    assert geo.check_edge_crosses_label(above, caption_width=True) == []


def test_fb120_spacing_top_shifts_the_caption():
    shifted = _two_nodes("verticalLabelPosition=bottom;spacingTop=60")
    assert geo.check_edge_crosses_label(shifted, caption_width=True) == []


def test_pin_crosses_caption_only_for_a_pinned_edge():
    g = _two_nodes("")
    assert geo.check_pin_crosses_caption(g) == []
    g.edges[0].pinned = True
    assert geo.check_pin_crosses_caption(g) == [("e", "b")]


# -- container caption placement (FB-28) --------------------------------------


def test_caption_placement_middle_and_rotated_side():
    assert caption_placement("verticalAlign=middle") == "middle"
    assert caption_placement("verticalAlign=bottom") == "bottom"
    assert caption_placement("horizontal=0") == "rotated"
    assert rotated_caption_side("horizontal=0") == "left"
    assert rotated_caption_side("horizontal=0;verticalAlign=bottom") == "right"


def test_middle_caption_band_is_centred_and_rotated_right_hugs_right_edge():
    c = Box("c", 0.0, 0.0, 400.0, 200.0)
    mid, _ = geo.container_caption_geom("name", "verticalAlign=middle;align=left", c)
    assert mid.y == pytest.approx((200.0 - mid.h) / 2.0)
    rot, _ = geo.container_caption_geom("name", "horizontal=0;verticalAlign=bottom", c)
    assert rot.right == pytest.approx(c.right)
    left, _ = geo.container_caption_geom("name", "horizontal=0", c)
    assert left.x == c.x


# -- FB-27: the pull is reported ----------------------------------------------

_ICN = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)


def _pin_doc(points, report):
    nodes = [dl.Node("a", "a", 100, 100, render=_ICN), dl.Node("b", "b", 320, 400, render=_ICN)]
    edges = [dl.Edge("e1", "a", "b", "1", exit=(0.5, 1.0), entry=(0.5, 0.0), points=points)]
    return dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title="aws t — 123456789012 / us-east-1 | 2026-10-19 | v1",
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. x"],
        legend_x=900,
        page_w=1200,
        page_h=800,
        respect_pins=True,
        pinned_ids=("e1",),
        reroute_report=report,
    )


def test_illegal_pin_is_reported_as_pulled():
    report: list[str] = []
    _pin_doc(((140.0, 290.0), (355.0, 330.0)), report)  # diagonal leg: pulled
    assert [r for r in report if r.startswith("pin-pulled:e1:")], report


def test_legal_pin_is_not_reported():
    report: list[str] = []
    _pin_doc(((140.0, 340.0), (360.0, 340.0)), report)
    assert not [r for r in report if r.startswith("pin-pulled:")], report


def test_lint_reports_pin_crosses_caption_reason(tmp_path):
    from rule_engine.cli import parse_artifacts
    from rule_engine.linter import lint

    nodes = [
        dl.Node("a", "service-a", 200, 200, render=_ICN),
        dl.Node("b", "service-b", 200, 400, render=_ICN),
    ]
    edges = [dl.Edge("e1", "a", "b", "1", exit=(0.5, 1.0), entry=(0.5, 0.0))]
    text = dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title="aws t — 123456789012 / us-east-1 | 2026-10-19 | v1",
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. x"],
        legend_x=900,
        page_w=1200,
        page_h=900,
        caption_safe=False,
    )
    reasons = {}
    for pinned in (False, True):
        t = (
            text.replace("edgeStyle=orthogonalEdgeStyle", "kiroPin=1;edgeStyle=orthogonalEdgeStyle")
            if pinned
            else text
        )
        p = tmp_path / f"{int(pinned)}" / "01-t.drawio"
        p.parent.mkdir()
        p.write_text(t, encoding="utf-8")
        reasons[pinned] = {
            f.get("reason")
            for art in parse_artifacts(str(p))
            for f in lint(art)["findings"]
            if f["rule"] == "edge-crosses-label"
        }
    assert reasons[False] == {"edge-crosses-own-label"}
    assert reasons[True] == {"pin-crosses-caption"}
