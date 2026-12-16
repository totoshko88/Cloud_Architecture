"""Callouts as routing obstacles, ``side="below"`` and slide node-caption fonts
(1.23.0 PR5). All opt-in: a default callout, a default ``CalloutSpec`` and a
default ``Skin`` are byte-identical to 1.22.0. No icon pack is needed.
"""

from __future__ import annotations

import re
from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.diagram_layout import (
    DEFAULT_SKIN,
    Callout,
    Edge,
    Node,
    Skin,
    build_diagram,
    builtin_icon,
    callout_cell,
)
from rule_engine.drawio_model import parse_drawio
from rule_engine.geometry import (
    build_geometry,
    check_edge_crosses_legend,
    check_edge_crosses_obstacle,
    edge_polyline,
    segment_crosses_box,
)
from rule_engine.geometry.model import Box
from rule_engine.layout.callouts import callout_boxes, placed_callouts
from rule_engine.layout.model import CalloutSpec
from rule_engine.slide import SlideFonts, slide_skin

_TITLE = "aws probe — 1 / r | 2026-12-16 | v1"
_ICON = builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;fillColor=#ED7100;"
)


def _doc(callouts=(), skin=None) -> str:
    nodes = [Node("a", "Alpha", 200, 100, _ICON), Node("b", "Beta", 200, 400, _ICON)]
    edges = [Edge("e1", "a", "b", "1", exit=(0.5, 1.0), entry=(0.5, 0.0))]
    return build_diagram(
        diagram_id="d",
        diagram_name="d",
        title=_TITLE,
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. a to b"],
        legend_x=600,
        callouts=list(callouts),
        skin=skin,
    )


def _geo(text: str):
    return build_geometry(parse_drawio(text.encode(), path="x")[0])


def _hits(geo, box: Box) -> bool:
    halo = Box(box.id, box.x - 10, box.y - 10, box.w + 20, box.h + 20)
    return any(
        segment_crosses_box(p, q, halo, inset=0.0)
        for e in geo.edges
        for p, q in zip(edge_polyline(geo, e), edge_polyline(geo, e)[1:], strict=False)
    )


# --------------------------------------------------------------------------- #
# 1. Obstacle callouts
# --------------------------------------------------------------------------- #
def test_default_callout_cell_is_unchanged_and_not_an_obstacle():
    c = Callout("c1", "note", 10, 20)
    assert "kiroObstacle" not in callout_cell(c)
    geo = _geo(_doc([Callout("c1", "note", 150, 230)]))
    assert geo.text_obstacles == set()
    assert check_edge_crosses_obstacle(geo) == []


def test_plain_callout_is_crossed_and_obstacle_callout_is_routed_round():
    plain = _geo(_doc([Callout("c1", "note", 150, 230)]))
    assert _hits(plain, plain.text_boxes["c1"])  # the default route runs through it
    text = _doc([Callout("c1", "note", 150, 230, obstacle=True)])
    assert "kiroObstacle=1" in text
    geo = _geo(text)
    assert geo.text_obstacles == {"c1"}
    assert not _hits(geo, geo.text_boxes["c1"])
    assert check_edge_crosses_obstacle(geo) == []
    assert not [f for f in check_edge_crosses_legend(geo) if f[1] == "c1"]


def test_obstacle_callout_is_reported_when_no_route_clears_it():
    # A hand-built document: a route straight through an obstacle box.
    text = _doc([Callout("c1", "note", 150, 230, obstacle=True)])
    geo = _geo(text)
    e = geo.edges[0]
    through = replace(geo, edges=[replace(e, points=[], exit=(0.5, 1.0), entry=(0.5, 0.0))])
    assert check_edge_crosses_obstacle(through) == [("e1", "c1")]
    assert ("e1", "c1") in check_edge_crosses_legend(through)


def test_placed_callouts_copy_the_obstacle_flag():
    from rule_engine.layout import layout
    from tests.test_fde_layout_1_21_0 import _callout_spec

    placed = layout(_callout_spec([("n1", "x", "b0", "right", True)]), strict=False)
    assert [c.obstacle for c in placed_callouts(placed)] == [True]
    placed = layout(_callout_spec([("n1", "x", "b0")]), strict=False)
    assert [c.obstacle for c in placed_callouts(placed)] == [False]


# --------------------------------------------------------------------------- #
# 2. side="below"
# --------------------------------------------------------------------------- #
def _below_spec(callouts):
    from tests.test_fde_layout_1_21_0 import _callout_spec

    return _callout_spec(callouts)


def test_below_callout_sits_centred_under_its_node_caption():
    from rule_engine.layout import layout

    placed = layout(_below_spec([("n1", "note", "b0", "below")]), strict=False)
    box = callout_boxes(placed.spec, placed.nodes, placed.containers)["n1"]
    anchor = placed.nodes["b0"]
    assert box.y >= anchor.bottom + 30  # below the caption band
    assert abs((box.x + box.w / 2) - (anchor.x + anchor.w / 2)) <= 10
    assert box.x % 10 == 0 and box.y % 10 == 0


def test_below_callout_under_a_container_and_stacking():
    from rule_engine.layout import layout

    placed = layout(
        _below_spec([("n1", "first", "region", "below"), ("n2", "second", "region", "below")]),
        strict=False,
    )
    boxes = callout_boxes(placed.spec, placed.nodes, placed.containers)
    region = placed.containers["region"]
    assert boxes["n1"].y >= region.bottom
    assert boxes["n2"].y >= boxes["n1"].bottom + 10  # stacked, not overlapping


def test_below_and_right_are_valid_and_other_sides_are_rejected():
    from rule_engine.layout import layout
    from rule_engine.layout.base import SpecError

    layout(_below_spec([("n1", "x", "b0", "below")]), strict=False)
    with pytest.raises(SpecError, match="use 'right' or 'below'"):
        layout(_below_spec([("n1", "x", "b0", "left")]), strict=False)


def test_right_callouts_unchanged_by_a_below_sibling():
    from rule_engine.layout import layout

    a = layout(_below_spec([("n1", "x", "b0")]), strict=False)
    b = layout(_below_spec([("n1", "x", "b0"), ("n2", "y", "b1", "below")]), strict=False)
    ra = callout_boxes(a.spec, a.nodes, a.containers)["n1"]
    rb = callout_boxes(b.spec, b.nodes, b.containers)["n1"]
    assert (ra.x, ra.y, ra.w, ra.h) == (rb.x, rb.y, rb.w, rb.h)


# --------------------------------------------------------------------------- #
# 3. Slide node-caption fonts
# --------------------------------------------------------------------------- #
def _node_font(text: str, nid: str) -> str | None:
    m = re.search(r'<mxCell id="' + nid + r'"[^>]*?style="([^"]*)"', text)
    assert m is not None
    f = re.search(r"(?:^|;)fontSize=([0-9.]+)", m.group(1))
    return f.group(1) if f else None


def test_default_skin_keeps_node_caption_font():
    assert DEFAULT_SKIN.label_px is None
    assert _doc() == _doc(skin=DEFAULT_SKIN)


def test_label_px_scales_node_captions_only():
    text = _doc(skin=Skin(label_px=20))
    assert _node_font(text, "a") == "20" and _node_font(text, "b") == "20"
    geo = _geo(text)
    assert geo.nodes["a"].font_px == 20.0


def test_slide_skin_captions_is_opt_in():
    fonts = SlideFonts(18, 18, 16, 16, 16)
    assert slide_skin(fonts).label_px is None
    assert slide_skin(fonts, captions=True).label_px == 18


# --------------------------------------------------------------------------- #
# 4. Determinism
# --------------------------------------------------------------------------- #
@settings(max_examples=15, deadline=None)
@given(
    cx=st.integers(min_value=5, max_value=25).map(lambda v: v * 10),
    cy=st.integers(min_value=19, max_value=30).map(lambda v: v * 10),
    obstacle=st.booleans(),
)
def test_property_obstacle_build_is_deterministic(cx, cy, obstacle):
    c = [Callout("c1", "note", cx, cy, obstacle=obstacle)]
    assert _doc(c) == _doc(c)


@settings(max_examples=25, deadline=None)
@given(
    order=st.permutations(["n1", "n2", "n3"]),
    anchors=st.lists(st.sampled_from(["a", "b", "box"]), min_size=3, max_size=3),
)
def test_property_below_boxes_ignore_declaration_order(order, anchors):
    nodes = {"a": Box("a", 100, 100, 78, 78), "b": Box("b", 400, 100, 78, 78)}
    containers = {"box": Box("box", 60, 60, 500, 200)}
    by_id = {
        i: CalloutSpec(i, f"note {i}", a, "below") for i, a in zip(["n1", "n2", "n3"], anchors)
    }

    def boxes(ids):
        from tests.test_fde_layout_1_21_0 import _callout_spec

        spec = replace(_callout_spec([]), callouts=tuple(by_id[i] for i in ids))
        return callout_boxes(spec, nodes, containers, right=600)

    assert boxes(order) == boxes(["n1", "n2", "n3"])
