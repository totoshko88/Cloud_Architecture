"""Crossing repair removes a pair of edges that cross each other twice.

Two edges, each with a right exit and a left entry, run past each other's
corner so they cross twice. No single face swap removes that, but moving one
interior leg past the other edge's corner does. Plain cells only (no icon
assets, no captions), so the test needs no vendor pack.
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine import geometry as geo
from rule_engine.crossing_repair import crossing_pairs, plan_crossing_repair_geo
from rule_engine.drawio_model import parse_drawio

Pt = tuple[int, int]

# name: (x, y, w, h)
_NODES = {
    "s1": (0, 100, 40, 40),
    "t1": (440, 0, 40, 40),
    "s2": (0, 500, 40, 40),
    "t2": (440, 60, 40, 40),
}
# id: (source, target, exit (x, y), entry (x, y), waypoints)
_EDGES = {
    "e1": ("s1", "t1", (1, 0.5), (0, 0.5), [(80, 120), (80, 300), (400, 300), (400, 20)]),
    "e2": ("s2", "t2", (1, 0.5), (0, 0.5), [(60, 520), (60, 600), (380, 600), (380, 80)]),
}


def _xml(dx: int = 0, dy: int = 0) -> str:
    cells = [
        '<mxCell id="0"/>',
        '<mxCell id="1" parent="0"/>',
        '<mxCell id="acct" value="acct" style="rounded=0;dashed=1;fillColor=none;html=1" '
        'vertex="1" parent="1"><mxGeometry x="{}" y="{}" width="560" height="720" '
        'as="geometry"/></mxCell>'.format(-40 + dx, -60 + dy),
    ]
    for nid, (x, y, w, h) in _NODES.items():
        cells.append(
            f'<mxCell id="{nid}" value="" style="rounded=0;html=1" vertex="1" parent="1">'
            f'<mxGeometry x="{x + dx}" y="{y + dy}" width="{w}" height="{h}" as="geometry"/>'
            "</mxCell>"
        )
    for eid, (s, t, ex, en, pts) in _EDGES.items():
        wps = "".join(f'<mxPoint x="{x + dx}" y="{y + dy}"/>' for x, y in pts)
        cells.append(
            f'<mxCell id="{eid}" value="1" style="edgeStyle=orthogonalEdgeStyle;'
            f"exitX={ex[0]};exitY={ex[1]};exitPerimeter=0;entryX={en[0]};entryY={en[1]};"
            f'entryPerimeter=0;endArrow=open;endFill=0" edge="1" parent="1" '
            f'source="{s}" target="{t}"><mxGeometry relative="1" as="geometry">'
            f'<Array as="points">{wps}</Array></mxGeometry></mxCell>'
        )
    return (
        '<mxfile><diagram id="d" name="d"><mxGraphModel gridSize="10"><root>'
        + "".join(cells)
        + "</root></mxGraphModel></diagram></mxfile>"
    )


def _geo(dx: int = 0, dy: int = 0):
    return geo.build_geometry(parse_drawio(_xml(dx, dy), path="t.drawio")[0])


def _total(g) -> int:
    return sum(n for *_, n in crossing_pairs(g))


def test_fixture_starts_with_one_double_cross():
    assert geo.edge_pair_double_crossings(_geo()) == [("e1", "e2", 2)]


def test_repair_removes_the_double_cross():
    g = _geo()
    plan, work = plan_crossing_repair_geo(g)
    assert plan.routes, "a leg shift should be planned"
    assert geo.edge_pair_double_crossings(work) == []
    assert _total(work) <= _total(g)


def test_repair_is_deterministic():
    a = plan_crossing_repair_geo(_geo())[0]
    b = plan_crossing_repair_geo(_geo())[0]
    assert a.routes == b.routes


def test_frozen_pair_is_left_alone():
    plan, work = plan_crossing_repair_geo(_geo(), frozen={"e1", "e2"})
    assert not plan.routes
    assert geo.edge_pair_double_crossings(work) == [("e1", "e2", 2)]


@settings(max_examples=25, deadline=None)
@given(st.integers(0, 20), st.integers(0, 20))
def test_repair_is_translation_invariant(kx: int, ky: int):
    """Moving the whole diagram by whole grid steps moves the repaired routes
    by the same amount and still leaves no double cross."""
    dx, dy = kx * 10, ky * 10
    base_routes = plan_crossing_repair_geo(_geo())[0].routes
    plan, work = plan_crossing_repair_geo(_geo(dx, dy))
    assert geo.edge_pair_double_crossings(work) == []
    moved = {
        eid: (r[0], r[1], tuple((x - dx, y - dy) for x, y in r[2]))
        for eid, r in plan.routes.items()
    }
    assert moved == base_routes


_STRUCTURAL = (
    Path(__file__).resolve().parent
    / "fixtures/drawio/double-cross/structural-double-cross.drawio"
)


def test_structural_double_cross_is_removed():
    """A routed diagram (anonymised, icons replaced by plain cells) whose
    pair ``e2`` x ``e6`` crosses twice and no face swap helps: ``e2`` leaves
    through its own caption, ``e6`` has no other legal corridor. Moving
    ``e2``'s horizontal leg above ``e6``'s corner removes both crossings."""
    g = geo.build_geometry(parse_drawio(_STRUCTURAL.read_text(encoding="utf-8"), path="s")[0])
    assert geo.edge_pair_double_crossings(g) == [("e2", "e6", 2)]
    plan, work = plan_crossing_repair_geo(g)
    assert geo.edge_pair_double_crossings(work) == []
    assert _total(work) <= _total(g)
    assert set(plan.routes) == {"e2"}
