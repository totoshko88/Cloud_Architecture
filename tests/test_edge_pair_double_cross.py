"""``edge-pair-double-cross``: a pair of edges whose routes cross 2+ times.

Synthetic polylines only (plain cells, no icon assets). Each edge ends on a
10x10 node whose centre is the polyline endpoint, so the route the geometry
reads is exactly the polyline the test wrote.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rule_engine import geometry as geo
from rule_engine.cli import parse_artifacts
from rule_engine.drawio_model import parse_drawio
from rule_engine.linter import lint

Pt = tuple[int, int]


def _xml(routes: dict[str, list[Pt]]) -> str:
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    for eid, pts in routes.items():
        for tag, (x, y) in (("s", pts[0]), ("t", pts[-1])):
            cells.append(
                f'<mxCell id="{eid}{tag}" value="" style="rounded=0;html=1" vertex="1" parent="1">'
                f'<mxGeometry x="{x - 5}" y="{y - 5}" width="10" height="10" as="geometry"/></mxCell>'
            )
        wps = "".join(f'<mxPoint x="{x}" y="{y}"/>' for x, y in pts[1:-1])
        cells.append(
            f'<mxCell id="{eid}" value="1" style="edgeStyle=orthogonalEdgeStyle;'
            'exitX=0.5;exitY=0.5;entryX=0.5;entryY=0.5" edge="1" parent="1" '
            f'source="{eid}s" target="{eid}t"><mxGeometry relative="1" as="geometry">'
            f'<Array as="points">{wps}</Array></mxGeometry></mxCell>'
        )
    return (
        '<mxfile><diagram id="d" name="d"><mxGraphModel><root>'
        + "".join(cells)
        + "</root></mxGraphModel></diagram></mxfile>"
    )


def _geo(routes):
    return geo.build_geometry(parse_drawio(_xml(routes), path="t.drawio")[0])


# A: right, down, right, down. Axis-aligned legs only.
_A = [(0, 0), (300, 0), (300, 300), (440, 300), (440, 400)]
_TWICE = [(0, 200), (350, 200), (350, 340), (400, 340)]  # crosses A's V and A's H
_ONCE = [(0, 200), (400, 200)]  # crosses A's V only
_ZERO = [(0, 500), (400, 500)]


def test_counts_twice_once_zero():
    assert geo.polyline_crossing_count(_A, _TWICE) == 2
    assert geo.polyline_crossing_count(_A, _ONCE) == 1
    assert geo.polyline_crossing_count(_A, _ZERO) == 0


def test_geometry_reports_only_the_double():
    g = _geo({"a": _A, "b": _TWICE, "c": _ONCE, "d": _ZERO})
    assert geo.edge_pair_double_crossings(g) == [("a", "b", 2)]


def test_negative_once_and_zero():
    g = _geo({"a": _A, "c": _ONCE, "d": _ZERO})
    assert geo.edge_pair_double_crossings(g) == []


def test_deterministic_and_order_independent():
    r = {"a": _A, "b": _TWICE, "c": _ONCE}
    first = geo.edge_pair_double_crossings(_geo(r))
    again = geo.edge_pair_double_crossings(_geo(r))
    rev = geo.edge_pair_double_crossings(_geo(dict(reversed(list(r.items())))))
    assert first == again == rev == [("a", "b", 2)]


def _findings(tmp_path, routes):
    path = tmp_path / "t.drawio"
    path.write_text(_xml(routes), encoding="utf-8")
    return [
        f
        for art in parse_artifacts(str(path))
        for f in lint(art)["findings"]
        if f["rule"] == "edge-pair-double-cross"
    ]


def test_rule_positive(tmp_path):
    got = _findings(tmp_path, {"a": _A, "b": _TWICE, "c": _ONCE})
    assert len(got) == 1
    assert got[0]["severity"] == "WARNING"
    assert sorted(got[0]["offenders"]) == ["a", "b"]
    assert got[0]["reason"] == "double-cross:axb=2"


def test_rule_negative(tmp_path):
    assert _findings(tmp_path, {"a": _A, "c": _ONCE, "d": _ZERO}) == []


_coord = st.integers(min_value=0, max_value=20).map(lambda v: v * 10)


@st.composite
def _route(draw):
    """An axis-aligned polyline: alternating H / V legs from a start point."""
    x, y = draw(_coord), draw(_coord)
    pts = [(x, y)]
    horizontal = draw(st.booleans())
    for _ in range(draw(st.integers(min_value=1, max_value=5))):
        if horizontal:
            x = draw(_coord)
        else:
            y = draw(_coord)
        horizontal = not horizontal
        if (x, y) != pts[-1]:
            pts.append((x, y))
    return pts if len(pts) >= 2 else [(x, y), (x + 10, y)]


@given(a=_route(), b=_route())
def test_property_symmetric_and_rule_iff_two_or_more(a, b):
    n = geo.polyline_crossing_count(a, b)
    assert n == geo.polyline_crossing_count(b, a)
    found = geo.edge_pair_double_crossings(_geo({"a": a, "b": b}))
    # The geometry route is the written polyline up to collinear points, so
    # compare against the geometry's own count for the same pair.
    ga = _geo({"a": a, "b": b})
    pa, pb = (geo.edge_polyline(ga, e) for e in sorted(ga.edges, key=lambda e: e.id))
    m = geo.polyline_crossing_count(pa, pb)
    assert m == geo.polyline_crossing_count(pb, pa)
    assert bool(found) == (m >= 2)
    if found:
        assert found == [("a", "b", m)]
