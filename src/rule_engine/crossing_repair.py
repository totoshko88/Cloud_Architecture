"""Crossing-aware contact selection: the final crossing-repair pass (1.10.12 WS3, C7).

Why this exists
---------------
The directional contract (exit right/bottom, enter left/top) leaves an edge up
to four legal face pairs, and the layout engine used to pick the face from a
geometric precondition, not from crossings. SEP 09 ``e3`` (Route 53 →
CloudFront) is the canonical case: a back-edge whose target had a left gap was
always entered on the LEFT face, where ``e1`` already arrived, so its drop cut
``e1``; the TOP entry was legal, shorter and crossing-free. The scored search
now offers face variants (:mod:`rule_engine.layout.variants`), but routing is
greedy per edge and the caption planner (WS2) re-routes afterwards, so a
crossing a single legal face swap could remove can still survive. This pass
removes it on the finished document.

What it does
------------
:func:`plan_crossing_repair` takes the parsed geometry of a finished diagram
(the linter's view: real caption widths, wrapped captions, every obstacle) and,
for every crossing pair, tries contract-legal alternatives:

* **single re-route** of either edge: every legal exit/entry face pair (right
  exit; a bottom exit only from a source with no caption, Variant A), entry
  slots kept distinct from the face's other contacts, with stub + one lane
  shapes and the WS2 side-corridor shapes;
* **corridor swap** of two edges converging on one target face (or diverging
  from one source face): their approach (or departure) corridors trade places,
  so the nesting follows the source order (SEP 01 ``e4``/``e5``);
* **joint re-route** of the two edges together.

Candidates are pre-filtered with the WS2 cheap geometry
(:func:`rule_engine.caption_routing._admissible`: head-on axis-aligned legs, no
icon / caption / text box / foreign container / container caption crossed, no
detour hook, no shared corridor, no border ride) and scored on the full
routing oracle. A move is kept **only** when the crossing count drops and no
new finding appears: no routing error, warning, collinear pair, own-caption
cut or caption strike is added, and no finding absent before shows up.

**Double-cross phase (1.26.0).** After that loop, a pair that still crosses
twice or more (``edge-pair-double-cross``) is offered one more move family:
one interior leg of either edge, or one of each jointly, shifted across its
axis to a grid line past the partner's vertices (:func:`_shift_moves`). Such a
move may keep the total crossing count equal, but it must lower the number of
double-crossing pairs, and every other acceptance test above still applies. A
diagram with no such pair never enters the phase, so its output is unchanged.

:func:`avoidable_crossings` is the measuring side (``scripts/canvas_metrics.py``
``Xav`` and the ``edge-crossing-avoidable`` lint rule): how many crossings a
greedy sequence of single-edge legal face swaps removes. Both sides share the
candidate generator, so what the lint calls avoidable is what the repair tries.

Pure and deterministic: candidates are enumerated in a fixed order, ties break
on that order, and nothing depends on unordered iteration.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from dataclasses import replace
from typing import cast

from rule_engine import caption_routing as _cr
from rule_engine.caption_routing import CaptionPlan, Route
from rule_engine.geometry import (
    _FACE_NORMAL,
    AXIS_EPS,
    GRID,
    Box,
    DiagramGeometry,
    EdgeGeom,
    caption_lines,
    collapse_collinear,
    collinear_edge_findings,
    collinear_edge_pairs,
    contact_faces,
    edge_pair_double_crossings,
    edge_polyline,
    grid_resolve_contact,
    is_node_edge,
    leg_axis,
    segment_crosses_box,
    segments_cross,
)
from rule_engine.plan_context import current, ensure_scope, joined_scoped

Point = tuple[float, float]

#: Stub length out of / into a face before the first / after the last turn.
STUB = 2 * GRID
#: Lane offsets (in stubs) tried outside the two end boxes.
_LANE_K = (1, 2, 3)
#: Candidates per edge (or pair) that reach the full oracle.
_ORACLE_BUDGET = 16
#: Joint search: candidates kept per member.
_JOINT_POOL = 80
#: Passes over the crossing pairs (a later move can free a face for an earlier one).
_MAX_PASSES = 4
#: Extra crossings a move may add elsewhere when it removes a double cross.
_DOUBLE_SLACK = 0

# --------------------------------------------------------------------------- #
# Crossings
# --------------------------------------------------------------------------- #


def _pair_x(a: Sequence[Point], b: Sequence[Point]) -> int:
    return sum(
        1
        for s1 in zip(a, a[1:], strict=False)
        for s2 in zip(b, b[1:], strict=False)
        if segments_cross(s1, s2)
    )


def crossing_pairs(geo: DiagramGeometry) -> list[tuple[str, str, int]]:
    """``(a, b, n)`` for every crossing edge pair (ids sorted), route_cost's count."""
    polys = _cr._polylines(geo)
    ids = sorted(polys)
    out = []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            n = _pair_x(polys[a], polys[b])
            if n:
                out.append((a, b, n))
    return out


# --------------------------------------------------------------------------- #
# Candidate shapes
# --------------------------------------------------------------------------- #


def _has_caption(geo: DiagramGeometry, nid: str) -> bool:
    return bool(caption_lines(geo.node_labels.get(nid, "")))


def _exits(geo: DiagramGeometry, e: EdgeGeom) -> list[tuple[Point, tuple[float, float], str]]:
    """Free legal exits: the right face (centre and thirds), and the bottom face
    only when the source has no caption below its icon (Variant A, WS2)."""
    out = [(pt, frac, "right") for pt, frac in _cr._exit_options(geo, e)]
    if not _has_caption(geo, e.source):
        s = geo.nodes[e.source]
        used = _cr._face_fractions(geo, e, e.source, "bottom", exit=True)
        for fx in (0.5, 0.25, 0.75):
            pt, frac = grid_resolve_contact(s, (fx, 1.0 + 2.0 / s.h))
            if _cr._free(frac[0], used):
                out.append((pt, frac, "bottom"))
    return out


def face_shapes(geo: DiagramGeometry, e: EdgeGeom) -> list[_cr.Shape]:
    """Every stub + one-lane shape between the free legal faces of ``e``.

    For each exit / entry pair the route leaves the exit face head-on by one
    stub, runs one lane (a horizontal or vertical line: the two stubs' own
    lines, the midline, or one to three stubs outside both end boxes), and
    enters the entry face head-on by one stub. This is the face-swap shape
    family ``Xav`` measures; the caller filters it for admissibility."""
    s, t = geo.nodes[e.source], geo.nodes[e.target]
    cap_s, cap_t = _cr._caption(geo, e.source), _cr._caption(geo, e.target)
    low = max(s.bottom, t.bottom, cap_s.bottom if cap_s else 0.0, cap_t.bottom if cap_t else 0.0)
    out: list[_cr.Shape] = []
    for P, pf, fx in _exits(geo, e):
        for Q, qf in _cr._entry_options(geo, e):
            fn = "top" if "top" in contact_faces(*qf) else "left"
            A = (P[0] + STUB * _FACE_NORMAL[fx][0], P[1] + STUB * _FACE_NORMAL[fx][1])
            B = (Q[0] + STUB * _FACE_NORMAL[fn][0], Q[1] + STUB * _FACE_NORMAL[fn][1])
            ys = {A[1], B[1], round((A[1] + B[1]) / 2 / GRID) * GRID}
            xs = {A[0], B[0], round((A[0] + B[0]) / 2 / GRID) * GRID}
            for k in _LANE_K:
                ys.add(_cr._floor_grid(min(s.y, t.y) - k * STUB))
                ys.add(_cr._ceil_grid(low + k * STUB))
                xs.add(_cr._floor_grid(min(s.x, t.x) - k * STUB))
                xs.add(_cr._ceil_grid(max(s.right, t.right) + k * STUB))
            for y in sorted(ys):
                out.append((P, pf, Q, qf, [A, (A[0], y), (B[0], y), B]))
            for x in sorted(xs):
                out.append((P, pf, Q, qf, [A, (x, A[1]), (x, B[1]), B]))
    return out


#: Return-bus lanes tried outside the content rows (grid steps out).
_BUS_K = (1, 2, 3, 4, 5, 6)
#: Rise / drop columns tried beyond the exit stub (grid steps out).
_BUS_COL_K = (0, 1, 2, 3, 4)


def is_return_edge(geo: DiagramGeometry, e: EdgeGeom) -> bool:
    """A leftward / response edge: the target centre sits left of the source."""
    s, t = geo.nodes.get(e.source), geo.nodes.get(e.target)
    return s is not None and t is not None and t.x + t.w / 2.0 < s.x


def bus_shapes(geo: DiagramGeometry, e: EdgeGeom) -> list[_cr.Shape]:
    """Return-bus shapes for a leftward / response edge (1.10.12 WS5, C2).

    The finishing-pass mirror of the layout router's return bus
    (:func:`rule_engine.layout.routers._route_return_bus`): exit right, step
    out to a rise column (the stub's own line or a few grid steps further out),
    run on a lane OUTSIDE every content row the edge spans (above the topmost
    icon or below the lowest caption in its x-span), and arrive on the
    target's top (from the upper bus) or its left face via a lane in the gap
    left of it. Two replies leaving one node can then nest (the wider span
    outermost) instead of crossing (SEP 05 ``e3`` / ``e7``), which the
    stub + one-lane family cannot express. Admissibility (no icon, caption,
    container caption, shared corridor or border ride) is the caller's."""
    if not is_return_edge(geo, e):
        return []
    s, t = geo.nodes[e.source], geo.nodes[e.target]
    x_lo, x_hi = min(s.x, t.x), max(s.right, t.right)
    top, bottom = min(s.y, t.y), max(s.bottom, t.bottom)
    for nid, b in geo.nodes.items():
        if b.right < x_lo or b.x > x_hi:
            continue
        top = min(top, b.y)
        cap = _cr._caption(geo, nid)
        bottom = max(bottom, b.bottom, cap.bottom if cap else 0.0)
    above = [_cr._floor_grid(top) - k * GRID for k in _BUS_K]
    below = [_cr._ceil_grid(bottom) + k * GRID for k in _BUS_K]
    out: list[_cr.Shape] = []
    exits = [x for x in _exits(geo, e) if x[2] == "right"][:2]
    entries = _cr._entry_options(geo, e)
    for P, pf, _fx in exits:
        A = (P[0] + STUB, P[1])
        cols = [_cr._ceil_grid(A[0]) + k * GRID for k in _BUS_COL_K]
        for Q, qf in entries:
            top_entry = "top" in contact_faces(*qf)
            if top_entry:
                # One grid step of head-on approach (the edge-approach floor):
                # the bus lane closest to the row can then still drop in.
                B = (Q[0], Q[1] - GRID)
                for x in cols:
                    for y in above:
                        if y <= B[1]:
                            out.append((P, pf, Q, qf, [A, (x, A[1]), (x, y), (B[0], y), B]))
            else:
                lxs = [_cr._floor_grid(Q[0] - GRID) - k * GRID for k in (0, 1, 2, 3)]
                for x in cols:
                    for y in above + below:
                        for lx in lxs:
                            out.append((P, pf, Q, qf, [A, (x, A[1]), (x, y), (lx, y), (lx, Q[1])]))
    return out


def replace_points(e: EdgeGeom, pts: Sequence[Point]) -> Route:
    """``e``'s route with its waypoints replaced by ``pts``."""
    # Callers only route edges whose contacts are pinned, so exit/entry are floats.
    return (
        cast("tuple[float, float]", tuple(e.exit)),
        cast("tuple[float, float]", tuple(e.entry)),
        tuple((p[0], p[1]) for p in pts),
    )


def _route_of(e: EdgeGeom) -> Route:
    return replace_points(e, e.points)


#: Rankings memoised for the duration of one planning run (FEAT-004): the
#: joint search ranks the same member against the same geometry several times
#: (SEP 02: 204 rankings, 137 distinct). The memo is ``PlanContext.rank_memo``:
#: None outside a run; a ranking cut short by a spent work budget is never stored.


def _ranked(
    geo: DiagramGeometry,
    e: EdgeGeom,
    free: Sequence[str] = (),
    side: bool = True,
) -> list[_cr.Cand]:
    """Admissible candidate routes for ``e``, fewest crossings first.
    ``free`` edges are re-routed together with ``e``: they reserve no face slot
    and are not obstacles (the joint search counts them itself). ``side`` adds
    the WS2 side-corridor shapes to the face-swap family."""
    ctx = current()
    memo = ctx.rank_memo
    if memo is None:
        return _ranked_uncached(geo, e, free, side)
    key = (id(geo), e.id, tuple(sorted(free)), side, ctx.corridor_start)
    hit = memo.get(key)
    if hit is None or hit[0] is not geo:
        hit = (geo, _ranked_uncached(geo, e, free, side))
        if not _cr.admissible_budget_spent():
            memo[key] = hit
    return list(hit[1])


@contextmanager
def ranking_memo():
    """Memoise :func:`_ranked` for one planning run (the previous memo, if
    any, is restored after)."""
    with ensure_scope() as ctx:
        prev = ctx.rank_memo
        ctx.rank_memo = {}
        try:
            yield
        finally:
            ctx.rank_memo = prev


def _ranked_uncached(
    geo: DiagramGeometry,
    e: EdgeGeom,
    free: Sequence[str],
    side: bool,
) -> list[_cr.Cand]:
    if _cr.admissible_budget_spent():
        return []  # FEAT-004: no candidate could be admitted; skip the shapes
    view = _cr._without(geo, free) if free else geo
    polys = _cr._polylines(geo)
    skip = {e.id, *free}
    ctx = _cr._ctx(geo, e, skip, False)
    others = [_cr._segs(polys[o]) for o in sorted(polys) if o not in skip]
    e_view = next((o for o in view.edges if o.id == e.id), e)
    shapes = face_shapes(view, e_view)
    if side:
        shapes += _cr._side_shapes(view, e_view)
        # 1.10.12 WS5: the return bus (a repair move only; ``Xav`` measures
        # single face swaps and stays on the face family).
        shapes += bus_shapes(view, e_view)
    out: list[_cr.Cand] = []
    seen: set[tuple] = set()
    for order, (P, pf, Q, qf, pts) in enumerate(shapes):
        if _cr.admissible_budget_spent():
            break  # FEAT-004: the run's work budget is spent
        interior = _cr._normalised(P, pf, Q, qf, pts)
        poly: list[Point] = [(P[0], P[1]), *interior, (Q[0], Q[1])]
        key = (
            round(pf[0], 4),
            round(pf[1], 4),
            round(qf[0], 4),
            round(qf[1], 4),
            tuple((round(x), round(y)) for x, y in interior),
        )
        if key in seen:
            continue
        seen.add(key)
        adm = _cr._admissible(geo, e, poly, pf, qf, ctx)
        if adm is None:
            continue
        _hits, grown = adm
        sp = _cr._segs(poly)
        x = sum(_cr._cross_segs(sp, o) for o in others)
        ink = sum(abs(q[0] - p[0]) + abs(q[1] - p[1]) for p, q in zip(poly, poly[1:], strict=False))
        grow = sum(b.w * b.h for b in grown.values())
        out.append(
            (
                (x, grow, len(interior), round(ink), order),
                ((pf[0], pf[1]), (qf[0], qf[1]), tuple(interior)),
                poly,
                grown,
            )
        )
    out.sort(key=lambda r: r[0])
    return out


# --------------------------------------------------------------------------- #
# Acceptance: crossings drop, no new finding
# --------------------------------------------------------------------------- #


def _end_to_end_merges(geo: DiagramGeometry) -> frozenset[tuple[str, str]]:
    """The ``end-to-end-merge`` collinear pairs (two edges sharing NO endpoint
    whose facing ends read as one continuous line). Measured on the lint
    (widened) basis, so it is independent of the trunk-exemption flag — a
    genuine end-to-end merge is never a fan-out/fan-in trunk."""
    return frozenset(
        (a, b) for a, b, kind in collinear_edge_findings(geo) if kind == "end-to-end-merge"
    )


class _Base:
    """The diagram before a move: its score and its finding set.

    ``merges`` is the set of ``end-to-end-merge`` collinear pairs at this move's
    start — crossing repair may re-use one but must never INTRODUCE a new one
    (see :func:`_accept`)."""

    def __init__(self, geo: DiagramGeometry, collinear_cap: int):
        self.score = _cr._score(geo)
        errors, warnings = _cr._violations(geo)
        self.findings: frozenset = frozenset(errors) | frozenset(warnings)
        self.collinear_cap = collinear_cap
        self.merges = _end_to_end_merges(geo)
        #: Double-cross phase: accept an equal crossing count when it removes a
        #: pair that crosses 2+ times. ``dbl`` is that pair count at the start.
        self.tie = False
        self.slack = 0
        self.dbl = 0
        self.pair: tuple[str, ...] = ()


def _accept(trial: DiagramGeometry, base: _Base) -> _cr._Score | None:
    """The trial's score when it has fewer crossings than ``base`` and adds
    nothing the oracle or the route-quality ratchet reports, else None."""
    sc = _cr._score(trial)
    b = base.score
    if sc.crossings > b.crossings + base.slack or (sc.crossings == b.crossings and not base.tie):
        return None
    if base.tie and len(edge_pair_double_crossings(trial)) >= base.dbl:
        return None
    if (
        sc.errors > b.errors
        or sc.warnings > b.warnings
        or sc.rails > b.rails
        or sc.collinear > base.collinear_cap
        or sc.own > b.own
        or sc.vis > b.vis
    ):
        return None
    # 1.13.0 phase 3 (verify, SEP 03 e13/e4): the ``collinear`` COUNT cap let a
    # move trade one plan pair for a DIFFERENT one while the total stayed flat.
    # When the new pair is an ``end-to-end-merge`` — two unrelated edges reading
    # as one continuous line, an ERROR on a landscape — the later collinear-shift
    # pass cannot undo it from the boxed-in geometry. So crossing repair must
    # never INTRODUCE an end-to-end merge absent from this move's start (it may
    # still re-use one already there). Trunk / pass-through pairs, which the
    # collinear-shift pass does clear, are unaffected, so SEP 08's trunk-related
    # moves still apply.
    if _end_to_end_merges(trial) - base.merges:
        return None
    errors, warnings = _cr._violations(trial)
    if (frozenset(errors) | frozenset(warnings)) - base.findings:
        return None
    return sc


def _apply(
    geo: DiagramGeometry,
    combo: Sequence[tuple[str, Route]],
    grown: dict[str, Box],
) -> tuple[DiagramGeometry, float] | None:
    trial = geo
    for rid, route in combo:
        trial = _cr._with_route(trial, rid, route)
    return _cr._with_growth(trial, grown)


Move = tuple[dict[str, Route], dict[str, Box], float, _cr._Score]


def _try(
    geo: DiagramGeometry, combo: Sequence[tuple[str, Route]], grown: dict[str, Box], base: _Base
) -> Move | None:
    applied = _apply(geo, combo, grown)
    if applied is None:
        return None
    trial, dx = applied
    sc = _accept(trial, base)
    if sc is None:
        return None
    return dict(combo), grown, dx, sc


def _better(a: Move | None, b: Move | None) -> Move | None:
    if b is None:
        return a
    if a is None:
        return b
    ka = a[3].key() + (sum(x.w * x.h for x in a[1].values()), len(a[0]))
    kb = b[3].key() + (sum(x.w * x.h for x in b[1].values()), len(b[0]))
    return b if kb < ka else a


# --------------------------------------------------------------------------- #
# Moves
# --------------------------------------------------------------------------- #


def _edge(geo: DiagramGeometry, eid: str) -> EdgeGeom:
    return next(o for o in geo.edges if o.id == eid)


def _edge_x(
    polys: dict[str, list[Point]], eid: str, poly: Sequence[Point], skip: Sequence[str] = ()
) -> int:
    return sum(_pair_x(poly, polys[o]) for o in sorted(polys) if o != eid and o not in skip)


def _best_single(geo: DiagramGeometry, eid: str, base: _Base) -> Move | None:
    e = _edge(geo, eid)
    polys = _cr._polylines(geo)
    cur = _edge_x(polys, eid, polys.get(eid, []))
    best: Move | None = None
    cands = [c for c in _ranked(geo, e) if c[0][0] <= cur + base.slack - (not base.tie)]
    if base.tie:  # tie phase: drop candidates that still cross the partner twice
        mates = [polys[o] for o in base.pair if o != eid and o in polys]
        cands = [c for c in cands if all(_pair_x(c[2], m) < 2 for m in mates)]
    for cand in cands[:_ORACLE_BUDGET]:
        best = _better(best, _try(geo, [(eid, cand[1])], cand[3], base))
    return best


def _swapped_leg(poly: Sequence[Point], last: bool, axis: str, value: float) -> list[Point] | None:
    """``poly``'s interior points with its last (or first) INTERIOR leg along
    ``axis`` moved to ``value`` (a V leg's x, an H leg's y); None when there is
    no such leg. The two contact points never move."""
    n = len(poly)
    idx = range(n - 3, 0, -1) if last else range(1, n - 2)
    for i in idx:
        p, q = poly[i], poly[i + 1]
        if leg_axis(p, q) != axis:
            continue
        pts = [(x[0], x[1]) for x in poly[1:-1]]
        k = 0 if axis == "V" else 1
        for j in (i - 1, i):
            px, py = pts[j]
            pts[j] = (value, py) if k == 0 else (px, value)
        return pts
    return None


def _leg_coord(poly: Sequence[Point], last: bool, axis: str) -> float | None:
    n = len(poly)
    idx = range(n - 3, 0, -1) if last else range(1, n - 2)
    for i in idx:
        if leg_axis(poly[i], poly[i + 1]) == axis:
            return poly[i][0] if axis == "V" else poly[i][1]
    return None


def _swap_moves(geo: DiagramGeometry, a: str, b: str, base: _Base) -> Move | None:
    """Corridor swap: two edges converging on one target face (or diverging
    from one source face) trade their approach (departure) corridor, so the
    corridor nesting follows the source (target) order."""
    ea, eb = _edge(geo, a), _edge(geo, b)
    polys = _cr._polylines(geo)
    pa, pb = polys.get(a), polys.get(b)
    if not pa or not pb:
        return None
    best: Move | None = None
    pairs = []
    if ea.target == eb.target:
        fa, fb = contact_faces(*ea.entry), contact_faces(*eb.entry)
        for face, axis in (("left", "V"), ("top", "H")):
            if face in fa and face in fb:
                pairs.append((True, axis))
    if ea.source == eb.source:
        fa, fb = contact_faces(*ea.exit), contact_faces(*eb.exit)
        for face, axis in (("right", "V"), ("bottom", "H")):
            if face in fa and face in fb:
                pairs.append((False, axis))
    for last, axis in pairs:
        ca, cb = _leg_coord(pa, last, axis), _leg_coord(pb, last, axis)
        if ca is None or cb is None or abs(ca - cb) < AXIS_EPS:
            continue
        na, nb = _swapped_leg(pa, last, axis, cb), _swapped_leg(pb, last, axis, ca)
        if na is None or nb is None:
            continue
        combo = [
            (a, replace_points(ea, _clean(pa[0], na, pa[-1]))),
            (b, replace_points(eb, _clean(pb[0], nb, pb[-1]))),
        ]
        if not all(_admissible_route(geo, rid, r, [a, b]) for rid, r in combo):
            continue
        best = _better(best, _try(geo, combo, {}, base))
    return best


def _clean(P: Point, pts: Sequence[Point], Q: Point) -> list[Point]:
    return collapse_collinear([(P[0], P[1])] + [(p[0], p[1]) for p in pts] + [(Q[0], Q[1])])[1:-1]


def _admissible_route(geo: DiagramGeometry, eid: str, route: Route, free: Sequence[str]) -> bool:
    e = _edge(geo, eid)
    trial = _cr._with_route(geo, eid, route)
    te = _edge(trial, eid)
    poly = edge_polyline(trial, te)
    if len(poly) < 2:
        return False
    ctx = _cr._ctx(geo, e, set(free) | {eid}, False)
    adm = _cr._admissible(geo, e, poly, route[0], route[1], ctx)
    return adm is not None and not adm[1]


#: Joint search over three edges: candidates kept per member.
_TRIPLE_POOL = 24
#: Third members tried with a crossing pair (edges sharing an endpoint node).
_MAX_THIRDS = 4


def _best_group(geo: DiagramGeometry, eids: Sequence[str], base: _Base) -> Move | None:
    """Re-route ``eids`` (two or three edges) together: each takes a candidate
    (or keeps its route), face slots stay distinct, no two share a corridor,
    and the group crosses less than before. Three edges cover a face whose
    exit (or entry) order has to be permuted (SEP 02: Lambda's right face)."""
    polys = _cr._polylines(geo)
    members = [_edge(geo, x) for x in eids]
    ids = set(eids)
    rest = [_cr._segs(polys[x]) for x in sorted(polys) if x not in ids]
    cur = sum(_cr._cross_segs(_cr._segs(polys.get(m.id, [])), r) for m in members for r in rest)
    cur += sum(
        _pair_x(polys.get(x, []), polys.get(y, [])) for x, y in itertools.combinations(eids, 2)
    )
    cur += base.tie + base.slack  # tie phase: an equal total may still remove a double cross
    pool = _JOINT_POOL if len(eids) == 2 else _TRIPLE_POOL
    lists: list[list[_cr.Cand]] = []
    for m in members:
        cands = _ranked(geo, m, free=sorted(ids - {m.id}))
        keep = _cr._keep(geo, m, rest)
        lists.append(
            ([keep] if keep is not None else [])
            + cands[:pool]
            + _diverse(cands[pool:], cands[:pool])
        )
    if not all(lists):
        return None
    segs = [[_cr._segs(c[2]) for c in lst] for lst in lists]
    n = len(members)
    pairs = list(itertools.combinations(range(n), 2))
    # FEAT-004: the per-candidate terms the combination test reads (its own
    # crossings, whether it keeps the route, its exit / entry face slots) are
    # computed once per candidate, not once per combination. The test itself
    # is unchanged (``_cr._distinct`` on the same slots), so the result is too.
    xs = [[c[0][0] for c in lst] for lst in lists]
    keeps = [[c[0][-1] == -1 for c in lst] for lst in lists]
    slots = [
        [(_cr._face_slot(c[1][0], True), _cr._face_slot(c[1][1], False)) for c in lst]
        for lst in lists
    ]
    ends = [((m.source, True), (m.target, False)) for m in members]
    shared = {
        (p, q): [(ia, ib) for ia, a in enumerate(ends[p]) for ib, b in enumerate(ends[q]) if a == b]
        for p, q in pairs
    }
    combos = []
    # Every combination in ``itertools.product`` order, pruned level by level:
    # each term of a combination's crossing total (a member's own crossings,
    # a pair's mutual crossings) is non-negative, so a partial total already
    # at ``cur`` cannot finish below it, and a pair that clashes or collides
    # rejects every completion. Each pair is judged once both of its members
    # are chosen; the kept combinations and their totals are exactly those of
    # the flat product test.
    last = n - 1
    idx: list[int] = []

    # The same member pair meets again under every prefix that picks the same two
    # candidates: both tests are pure functions of the two candidates' segments,
    # so they are memoised per search on the (member, candidate) indices.
    cross_memo: dict[tuple[int, int, int, int], int] = {}
    collide_memo: dict[tuple[int, int, int, int], bool] = {}

    def pair_ok(level: int, i: int, x: int) -> int | None:
        for p in range(level):
            j = idx[p]
            if any(
                _cr._slots_clash(slots[p][j][ia], slots[level][i][ib])
                for ia, ib in shared[(p, level)]
            ):
                return None
            k = (p, j, level, i)
            c = cross_memo.get(k)
            if c is None:
                c = cross_memo[k] = _cr._cross_segs(segs[p][j], segs[level][i])
            x += c
            if x >= cur or (base.tie and c >= 2):
                return None  # tie phase: the pair must stop crossing twice
            hit = collide_memo.get(k)
            if hit is None:
                hit = collide_memo[k] = _cr._runs_collide(segs[p][j], segs[level][i])
            if hit:
                return None
        return x

    def extend(level: int, x: int) -> None:
        for i in range(len(lists[level])):
            nx = x + xs[level][i]
            if nx >= cur:
                continue
            nx = pair_ok(level, i, nx)
            if nx is None:
                continue
            if level < last:
                idx.append(i)
                extend(level + 1, nx)
                idx.pop()
                continue
            full = (*idx, i)
            if all(keeps[k][j] for k, j in enumerate(full)):
                continue  # every member keeps its route: no move
            picks = [lists[k][j] for k, j in enumerate(full)]
            combos.append(((nx, sum(p[0][1] for p in picks), [p[0][2:] for p in picks]), full))

    extend(0, 0)
    combos.sort(key=lambda c: c[0])
    best: Move | None = None
    for _, chosen in combos[:_ORACLE_BUDGET]:
        picks = [lists[k][i] for k, i in enumerate(chosen)]
        grown = _cr._merge_growth(*(p[3] for p in picks))
        combo = [(m.id, p[1]) for m, p in zip(members, picks, strict=False) if p[0][-1] != -1]
        best = _better(best, _try(geo, combo, grown, base))
        if best is not None:
            break
    return best


#: Extra joint-search candidates per member: the best of each route shape the
#: ink-ranked pool left out (1.10.12 WS5).
_DIVERSE_POOL = 40


def _shape_key(c: _cr.Cand) -> tuple:
    """A candidate's route shape: entry face, its horizontal lanes and its last
    vertical column. Two nested return-bus routes differ here even when the
    shorter one of each shape fills the ink-ranked pool."""
    pf, qf, interior = c[1]
    poly = c[2]
    lanes = tuple(
        sorted(
            {
                round(p[1])
                for p, q in zip(poly, poly[1:], strict=False)
                if abs(p[1] - q[1]) < AXIS_EPS and abs(p[0] - q[0]) >= GRID
            }
        )
    )
    cols = [
        round(p[0])
        for p, q in zip(poly, poly[1:], strict=False)
        if abs(p[0] - q[0]) < AXIS_EPS and abs(p[1] - q[1]) >= GRID
    ]
    face = "top" if "top" in contact_faces(*qf) else "left"
    return face, lanes, cols[-1] if cols else None


def _diverse(tail: Sequence[_cr.Cand], head: Sequence[_cr.Cand]) -> list[_cr.Cand]:
    """The best candidate of each route shape in ``tail`` that ``head`` lacks.

    The joint search keeps the ``_JOINT_POOL`` lowest-ink candidates per
    member, so two replies that must NEST (outer lane + outer column for the
    wider span) were never paired: the longer outer route of each shape ranked
    past the pool. Adding one candidate per missing shape keeps the search
    small and lets it find the nesting."""
    seen = {_shape_key(c) for c in head}
    out: list[_cr.Cand] = []
    for c in tail:
        k = _shape_key(c)
        if k in seen:
            continue
        seen.add(k)
        out.append(c)
        if len(out) >= _DIVERSE_POOL:
            break
    return out


def _thirds(geo: DiagramGeometry, a: str, b: str) -> list[str]:
    """Edges sharing an endpoint node with ``a`` or ``b`` (declared order)."""
    ends = {x for e in (_edge(geo, a), _edge(geo, b)) for x in (e.source, e.target)}
    out = [
        o.id
        for o in geo.edges
        if o.id not in (a, b)
        and None not in o.exit
        and None not in o.entry
        and ({o.source, o.target} & ends)
    ]
    return out[:_MAX_THIRDS]


def _best_joint(geo: DiagramGeometry, a: str, b: str, base: _Base) -> Move | None:
    """Joint re-route of a crossing pair, then of the pair with one edge that
    shares an endpoint with it."""
    found = _best_group(geo, (a, b), base)
    if found is not None:
        return found
    best: Move | None = None
    for c in _thirds(geo, a, b):
        best = _better(best, _best_group(geo, (a, b, c), base))
    return best


# --------------------------------------------------------------------------- #
# The planner
# --------------------------------------------------------------------------- #


def _leg_shifts(poly: Sequence[Point], mate: Sequence[Point]) -> list[tuple[int, list[Point]]]:
    """Interior points of ``poly`` with one interior leg (both ends waypoints)
    moved across its axis, ranked by the size of the move. The targets are
    the grid lines just past each of ``mate``'s vertices on that axis, and a
    few grid steps either way, so the leg can clear the partner's corner."""
    out: list[tuple[int, list[Point]]] = []
    for i in range(1, len(poly) - 2):
        p, q = poly[i], poly[i + 1]
        axis = leg_axis(p, q)
        if axis not in ("H", "V"):
            continue
        k = 0 if axis == "V" else 1
        cur = p[k]
        targets = {cur + s * GRID for s in range(-6, 7) if s}
        for m in mate:
            targets |= {m[k] + s * GRID for s in _SHIFT_STEPS}
        for t in sorted(targets, key=lambda v: (abs(v - cur), v)):
            if t % GRID or abs(t - cur) < AXIS_EPS:
                continue
            pts = [(x[0], x[1]) for x in poly[1:-1]]
            for j in (i - 1, i):
                px, py = pts[j]
                pts[j] = (t, py) if k == 0 else (px, t)
            out.append((round(abs(t - cur)), pts))
    out.sort(key=lambda r: r[0])
    return out


def _hugs(a: tuple, b: tuple) -> bool:
    """Two leg sets with a parallel pair under two grid steps apart whose
    extents overlap (a new collinear / shared-corridor look)."""
    for la, lb in ((a[0], b[0]), (a[1], b[1])):
        for c1, s1, e1 in la:
            for c2, s2, e2 in lb:
                if abs(c1 - c2) < 2 * GRID and min(e1, e2) - max(s1, s2) > AXIS_EPS:
                    return True
    return False


def _shift_moves(geo: DiagramGeometry, a: str, b: str, base: _Base) -> Move | None:
    """Double-cross phase: move one interior leg of either edge, or one of
    each jointly, so the pair stops crossing twice. Combinations are ranked by
    the crossings they leave and the size of the move; the best few are
    checked by the oracle (a face / corridor change is :func:`_best_joint`)."""
    polys = _cr._polylines(geo)
    pa, pb = polys.get(a), polys.get(b)
    if not pa or not pb:
        return None
    rest_ids = [x for x in sorted(polys) if x not in (a, b)]
    rest = [_cr._segs(polys[x]) for x in rest_ids]

    obstacles = [geo.nodes[n] for n in sorted(geo.nodes)]
    obstacles += [c for c in (_cr._caption(geo, n) for n in sorted(geo.nodes)) if c is not None]

    def struck(poly: Sequence[Point]) -> set[int]:
        return {
            k
            for p, q in zip(poly, poly[1:], strict=False)
            for k, o in enumerate(obstacles)
            if segment_crosses_box(p, q, o)
        }

    def unrelated(eid: str) -> list[tuple]:
        ends = {_edge(geo, eid).source, _edge(geo, eid).target}
        return [
            r
            for x, r in zip(rest_ids, rest, strict=True)
            if not ({_edge(geo, x).source, _edge(geo, x).target} & ends)
        ]

    def options(
        eid: str, poly: Sequence[Point], mate: Sequence[Point]
    ) -> list[tuple[int, int, list[Point]]]:
        far = unrelated(eid)
        hit = struck(poly)  # icons / captions the route already strikes
        e = _edge(geo, eid)
        ends = [geo.nodes[n] for n in (e.source, e.target) if n in geo.nodes]
        homes = [
            c
            for c in geo.containers.values()
            if ends
            and all(
                c.x <= n.x and c.y <= n.y and n.right <= c.right and n.bottom <= c.bottom
                for n in ends
            )
        ]
        own = _cr._segs(poly)
        out = [(sum(_cr._cross_segs(own, r) for r in rest), 0, list(poly))]
        for d, pts in _leg_shifts(poly, mate)[:_SHIFT_POOL]:
            cand = [poly[0], *pts, poly[-1]]
            sp = _cr._segs(cand)
            new_pts = [q for q in cand if q not in poly]
            if any(
                not (c.x < q[0] < c.right and c.y < q[1] < c.bottom) for q in new_pts for c in homes
            ):
                continue  # the leg would leave a container holding both ends
            if not struck(cand) <= hit:
                continue  # a moved leg runs through an icon or a caption
            moved = _cr._segs(new_pts or cand[:1])
            if any(_hugs(moved, r) for r in far):
                continue  # a moved leg would run beside an unrelated edge
            out.append((sum(_cr._cross_segs(sp, r) for r in rest), d, cand))
        return out

    oa, ob = options(a, pa, pb), options(b, pb, pa)
    cur = oa[0][0] + ob[0][0] + _pair_x(pa, pb) + base.slack
    combos = []
    for ia, (xa, da, ca) in enumerate(oa):
        for ib, (xb, db, cb) in enumerate(ob):
            if ia == 0 and ib == 0:
                continue
            px = _pair_x(ca, cb)
            if px >= 2 or xa + xb + px > cur or _hugs(_cr._segs(ca), _cr._segs(cb)):
                continue
            combos.append(((xa + xb + px, da + db, ia, ib), ia, ib))
    combos.sort(key=lambda c: c[0])
    # An edge whose own route already fails the cheap pre-filter (a bottom exit
    # through its own caption) is judged by the oracle alone.
    lax = {
        eid: not _admissible_route(geo, eid, _route_of(_edge(geo, eid)), [a, b]) for eid in (a, b)
    }
    best: Move | None = None
    tried = 0
    for _k, ia, ib in combos:
        combo = []
        for eid, poly, i in ((a, oa[ia][2], ia), (b, ob[ib][2], ib)):
            if i:
                combo.append(
                    (eid, replace_points(_edge(geo, eid), _clean(poly[0], poly[1:-1], poly[-1])))
                )
        if not all(lax[rid] or _admissible_route(geo, rid, r, [a, b]) for rid, r in combo):
            continue
        tried += 1
        best = _try(geo, combo, {}, base)
        if best is not None or tried >= _ORACLE_BUDGET:
            break
    return best


#: Leg shifts kept per edge in the double-cross phase.
_SHIFT_POOL = 80
#: Grid steps past a partner vertex a shifted leg may land on (either side).
_SHIFT_STEPS = tuple(s * k for k in (1, 2, 3, 4, 6, 9, 13, 17) for s in (-1, 1))


def _find_move(
    work: DiagramGeometry,
    a: str,
    b: str,
    base: _Base,
    frozen: AbstractSet[str],
    ok: Callable[[Move | None], Move | None],
) -> Move | None:
    """The first of swap / best single re-route / joint re-route that applies
    (in the double-cross phase a single leg shift is tried first)."""
    for move in (
        lambda: ok(_shift_moves(work, a, b, base)) if base.tie else None,
        lambda: ok(_swap_moves(work, a, b, base)),
        lambda: _better(
            None if a in frozen else ok(_best_single(work, a, base)),
            None if b in frozen else ok(_best_single(work, b, base)),
        ),
        lambda: ok(_best_joint(work, a, b, base)),
    ):
        found = move()
        if found is not None:
            return found
    return None


def _commit(
    work: DiagramGeometry,
    found: Move,
    routes: dict[str, Route],
    grown_all: dict[str, Box],
    text_dx: float,
) -> tuple[DiagramGeometry, float]:
    moved, grown, _dx, _sc = found
    for rid, route in moved.items():
        work = _cr._with_route(work, rid, route)
        routes[rid] = route
    if grown:
        applied = _cr._with_growth(work, grown)
        if applied is not None:
            work, dx = applied
            text_dx += dx
            grown_all.update({cid: work.containers[cid] for cid in grown})
    return work, text_dx


def plan_crossing_repair_geo(
    geo: DiagramGeometry,
    frozen: AbstractSet[str] = frozenset(),
) -> tuple[CaptionPlan, DiagramGeometry]:
    """Plan re-routes so every crossing a legal face / corridor change can
    remove without adding a finding is removed. Returns the plan and the
    geometry it produces; ``geo`` is not modified.

    ``frozen`` (1.13.0): edge ids never moved (they remain obstacles); a
    move that would re-route one is rejected."""
    with ranking_memo():
        return _plan_crossing_repair_geo(geo, frozenset(frozen))


def _plan_crossing_repair_geo(
    geo: DiagramGeometry,
    frozen: frozenset[str],
) -> tuple[CaptionPlan, DiagramGeometry]:
    def ok(m: Move | None) -> Move | None:
        if m is None or not frozen or not (set(m[0]) & frozen):
            return m
        return None

    work = replace(
        geo, edges=list(geo.edges), containers=dict(geo.containers), text_boxes=dict(geo.text_boxes)
    )
    routes: dict[str, Route] = {}
    grown_all: dict[str, Box] = {}
    text_dx = 0.0
    current().rank_cache.clear()
    cap = len(collinear_edge_pairs(geo))
    order = {e.id: i for i, e in enumerate(geo.edges)}
    tried: set[tuple[str, str, int]] = set()
    for _ in range(_MAX_PASSES):
        pairs = crossing_pairs(work)
        if not pairs:
            break
        progressed = False
        for a, b, _n in sorted(
            pairs, key=lambda p: (min(order.get(p[0], 0), order.get(p[1], 0)), p)
        ):
            if not any((a, b) == (x, y) for x, y, _ in crossing_pairs(work)):
                continue  # removed by an earlier move
            ea, eb = _edge(work, a), _edge(work, b)
            if None in ea.exit or None in ea.entry or None in eb.exit or None in eb.entry:
                continue
            # WS10: a boundary-to-boundary edge (container endpoint) is routed
            # deterministically on its container faces and has no node caption /
            # node route to swap, so the crossing-repair pass never reroutes it.
            if not is_node_edge(work, ea) or not is_node_edge(work, eb):
                continue
            if a in frozen and b in frozen:
                continue  # 1.13.0: both routes are hand-pinned
            key = (a, b, len(routes))
            if key in tried:
                continue
            tried.add(key)
            base = _Base(work, cap)
            found = _find_move(work, a, b, base, frozen, ok)
            if found is None:
                continue
            work, text_dx = _commit(work, found, routes, grown_all, text_dx)
            progressed = True
        if not progressed:
            break
    # Double-cross phase: a pair that crosses 2+ times may need an equal-total
    # joint re-route that the strict pass above refuses.
    for _ in range(_MAX_PASSES):
        dbl = edge_pair_double_crossings(work)
        progressed = False
        for a, b, _n in dbl:
            if a in frozen and b in frozen:
                continue
            ea, eb = _edge(work, a), _edge(work, b)
            if None in (*ea.exit, *ea.entry, *eb.exit, *eb.entry):
                continue
            if not is_node_edge(work, ea) or not is_node_edge(work, eb):
                continue
            base = _Base(work, cap)
            base.tie, base.slack, base.pair = True, _DOUBLE_SLACK, (a, b)
            base.dbl = len(edge_pair_double_crossings(work))
            found = _find_move(work, a, b, base, frozen, ok)
            if found is None:
                continue
            work, text_dx = _commit(work, found, routes, grown_all, text_dx)
            progressed = True
            break  # the pair list is stale after a move
        if not progressed:
            break
    current().rank_cache.clear()
    return CaptionPlan(routes, grown_all, text_dx), work


def plan_crossing_repair(geo: DiagramGeometry) -> CaptionPlan:
    """The plan part of :func:`plan_crossing_repair_geo`."""
    return plan_crossing_repair_geo(geo)[0]


# --------------------------------------------------------------------------- #
# Measuring side: avoidable crossings (Xav / edge-crossing-avoidable)
# --------------------------------------------------------------------------- #


@joined_scoped
def avoidable_crossings(geo: DiagramGeometry) -> tuple[int, list[str]]:
    """How many crossings a greedy sequence of single-edge legal face swaps
    removes, and the swaps (``"<edge> <exit>-><entry> -<gain>"``).

    A swap re-routes ONE edge onto a different legal face pair (exit right, or
    bottom from an uncaptioned source; entry left/top; at least one face
    changed) with the :func:`face_shapes` family, admitted only when it passes
    the WS2 cheap geometry (no icon, caption, text box, foreign container or
    container caption crossed, no shared corridor, no border ride, no detour
    hook) and adds no routing finding. Each edge swaps at most once; a swap is
    kept only when it strictly lowers the total crossing count."""
    polys = dict(_cr._polylines(geo))
    ids = sorted(polys)
    by_id = {e.id: e for e in geo.edges}

    def total(ps: dict[str, list[Point]]) -> int:
        return sum(_pair_x(ps[x], ps[y]) for i, x in enumerate(ids) for y in ids[i + 1 :])

    t0 = total(polys)
    if not t0:
        return 0, []
    work = geo
    base_errors, base_warnings = _cr._violations(geo)
    base_findings = frozenset(base_errors) | frozenset(base_warnings)
    swapped: set[str] = set()
    applied: list[str] = []
    while True:
        best = None
        for eid in ids:
            if eid in swapped or eid not in by_id:
                continue
            # WS10: a container-endpoint edge is not face-swappable (no node to
            # re-anchor); its crossings are counted but never "avoidable".
            if not is_node_edge(work, by_id[eid]):
                continue
            cur = _edge_x(polys, eid, polys[eid])
            if cur == 0:
                continue
            e = _edge(work, eid)
            cur_exit = set(contact_faces(*e.exit)) & {"right", "bottom"}
            cur_entry = set(contact_faces(*e.entry)) & {"left", "top"}
            for cand in _ranked(work, e, side=False):
                pf, qf = cand[1][0], cand[1][1]
                fx = set(contact_faces(*pf)) & {"right", "bottom"}
                fn = set(contact_faces(*qf)) & {"left", "top"}
                if fx & cur_exit and fn & cur_entry:
                    continue  # not a face swap
                gain = cur - _edge_x(polys, eid, cand[2])
                if gain <= 0 or (best is not None and gain <= best[0]):
                    break  # ranked by crossings: no later candidate gains more
                if cand[3]:
                    continue  # needs a container to grow: not a plain swap
                trial = _cr._with_route(work, eid, cand[1])
                errors, warnings = _cr._violations(trial)
                if (frozenset(errors) | frozenset(warnings)) - base_findings:
                    continue
                tag = f"{_face_name(fx)}->{_face_name(fn)}"
                best = (gain, eid, tag, cand)
                break  # candidates are ranked by crossings: the first admitted is best
        if best is None:
            break
        gain, eid, tag, cand = best
        work = _cr._with_route(work, eid, cand[1])
        polys[eid] = list(cand[2])
        swapped.add(eid)
        applied.append(f"{eid} {tag} -{gain}")
    current().rank_cache.clear()
    return t0 - total(polys), applied


def _face_name(faces: set[str]) -> str:
    for f in ("right", "bottom", "left", "top"):
        if f in faces:
            return f
    return "?"


__all__ = [
    "avoidable_crossings",
    "crossing_pairs",
    "face_shapes",
    "plan_crossing_repair",
    "plan_crossing_repair_geo",
]
