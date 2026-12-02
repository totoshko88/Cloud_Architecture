"""Property tests for ``orthogonalise.orthogonalise_text`` (1.15.0 part B).

The input is a hand-written two-node ``.drawio`` with one pinned edge whose
waypoints Hypothesis chooses, so the property exercises the XML round trip
(``parse_drawio`` -> ``build_geometry`` -> rewrite) and not just the kernel.
The Hypothesis profile is the shared ``honest-gates`` one; no seed is fixed.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import geometry as geo
from rule_engine.drawio_model import parse_drawio
from rule_engine.orthogonalise import orthogonalise_text

_NODE = (
    '<mxCell id="{id}" value="{id}" style="shape=mxgraph.aws4.resourceIcon;'
    "resIcon=mxgraph.aws4.lambda;fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;"
    'html=1;verticalLabelPosition=bottom;verticalAlign=top;align=center;fontSize=12" '
    'vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="78" height="78" '
    'as="geometry" /></mxCell>'
)
_EDGE = (
    '<mxCell id="e1" value="1" style="edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;'
    "endArrow=open;endFill=0;strokeWidth=1.5;exitX={ex};exitY={ey};"
    'entryX={nx};entryY={ny};fontSize=12" edge="1" parent="1" source="a" target="b">'
    "{geom}</mxCell>"
)


def _doc(ey, ny, wps, sx=100, sy=200, tx=500, ty=200):
    # draw.io writes an empty edge geometry self-closing; the rewrite only
    # expands that form (see the 07 deliverable, observations).
    geom = '<mxGeometry relative="1" as="geometry" />'
    if wps:
        pts = "".join(f'<mxPoint x="{x}" y="{y}" />' for x, y in wps)
        geom = (
            f'<mxGeometry relative="1" as="geometry"><Array as="points">{pts}</Array></mxGeometry>'
        )
    return (
        '<mxfile><diagram id="d" name="p"><mxGraphModel gridSize="10"><root>'
        '<mxCell id="0" /><mxCell id="1" parent="0" />'
        + _NODE.format(id="a", x=sx, y=sy)
        + _NODE.format(id="b", x=tx, y=ty)
        + _EDGE.format(ex=1, ey=ey, nx=0, ny=ny, geom=geom)
        + "</root></mxGraphModel></diagram></mxfile>"
    )


@st.composite
def documents(draw):
    ey = draw(st.sampled_from([0.25, 0.5, 0.75]))
    ny = draw(st.sampled_from([0.25, 0.5, 0.75]))
    sx, sy = draw(st.integers(0, 10)) * 10, draw(st.integers(0, 20)) * 10
    tx, ty = sx + draw(st.integers(24, 60)) * 10, draw(st.integers(0, 20)) * 10
    lo = sx + 90
    wps = draw(
        st.lists(
            st.tuples(st.integers(lo, tx - 20), st.integers(-100, 400)),
            min_size=0,
            max_size=4,
        )
    )
    return _doc(ey, ny, sorted(wps), sx, sy, tx, ty)


def _edge(text):
    page = parse_drawio(text, path="t.drawio")[0]
    g = geo.build_geometry(page)
    (e,) = g.edges
    return g, e


@given(doc=documents())
def test_every_leg_is_axis_aligned_after_the_rewrite(doc):
    out, _changed = orthogonalise_text(doc)
    g, e = _edge(out)
    poly = geo.edge_polyline(g, e)
    assert all(geo.leg_axis(a, b) in {"H", "V", "0"} for a, b in zip(poly, poly[1:]))


@given(doc=documents())
def test_node_boxes_and_edge_endpoints_are_preserved(doc):
    before, e0 = _edge(doc)
    out, _ = orthogonalise_text(doc)
    after, e1 = _edge(out)
    assert after.nodes == before.nodes
    assert (e1.id, e1.source, e1.target) == (e0.id, e0.source, e0.target)
    # The contact only moves along its face: x stays on the right / left face.
    assert e1.exit[0] == e0.exit[0] and e1.entry[0] == e0.entry[0]


@given(doc=documents())
def test_contacts_land_on_the_grid_along_their_face(doc):
    out, _ = orthogonalise_text(doc)
    g, e = _edge(out)
    poly = geo.edge_polyline(g, e)
    # The style token keeps 4 decimals, so a contact can sit 0.001px off the grid.
    assert abs(poly[0][1] - round(poly[0][1], -1)) < 0.01
    assert abs(poly[-1][1] - round(poly[-1][1], -1)) < 0.01


def test_one_pass_is_a_fixed_point_minimal_example():
    doc = _doc(0.25, 0.25, [(90, 0), (91, -6)], sx=0, sy=0, tx=240, ty=0)
    once, _ = orthogonalise_text(doc)
    twice, _ = orthogonalise_text(once)
    assert twice == once


@given(doc=documents())
def test_rewrite_reaches_a_fixed_point_within_two_passes(doc):
    # The stretch-on-snapped-coordinates fix made the common case single-pass;
    # what is left is a snapped backtrack (see the strict xfail below), which a
    # second pass settles.
    once, _ = orthogonalise_text(doc)
    twice, _ = orthogonalise_text(once)
    thrice, _ = orthogonalise_text(twice)
    assert thrice == twice


@given(doc=documents())
def test_only_the_edge_cell_is_rewritten(doc):
    out, _ = orthogonalise_text(doc)
    strip = lambda t: t.split('<mxCell id="e1"')[0]  # noqa: E731
    assert strip(out) == strip(doc)
    assert out.count("<mxCell") == doc.count("<mxCell")


@given(doc=documents())
def test_changed_ids_name_only_edges_that_exist(doc):
    out, changed = orthogonalise_text(doc)
    assert set(changed) <= {"e1"}
    assert (out == doc) == (changed == [])


@given(doc=documents())
def test_rewrite_is_deterministic(doc):
    assert orthogonalise_text(doc) == orthogonalise_text(doc)


@given(ey=st.sampled_from([0.25, 0.5, 0.75]))
def test_a_floating_contact_is_left_untouched(ey):
    doc = _doc(ey, 0.5, [(300, 40), (300, 300)]).replace(f"exitX=1;exitY={ey};", "")
    out, changed = orthogonalise_text(doc)
    assert out == doc and changed == []


@pytest.mark.xfail(
    strict=True,
    reason="Follow-up: grid snapping can turn a backtrack into a duplicate waypoint "
    "that only a second pass removes. Collapsing after the snap fixes it but moves "
    "two waypoints (10px, y 1090 -> 1080) in the kubernetes landscape golden, so it "
    "needs a deliberate golden regeneration.",
)
def test_one_pass_is_a_fixed_point_after_a_snapped_backtrack():
    doc = _doc(0.5, 0.5, [(193, -50), (300, 99), (444, -57), (450, 225)], 10, 70, 470, 60)
    once, _ = orthogonalise_text(doc)
    twice, _ = orthogonalise_text(once)
    assert twice == once
