"""Property tests for marker placement in ``rule_engine.geometry``.

1.15.0 part B. Targets: :func:`marker_anchor`, :func:`near_source_label_pos` and
:func:`resolve_marker_collisions`.

Documented semantics relied on (read from the docstrings, not invented):

* ``marker_anchor``: a signed arc-length fraction, ``-1`` the source end, ``0``
  the midpoint, ``+1`` the target end, measured in Manhattan length; ``None``
  for fewer than two points; an unpinned marker (``None``) is the midpoint.
* ``near_source_label_pos``: ``None`` for a route no longer than
  ``LONG_EDGE_MARKER_LEN``, else the signed fraction of the point
  ``min(0.5 * total, LONG_EDGE_MARKER_OFFSET)`` down the run from the source.
* ``resolve_marker_collisions``: returns only edges that actually move, the
  result is a pure function of the geometry, and a diagram with no marker
  conflict returns ``{}``.

``resolve_marker_collisions`` does not promise to leave an explicitly pinned
marker alone (phase 1 and 2 slide any marker), so no property here claims it.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from rule_engine import geometry as geo
from tests.strategies import marker_geometries, monotone_polylines, orthogonal_polylines, polylines

_EPS = 1e-6


def _manhattan(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _total(poly):
    return sum(_manhattan(a, b) for a, b in zip(poly, poly[1:]))


def _dist_to_segment(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / n))
    cx, cy = ax + t * dx, ay + t * dy
    return ((p[0] - cx) ** 2 + (p[1] - cy) ** 2) ** 0.5


def _on_polyline(p, poly):
    return any(_dist_to_segment(p, a, b) < 1e-6 for a, b in zip(poly, poly[1:]))


def _has_zero_leg(poly):
    return any(a == b for a, b in zip(poly, poly[1:]))


_POS = st.floats(min_value=-1.0, max_value=1.0, allow_nan=False)


# --------------------------------------------------------------------------- #
# marker_anchor
# --------------------------------------------------------------------------- #


@given(poly=polylines, pos=_POS)
def test_anchor_lies_on_the_polyline(poly, pos):
    a = geo.marker_anchor(poly, pos)
    assert a is not None
    assert _on_polyline(a, poly)


@given(poly=polylines, pos=st.floats(min_value=-50, max_value=50, allow_nan=False))
def test_anchor_clamps_the_position_to_the_signed_unit_range(poly, pos):
    clamped = max(-1.0, min(1.0, pos))
    assert geo.marker_anchor(poly, pos) == geo.marker_anchor(poly, clamped)


@given(poly=polylines)
def test_anchor_ends_are_the_polyline_ends(poly):
    # Routes with a zero-length leg are excluded: see the strict xfail below.
    assume(_total(poly) > 0 and not _has_zero_leg(poly))
    first = geo.marker_anchor(poly, -1.0)
    last = geo.marker_anchor(poly, 1.0)
    assert first == poly[0]
    assert last is not None
    assert _manhattan(last, poly[-1]) < _EPS


@given(pt=st.tuples(st.integers(-9, 9), st.integers(-9, 9)))
def test_degenerate_routes_have_no_or_a_fixed_anchor(pt):
    assert geo.marker_anchor([], 0.0) is None
    assert geo.marker_anchor([pt], 0.0) is None
    # Zero-length route: every position anchors on the single point.
    assert geo.marker_anchor([pt, pt], 0.5) == pt


@given(poly=polylines)
def test_unpinned_marker_is_the_midpoint(poly):
    assert geo.marker_anchor(poly, None) == geo.marker_anchor(poly, 0.0)


@given(
    p=st.tuples(st.integers(-200, 200), st.integers(-200, 200)),
    q=st.tuples(st.integers(-200, 200), st.integers(-200, 200)),
    pos=_POS,
)
def test_two_point_route_interpolates_linearly(p, q, pos):
    a = geo.marker_anchor([p, q], pos)
    t = (pos + 1.0) / 2.0
    if p == q:
        assert a == p
    else:
        assert a == pytest.approx((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t), abs=1e-6)


@given(poly=orthogonal_polylines(), pos=_POS)
def test_reversing_the_route_mirrors_the_position(poly, pos):
    # Position p on the route is position -p on the reversed route.
    assume(_total(poly) > 0 and not _has_zero_leg(poly))
    fwd = geo.marker_anchor(poly, pos)
    back = geo.marker_anchor(list(reversed(poly)), -pos)
    assert fwd == pytest.approx(back, abs=1e-6)


@pytest.mark.xfail(
    strict=True,
    reason="marker_anchor returns at the first zero-length leg whatever the "
    "position (geometry.py: `if run + ln >= target or ln == 0`). Found by the "
    "1.15.0 geometry properties; remove this marker when the engine is fixed.",
)
def test_zero_length_leg_does_not_pin_the_anchor_to_the_start():
    # Minimal example: a duplicated first waypoint. The midpoint of a 1px route
    # is (0.5, 0), but the anchor comes back at (0, 0).
    assert geo.marker_anchor([(0.0, 0.0), (0.0, 0.0), (1.0, 0.0)], 0.0) == (0.5, 0.0)


@given(poly=monotone_polylines(), a=_POS, b=_POS)
def test_anchor_advances_monotonically_along_a_staircase(poly, a, b):
    # On a right/down staircase the Manhattan distance from the source equals
    # the arc length, so a larger position is never closer to the source.
    lo, hi = sorted((a, b))
    pa = geo.marker_anchor(poly, lo)
    pb = geo.marker_anchor(poly, hi)
    assert _manhattan(poly[0], pa) <= _manhattan(poly[0], pb) + _EPS


@given(poly=monotone_polylines(), pos=_POS)
def test_anchor_arc_length_matches_the_signed_fraction(poly, pos):
    total = _total(poly)
    a = geo.marker_anchor(poly, pos)
    assert _manhattan(poly[0], a) == pytest.approx((pos + 1.0) / 2.0 * total, abs=1e-6)


# --------------------------------------------------------------------------- #
# near_source_label_pos
# --------------------------------------------------------------------------- #


@given(poly=polylines)
def test_near_source_is_none_exactly_for_short_routes(poly):
    pos = geo.near_source_label_pos(poly)
    total = _total(poly)
    if total <= geo.LONG_EDGE_MARKER_LEN:
        assert pos is None
    else:
        assert pos is not None


@given(poly=monotone_polylines())
def test_near_source_stays_in_the_first_half_window(poly):
    pos = geo.near_source_label_pos(poly)
    assume(pos is not None)
    # target = min(0.5 * total, OFFSET): never past the midpoint, never at the source.
    assert -1.0 < pos <= 0.0


@given(poly=monotone_polylines())
def test_near_source_anchor_is_the_documented_distance_from_the_source(poly):
    pos = geo.near_source_label_pos(poly)
    assume(pos is not None)
    total = _total(poly)
    want = min(0.5 * total, geo.LONG_EDGE_MARKER_OFFSET)
    a = geo.marker_anchor(poly, pos)
    # pos is rounded to 6 decimals, so allow 1e-6 of the route length.
    assert _manhattan(poly[0], a) == pytest.approx(want, abs=total * 1e-6 + 1e-6)


@given(poly=orthogonal_polylines(), dx=st.integers(-300, 300), dy=st.integers(-300, 300))
def test_near_source_ignores_translation(poly, dx, dy):
    moved = [(x + dx, y + dy) for x, y in poly]
    assert geo.near_source_label_pos(poly) == geo.near_source_label_pos(moved)


@given(poly=orthogonal_polylines())
def test_near_source_ignores_collinear_midpoints(poly):
    # Splitting a leg in two does not change its length, so nor the position.
    (x0, y0), (x1, y1) = poly[0], poly[1]
    split = [poly[0], ((x0 + x1) / 2.0, (y0 + y1) / 2.0), *poly[1:]]
    assert geo.near_source_label_pos(poly) == geo.near_source_label_pos(split)


# --------------------------------------------------------------------------- #
# resolve_marker_collisions
# --------------------------------------------------------------------------- #


def _apply(g, moves):
    return replace(
        g,
        edges=[replace(e, label_pos=moves[e.id]) if e.id in moves else e for e in g.edges],
    )


@given(g=marker_geometries())
def test_resolve_is_deterministic_and_does_not_mutate_its_input(g):
    before = [(e.id, e.label_pos, tuple(e.points)) for e in g.edges]
    assert geo.resolve_marker_collisions(g) == geo.resolve_marker_collisions(g)
    assert before == [(e.id, e.label_pos, tuple(e.points)) for e in g.edges]


@given(g=marker_geometries())
def test_resolve_moves_only_marker_edges_to_valid_positions(g):
    moves = geo.resolve_marker_collisions(g)
    assert set(moves) <= {e.id for e in g.edges}
    assert all(-1.0 <= v <= 1.0 for v in moves.values())
    # Only edges that actually move are returned.
    base = {e.id: (e.label_pos if e.label_pos is not None else 0.0) for e in g.edges}
    assert all(abs(v - base[k]) > 1e-9 for k, v in moves.items())


@given(g=marker_geometries())
def test_resolve_ignores_edges_without_a_numeric_label(g):
    unlabelled = replace(g, edges=[replace(e, label="peering") for e in g.edges])
    assert geo.resolve_marker_collisions(unlabelled) == {}


@given(g=marker_geometries())
def test_resolve_never_increases_marker_marker_collisions(g):
    before = len(geo.check_marker_collision(g))
    after = len(geo.check_marker_collision(_apply(g, geo.resolve_marker_collisions(g))))
    assert after <= before


@given(g=marker_geometries(max_edges=1))
def test_a_lone_marker_far_from_every_obstacle_does_not_move(g):
    # One marker: no marker pair, no foreign edge, no container. Phase 2 can
    # still move it off a node icon or caption, so require it clear of those.
    assume(not geo.check_marker_icon_collision(g))
    assume(not geo.check_marker_label_collision(g))
    assert geo.resolve_marker_collisions(g) == {}


def _unseparated(g):
    """Every condition ``resolve_marker_collisions`` tries to clear (no containers here)."""
    return (
        geo.check_marker_collision(g)
        or geo.check_marker_icon_collision(g)
        or geo.check_marker_label_collision(g)
        or geo.check_marker_on_edge(g)
    )


@given(g=marker_geometries())
def test_resolve_is_idempotent_once_the_diagram_is_fully_separated(g):
    # Documented: "re-running on an already-separated diagram returns {}".
    # "Separated" means every condition the pass clears holds, not only the
    # marker-marker one (see the falsifying example below).
    settled = _apply(g, geo.resolve_marker_collisions(g))
    assume(not _unseparated(settled))
    assert geo.resolve_marker_collisions(settled) == {}


def _falsifying_geometry():
    """Found by Hypothesis (CI-relevant): a first pass leaves an earlier marker blocked."""
    nodes = {
        f"n{i}": geo.Box(f"n{i}", float(x), float(y), 78.0, 78.0)
        for i, (x, y) in enumerate([(0, 0), (0, 120), (320, 0), (400, 80)])
    }

    def edge(i, s, t, pos, pts=()):
        return geo.EdgeGeom(
            id=f"e{i}",
            source=s,
            target=t,
            orthogonal=True,
            exit=(1.0, 0.5),
            entry=(0.0, 0.5),
            points=list(pts),
            label=str(i + 1),
            label_pos=pos,
        )

    edges = [
        edge(0, "n2", "n3", -0.8),
        edge(1, "n0", "n1", None),
        edge(2, "n0", "n1", None),
        edge(3, "n0", "n1", None),
        edge(4, "n2", "n1", -0.8, [(410.0, 39.0), (410.0, 159.0)]),
    ]
    return geo.DiagramGeometry(nodes=nodes, edges=edges)


def test_one_pass_is_greedy_so_a_later_move_can_unblock_an_earlier_marker():
    # Pinned behaviour, not a defect claim: markers are processed in id order and
    # the first pass moves e1/e3/e4 (phase 1 and 2); that frees a slide for e0
    # (its anchor sits on n2's border and had no clear candidate before), which
    # only the second pass makes. The pass converges on the third call.
    g = _falsifying_geometry()
    first = geo.resolve_marker_collisions(g)
    assert set(first) == {"e1", "e3", "e4"}
    second_in = _apply(g, first)
    assert not geo.check_marker_collision(second_in)  # marker-marker is clean...
    second = geo.resolve_marker_collisions(second_in)
    assert set(second) == {"e0"}  # ...yet the pass is not a fixed point yet
    assert geo.resolve_marker_collisions(_apply(second_in, second)) == {}


@given(g=marker_geometries())
def test_repeated_passes_converge_within_five_calls(g):
    for _ in range(5):
        moves = geo.resolve_marker_collisions(g)
        if not moves:
            return
        g = _apply(g, moves)
    pytest.fail("resolve_marker_collisions still moving after 5 passes")
