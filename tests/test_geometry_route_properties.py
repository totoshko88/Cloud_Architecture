"""Property tests for the route-rewriting kernel in ``rule_engine.geometry``.

1.15.0 part B. Targets: ``snap``, ``leg_axis``, ``contact_faces``,
``required_leg_axis``, ``grid_resolve_contact``, ``collapse_collinear``,
``insert_orthogonal_corners``, ``orthogonalise_route``, ``pin_is_legal`` and
``collinear_edge_pairs``.

Integer coordinates keep float rounding out of the verdicts. The Hypothesis
profile is the shared ``honest-gates`` one; no seed is fixed here.
"""

from __future__ import annotations

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from rule_engine import geometry as geo
from rule_engine.geometry import Box, DiagramGeometry, EdgeGeom
from tests.strategies import (
    band_fracs,
    boxes,
    face_fracs,
    orthogonal_polylines,
    points,
    polylines,
)

_GRIDS = st.sampled_from([5, 10, 20])

#: A contact on exactly one face (corners excluded): the documented contract is
#: stated per face, and a corner lies on two (the left/right rule wins there).
single_face_fracs = face_fracs.filter(lambda f: len(geo.contact_faces(*f)) == 1)


def _on_grid(v: float, grid: int) -> bool:
    return abs(v / grid - round(v / grid)) < 1e-9


# --------------------------------------------------------------------------- #
# snap / leg_axis / contact_faces / required_leg_axis
# --------------------------------------------------------------------------- #


@given(v=st.floats(-1e4, 1e4, allow_nan=False), grid=_GRIDS)
def test_snap_lands_on_the_grid_within_half_a_step(v, grid):
    s = geo.snap(v, grid)
    assert s % grid == 0
    assert abs(s - v) <= grid / 2 + 1e-9


@given(v=st.floats(-1e4, 1e4, allow_nan=False), grid=_GRIDS)
def test_snap_is_idempotent(v, grid):
    s = geo.snap(v, grid)
    assert geo.snap(s, grid) == s


@given(a=st.floats(-1e4, 1e4, allow_nan=False), b=st.floats(-1e4, 1e4, allow_nan=False))
def test_snap_is_monotone(a, b):
    lo, hi = sorted((a, b))
    assert geo.snap(lo) <= geo.snap(hi)


@given(p=points, q=points)
def test_leg_axis_is_symmetric(p, q):
    assert geo.leg_axis(p, q) == geo.leg_axis(q, p)


@given(p=points, q=points, dx=st.integers(-300, 300), dy=st.integers(-300, 300))
def test_leg_axis_ignores_translation(p, q, dx, dy):
    moved = ((p[0] + dx, p[1] + dy), (q[0] + dx, q[1] + dy))
    assert geo.leg_axis(p, q) == geo.leg_axis(*moved)


@given(p=points, q=points)
def test_leg_axis_names_the_geometry_of_the_leg(p, q):
    ax = geo.leg_axis(p, q)
    assert ax in {"H", "V", "0", "D"}
    if p == q:
        assert ax == "0"
    elif p[1] == q[1]:
        assert ax == "H"
    elif p[0] == q[0]:
        assert ax == "V"
    else:
        assert ax == "D"


@given(x=st.one_of(st.none(), st.floats(0, 1)), y=st.one_of(st.none(), st.floats(0, 1)))
def test_contact_faces_never_names_opposite_faces(x, y):
    faces = geo.contact_faces(x, y)
    assert not ({"left", "right"} <= faces)
    assert not ({"top", "bottom"} <= faces)
    assert len(faces) <= 2


@given(x=st.floats(0.01, 0.99), y=st.floats(0.01, 0.99))
def test_a_band_pin_names_no_face(x, y):
    assert geo.contact_faces(x, y) == frozenset()
    assert geo.contact_faces(None, None) == frozenset()


@given(frac=face_fracs)
def test_face_contact_is_on_a_face_and_axis_matches(frac):
    faces = geo.contact_faces(*frac)
    assert faces
    want = geo.required_leg_axis(faces)
    on_h = bool(faces & {"left", "right"})
    on_v = bool(faces & {"top", "bottom"})
    if on_h and on_v:
        assert want is None  # a corner accepts either axis
    else:
        assert want == ("H" if on_h else "V")


# --------------------------------------------------------------------------- #
# grid_resolve_contact
# --------------------------------------------------------------------------- #


@given(box=boxes(), frac=single_face_fracs, grid=_GRIDS)
def test_resolved_contact_lands_on_the_grid_along_its_face(box, frac, grid):
    (ax, ay), _ = geo.grid_resolve_contact(box, frac, grid)
    faces = geo.contact_faces(*frac)
    if faces & {"left", "right"}:
        assert _on_grid(ay, grid)
    else:
        assert _on_grid(ax, grid)


@given(box=boxes(), frac=single_face_fracs)
def test_resolved_contact_never_moves_the_face_coordinate(box, frac):
    (ax, ay), _ = geo.grid_resolve_contact(box, frac)
    faces = geo.contact_faces(*frac)
    if "left" in faces:
        assert ax == box.x
    if "right" in faces:
        assert ax == box.right
    if "top" in faces:
        assert ay == box.y
    if "bottom" in faces:
        assert ay == box.bottom


@given(box=boxes(), frac=single_face_fracs)
def test_resolved_contact_keeps_its_face(box, frac):
    _, new = geo.grid_resolve_contact(box, frac)
    # Snapping the along-face coordinate may land on a box corner (an extra
    # face), but the original face is never lost.
    assert geo.contact_faces(*frac) <= geo.contact_faces(*new)


@given(box=boxes(), frac=single_face_fracs, grid=_GRIDS)
def test_resolved_contact_moves_at_most_half_a_grid_step(box, frac, grid):
    (ax, ay), _ = geo.grid_resolve_contact(box, frac, grid)
    assert abs(ax - (box.x + frac[0] * box.w)) <= grid / 2 + 1e-9
    assert abs(ay - (box.y + frac[1] * box.h)) <= grid / 2 + 1e-9


@given(box=boxes(), frac=face_fracs | band_fracs)
def test_adjusted_fraction_reproduces_the_absolute_point(box, frac):
    (ax, ay), (nfx, nfy) = geo.grid_resolve_contact(box, frac)
    assert box.x + nfx * box.w == pytest.approx(ax, abs=1e-6)
    assert box.y + nfy * box.h == pytest.approx(ay, abs=1e-6)


@given(box=boxes(), frac=face_fracs | band_fracs, grid=_GRIDS)
def test_resolving_a_contact_twice_changes_nothing(box, frac, grid):
    (p1, f1) = geo.grid_resolve_contact(box, frac, grid)
    # Snapping can land a face contact on a box corner, where the left/right
    # rule then wins on the second pass (see the 07 deliverable, observations).
    assume(geo.contact_faces(*f1) == geo.contact_faces(*frac))
    (p2, _f2) = geo.grid_resolve_contact(box, f1, grid)
    assert p2 == pytest.approx(p1, abs=1e-6)


@given(box=boxes(), frac=band_fracs, grid=_GRIDS)
def test_band_pin_is_snapped_on_both_axes(box, frac, grid):
    (ax, ay), _ = geo.grid_resolve_contact(box, frac, grid)
    assert _on_grid(ax, grid) and _on_grid(ay, grid)


@given(x=st.integers(-100, 100), y=st.integers(-100, 100), frac=face_fracs)
def test_zero_size_box_keeps_its_fraction(x, y, frac):
    _, new = geo.grid_resolve_contact(Box("z", float(x), float(y), 0.0, 0.0), frac)
    assert new == frac


# --------------------------------------------------------------------------- #
# collapse_collinear / insert_orthogonal_corners
# --------------------------------------------------------------------------- #


@given(poly=orthogonal_polylines())
def test_collapse_is_idempotent(poly):
    once = geo.collapse_collinear(poly)
    assert geo.collapse_collinear(once) == once


@given(poly=orthogonal_polylines())
def test_collapse_keeps_the_endpoints_and_drops_only_points(poly):
    out = geo.collapse_collinear(poly)
    assert out[0] == poly[0]
    assert out[-1] == poly[-1] or geo.leg_axis(out[-1], poly[-1]) == "0"
    assert len(out) <= len(poly)
    assert set(out) <= set(poly)


@given(poly=orthogonal_polylines())
def test_collapsed_route_has_no_three_points_on_one_line(poly):
    out = geo.collapse_collinear(poly)
    for a, b, c in zip(out, out[1:], out[2:]):
        assert not (a[0] == b[0] == c[0]) and not (a[1] == b[1] == c[1])


@given(poly=polylines, first=st.sampled_from([None, "H", "V"]))
def test_corner_insertion_leaves_only_axis_aligned_legs(poly, first):
    out = geo.insert_orthogonal_corners(poly, first)
    assert all(geo.leg_axis(a, b) in {"H", "V"} for a, b in zip(out, out[1:]))


@given(poly=polylines, first=st.sampled_from([None, "H", "V"]))
def test_corner_insertion_keeps_every_original_point_in_order(poly, first):
    out = geo.insert_orthogonal_corners(poly, first)
    # Only a repeat of the previous point may be dropped; the rest survive in order.
    kept = [p for i, p in enumerate(poly) if i == 0 or p != poly[i - 1]]
    assert out[0] == poly[0]
    assert out[-1] == poly[-1]
    pos = -1
    for p in kept:
        pos = out.index(p, pos + 1)


@given(poly=orthogonal_polylines(), first=st.sampled_from([None, "H", "V"]))
def test_corner_insertion_does_not_touch_an_orthogonal_route(poly, first):
    dedup = [p for i, p in enumerate(poly) if i == 0 or p != poly[i - 1]]
    assert geo.insert_orthogonal_corners(poly, first) == dedup


# --------------------------------------------------------------------------- #
# orthogonalise_route and pin_is_legal
# --------------------------------------------------------------------------- #


@st.composite
def _routed_pair(draw):
    """A source left of its target, a legal exit/entry pair and loose waypoints.

    The target is well to the right of the source and the contacts are
    resolved onto the grid exactly as ``orthogonalise_text`` does, so the pair
    is legal by construction: exit right, entry left.
    """
    src = Box(
        "s", float(draw(st.integers(0, 20)) * 10), float(draw(st.integers(0, 20)) * 10), 78.0, 78.0
    )
    tgt = Box(
        "t",
        src.right + float(draw(st.integers(8, 40)) * 10),
        float(draw(st.integers(0, 30)) * 10),
        78.0,
        78.0,
    )
    exit_frac = draw(st.sampled_from([(1.0, 0.5), (1.0, 0.25), (1.0, 0.75)]))
    entry_frac = draw(st.sampled_from([(0.0, 0.5), (0.0, 0.25), (0.0, 0.75)]))
    exit_abs, exit_frac = geo.grid_resolve_contact(src, exit_frac)
    entry_abs, entry_frac = geo.grid_resolve_contact(tgt, entry_frac)
    # Waypoints stay in the channel between the two boxes: the rewrite fixes
    # axis alignment, it does not route around a box the input already crosses.
    lo_x, hi_x = int(src.right // 10) + 1, int(tgt.x // 10) - 1
    wps = draw(
        st.lists(
            st.tuples(st.integers(lo_x, hi_x), st.integers(-10, 50)).map(
                lambda t: (float(t[0] * 10), float(t[1] * 10))
            ),
            min_size=0,
            max_size=4,
        )
    )
    # A route that heads forward: x never decreases. A route that doubles back
    # is not idempotent under the rewrite (see the 07 deliverable, observations).
    wps = sorted(wps, key=lambda p: p[0])
    return src, tgt, exit_abs, exit_frac, entry_abs, entry_frac, wps


def _no_redundant_points(exit_abs, out, entry_abs):
    """True when no waypoint is collinear with its neighbours (nothing to collapse)."""
    full = [exit_abs, *out, entry_abs]
    return geo.collapse_collinear(full)[1:-1] == out


def _again(pair, route, **kw):
    _s, _t, exit_abs, exit_frac, entry_abs, entry_frac, _w = pair
    return geo.orthogonalise_route(
        exit_abs,
        route,
        entry_abs,
        geo.contact_faces(*exit_frac),
        geo.contact_faces(*entry_frac),
        **kw,
    )


def _route(pair):
    _src, _tgt, exit_abs, exit_frac, entry_abs, entry_frac, wps = pair
    return geo.orthogonalise_route(
        exit_abs,
        wps,
        entry_abs,
        geo.contact_faces(*exit_frac),
        geo.contact_faces(*entry_frac),
    )


@given(pair=_routed_pair())
def test_rewritten_route_has_only_axis_aligned_legs(pair):
    _s, _t, exit_abs, _ef, entry_abs, _nf, _w = pair
    out = _route(pair)
    full = [exit_abs, *out, entry_abs]
    assert all(geo.leg_axis(a, b) in {"H", "V", "0"} for a, b in zip(full, full[1:]))


@given(pair=_routed_pair())
def test_rewritten_waypoints_lie_on_the_grid(pair):
    for x, y in _route(pair):
        assert x % 10 == 0 and y % 10 == 0


@given(pair=_routed_pair())
def test_rewrite_is_idempotent_once_no_redundant_point_is_left(pair):
    # One pass can leave a waypoint that snapping made collinear (see the strict
    # xfail in test_orthogonalise_text_properties); when it has not, a second
    # pass changes nothing.
    _s, _t, exit_abs, _ef, entry_abs, _nf, _w = pair
    once = _route(pair)
    assume(_no_redundant_points(exit_abs, once, entry_abs))
    assert _again(pair, once) == once


@given(pair=_routed_pair())
def test_rewrite_reaches_a_fixed_point_within_three_passes(pair):
    cur = _route(pair)
    for _ in range(3):
        nxt = _again(pair, cur)
        if nxt == cur:
            return
        cur = nxt
    pytest.fail("orthogonalise_route still rewriting after 3 passes")


@given(pair=_routed_pair())
def test_rewrite_leaves_both_contact_legs_head_on(pair):
    _s, _t, exit_abs, _ef, entry_abs, _nf, _w = pair
    out = _route(pair)
    assume(out)
    assert geo.leg_axis(exit_abs, out[0]) in {"H", "0"}
    assert geo.leg_axis(out[-1], entry_abs) in {"H", "0"}


@given(pair=_routed_pair())
def test_rewrite_is_pure(pair):
    assert _route(pair) == _route(pair)


@given(pair=_routed_pair())
def test_routes_from_a_legal_contact_pair_are_legal_pins(pair):
    src, tgt, exit_abs, exit_frac, entry_abs, entry_frac, _w = pair
    out = _route(pair)
    assume(out)  # pin_is_legal rejects an empty waypoint list by definition
    assert geo.pin_is_legal(exit_abs, out, entry_abs, exit_frac, entry_frac, src, tgt)


@given(pair=_routed_pair())
def test_a_legal_pin_survives_the_rewrite_without_stretching(pair):
    # A legal pin is "kept verbatim" by the builder: the unstretched rewrite of
    # an already-legal route with no redundant point is that same route.
    src, tgt, exit_abs, exit_frac, entry_abs, entry_frac, _w = pair
    out = _route(pair)
    assume(out)
    assume(_no_redundant_points(exit_abs, out, entry_abs))
    assert _again(pair, out, stretch=False) == out


@given(pair=_routed_pair())
def test_pin_with_no_waypoints_is_never_legal(pair):
    src, tgt, exit_abs, exit_frac, entry_abs, entry_frac, _w = pair
    assert not geo.pin_is_legal(exit_abs, [], entry_abs, exit_frac, entry_frac, src, tgt)


@given(pair=_routed_pair(), wrong=st.sampled_from([(0.0, 0.5), (0.5, 0.0)]))
def test_pin_leaving_a_left_or_top_face_is_never_legal(pair, wrong):
    # Directional contract: exit right/bottom only.
    src, tgt, exit_abs, _ef, entry_abs, entry_frac, _w = pair
    out = _route(pair)
    assume(out)
    assert not geo.pin_is_legal(exit_abs, out, entry_abs, wrong, entry_frac, src, tgt)


@given(pair=_routed_pair(), wrong=st.sampled_from([(1.0, 0.5), (0.5, 1.0)]))
def test_pin_entering_a_right_or_bottom_face_is_never_legal(pair, wrong):
    src, tgt, exit_abs, exit_frac, entry_abs, _nf, _w = pair
    out = _route(pair)
    assume(out)
    assert not geo.pin_is_legal(exit_abs, out, entry_abs, exit_frac, wrong, src, tgt)


@given(pair=_routed_pair(), shift=st.integers(10, 90))
def test_a_diagonal_leg_makes_a_pin_illegal(pair, shift):
    src, tgt, exit_abs, exit_frac, entry_abs, entry_frac, _w = pair
    out = _route(pair)
    assume(out)
    bent = [(out[0][0] + shift + 3.0, out[0][1] + shift + 7.0), *out[1:]]
    assert not geo.pin_is_legal(exit_abs, bent, entry_abs, exit_frac, entry_frac, src, tgt)


# --------------------------------------------------------------------------- #
# collinear_edge_pairs
# --------------------------------------------------------------------------- #


def _two_edge_geo(polys):
    """A geometry whose edges share no endpoint, so only the legs decide."""
    edges = [
        EdgeGeom(
            id=eid,
            source=f"{eid}-s",
            target=f"{eid}-t",
            orthogonal=True,
            exit=(None, None),
            entry=(None, None),
        )
        for eid in polys
    ]
    return DiagramGeometry(edges=edges)


@st.composite
def _leg_pair(draw):
    """Two long horizontal legs on separate edges with a chosen offset and gap."""
    length = draw(st.integers(30, 200))
    offset = draw(st.integers(0, 60))
    shift = draw(st.integers(-250, 250))
    y = draw(st.integers(-100, 100))
    x = draw(st.integers(-100, 100))
    a = [(float(x), float(y)), (float(x + length), float(y))]
    b = [(float(x + shift), float(y + offset)), (float(x + shift + length), float(y + offset))]
    return a, b, offset, shift, length


@given(case=_leg_pair())
def test_collinear_pairs_are_symmetric_in_edge_order(case):
    a, b, *_ = case
    ab = _two_edge_geo({"a": a, "b": b})
    ba = _two_edge_geo({"b": b, "a": a})
    assert geo.collinear_edge_pairs(ab, {"a": a, "b": b}) == geo.collinear_edge_pairs(
        ba, {"b": b, "a": a}
    )


@given(case=_leg_pair(), dx=st.integers(-400, 400), dy=st.integers(-400, 400))
def test_collinear_pairs_are_translation_invariant(case, dx, dy):
    a, b, *_ = case
    mv = lambda poly: [(x + dx, y + dy) for x, y in poly]  # noqa: E731
    g = _two_edge_geo({"a": a, "b": b})
    assert geo.collinear_edge_pairs(g, {"a": a, "b": b}) == geo.collinear_edge_pairs(
        g, {"a": mv(a), "b": mv(b)}
    )


@given(case=_leg_pair())
def test_legs_farther_apart_than_the_offset_are_never_collinear(case):
    a, b, offset, *_ = case
    assume(offset >= geo.COLLINEAR_OFFSET)
    g = _two_edge_geo({"a": a, "b": b})
    assert geo.collinear_edge_pairs(g, {"a": a, "b": b}) == set()


@given(case=_leg_pair())
def test_legs_separated_by_more_than_the_gap_are_never_collinear(case):
    a, b, _offset, shift, length = case
    # Push b's extent clear of a's by more than COLLINEAR_GAP along the line.
    far = [
        (a[1][0] + geo.COLLINEAR_GAP + 1 + 5, b[0][1]),
        (a[1][0] + geo.COLLINEAR_GAP + 1 + 5 + length, b[1][1]),
    ]
    g = _two_edge_geo({"a": a, "b": far})
    assert geo.collinear_edge_pairs(g, {"a": a, "b": far}) == set()


@given(case=_leg_pair())
def test_overlapping_parallel_legs_of_unrelated_edges_are_reported(case):
    a, b, offset, shift, length = case
    assume(offset < geo.COLLINEAR_OFFSET and abs(shift) < length)
    g = _two_edge_geo({"a": a, "b": b})
    assert geo.collinear_edge_pairs(g, {"a": a, "b": b}) == {("a", "b")}


@given(case=_leg_pair())
def test_pairs_are_sorted_and_never_pair_an_edge_with_itself(case):
    a, b, *_ = case
    g = _two_edge_geo({"b": b, "a": a})
    for x, y in geo.collinear_edge_pairs(g, {"b": b, "a": a}):
        assert x < y


@given(poly=orthogonal_polylines())
def test_a_single_edge_has_no_collinear_partner(poly):
    g = _two_edge_geo({"a": poly})
    assert geo.collinear_edge_pairs(g, {"a": poly}) == set()


@given(case=_leg_pair())
def test_perpendicular_legs_are_never_collinear(case):
    a, b, *_ = case
    rot = [(y, x) for x, y in b]  # b becomes vertical, a stays horizontal
    g = _two_edge_geo({"a": a, "b": rot})
    assert geo.collinear_edge_pairs(g, {"a": a, "b": rot}) == set()
