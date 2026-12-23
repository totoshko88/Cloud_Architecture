"""Move band-mode vertical legs off group / container captions (1.26.0, PR-D 1b-B).

Why this exists
---------------
In band mode (``bandgroup-*`` boxes, one captioned group per band) every
inter-band edge crosses each group box top and bottom. A caption is
left-aligned, so the text covers only the left part of its strip and the strip
is free to the right of the text, but the router allocates vertical corridors
without looking at caption text: 54 edge/caption pairs on the 10 Hypermark
diagrams (``edge-crosses-container-label``, 57 by lint).

What it does
------------
:func:`plan_band_caption_repair_geo` runs only when the diagram draws at least
one ``bandgroup-*`` box. For every edge (sorted by id) whose route cuts a
container or group caption (:func:`geometry.check_edge_crosses_container_label`
on that edge alone) it tries, keeping the edge's own exit and entry contacts:

* **leg shift**: one interior vertical leg moved to another x;
* **Z route**: stub out of the exit face, a horizontal run in a free row, one
  vertical at a free x, a horizontal run in a second free row, stub into the
  entry face.

Candidates that cut fewer captions, cross no node icon or caption and lie
inside the innermost container holding both ends are ordered by
``(caption cuts, length, vertical x, rows)`` and the first one the full oracle
accepts is kept: no routing error, warning, crossing, rail, own-caption cut or
finding the diagram did not already have (:class:`caption_routing._Score`),
and no border ride at the lint reach.

Pure and deterministic: edges by id, candidates by a total order, no
dependence on dict or set order. Edges in ``frozen`` are never moved. A diagram
without a band group is returned untouched, so non-band output is unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import replace

from rule_engine import caption_routing as _cr
from rule_engine.caption_routing import CaptionPlan, Route
from rule_engine.geometry import (
    GRID,
    Box,
    DiagramGeometry,
    EdgeGeom,
    check_edge_crosses_container_label,
    check_edge_on_container_border,
    collapse_collinear,
    contact_faces,
    edge_polyline,
    is_node_edge,
    node_caption_box,
    segment_crosses_box,
)
from rule_engine.plan_context import joined_scoped

Point = tuple[float, float]

#: Grid steps either side of a cut leg tried by the leg shift.
_SHIFT_STEPS = 60
#: Candidates per edge that reach the full oracle.
_ORACLE_BUDGET = 40
#: Repair passes over one edge (a second cut may need its own move).
_MAX_PASSES = 3
#: Head-on stub out of / into a face (two grid steps).
_STUB = 2 * GRID
#: Rows / columns kept per family before the cross product.
_MAX_ROWS = 4


def is_band_mode(geo: DiagramGeometry) -> bool:
    """True when the diagram draws at least one ``bandgroup-*`` box."""
    # A dashed borderless group style (the Hypermark skin) is parsed as a
    # Boundary container, a plain one as a decorative group box.
    return any(gid.startswith("bandgroup-") for gid in (*geo.group_boxes, *geo.containers))


def caption_cuts(geo: DiagramGeometry, e: EdgeGeom) -> list[tuple[str, str]]:
    """``(edge_id, container_or_group_id)`` caption cuts of edge ``e`` alone."""
    return check_edge_crosses_container_label(replace(geo, edges=[e]))


def _route(e: EdgeGeom, poly: Sequence[Point]) -> Route:
    return (tuple(e.exit), tuple(e.entry), tuple(poly[1:-1]))  # type: ignore[return-value]


def _length(poly: Sequence[Point]) -> float:
    return sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in zip(poly, poly[1:], strict=False))


def _vertical_legs(poly: Sequence[Point]) -> list[int]:
    """Indexes ``i`` of interior vertical legs ``poly[i] -> poly[i+1]`` whose
    neighbours are horizontal, so moving the leg keeps every leg axis-aligned."""
    out: list[int] = []
    for i in range(1, len(poly) - 2):
        a, b = poly[i], poly[i + 1]
        if abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[1]) < 1e-6:
            continue
        prev, nxt = poly[i - 1], poly[i + 2]
        if abs(prev[1] - a[1]) > 1e-6 or abs(nxt[1] - b[1]) > 1e-6:
            continue
        out.append(i)
    return out


def _shifted(poly: Sequence[Point], i: int, x: float) -> list[Point]:
    pts = list(poly)
    pts[i] = (x, pts[i][1])
    pts[i + 1] = (x, pts[i + 1][1])
    return pts


def _outward(face: str) -> Point:
    return {"right": (1.0, 0.0), "left": (-1.0, 0.0), "bottom": (0.0, 1.0), "top": (0.0, -1.0)}[
        face
    ]


def _face(frac: tuple[float | None, float | None], exit: bool) -> str | None:
    faces = contact_faces(*frac)
    order = ("right", "bottom") if exit else ("left", "top")
    for f in order:
        if f in faces:
            return f
    return None


def _holder(geo: DiagramGeometry, e: EdgeGeom) -> Box | None:
    """Innermost Boundary container holding both endpoint boxes."""
    s, t = geo.nodes.get(e.source), geo.nodes.get(e.target)
    if s is None or t is None:
        return None
    best: Box | None = None
    for cid in sorted(geo.containers):
        c = geo.containers[cid]
        if cid.startswith("bandgroup-"):
            continue
        if all(
            c.x <= b.x and b.right <= c.right and c.y <= b.y and b.bottom <= c.bottom
            for b in (s, t)
        ):
            if best is None or c.w * c.h < best.w * best.h:
                best = c
    return best


#: Caption strip a band group reserves inside its top edge.
_GROUP_STRIP = 28.0


def _group_boxes(geo: DiagramGeometry) -> list[Box]:
    """Every band-group box, parsed as a decorative group or as a container."""
    out = [geo.group_boxes[g] for g in sorted(geo.group_boxes) if g.startswith("bandgroup-")]
    out += [geo.containers[c] for c in sorted(geo.containers) if c.startswith("bandgroup-")]
    return out


def _canvas(geo: DiagramGeometry) -> Box | None:
    """The box spanning every node and container, one corridor wider: the
    holder of an edge whose ends share no container (an external actor)."""
    boxes = [*geo.nodes.values(), *geo.containers.values()]
    if not boxes:
        return None
    x0 = min(b.x for b in boxes) - 3 * GRID
    y0 = min(b.y for b in boxes) - 3 * GRID
    x1 = max(b.right for b in boxes) + 3 * GRID
    y1 = max(b.bottom for b in boxes) + 3 * GRID
    return Box("canvas", x0, y0, x1 - x0, y1 - y0)


def _obstacles(geo: DiagramGeometry, skip: AbstractSet[str]) -> list[Box]:
    out: list[Box] = []
    for nid in sorted(geo.nodes):
        if nid in skip:
            continue
        box = geo.nodes[nid]
        out.append(box)
        out.append(node_caption_box(box, geo.node_labels.get(nid, "")))
    return out


def _clean(poly: Sequence[Point], obstacles: Sequence[Box], holder: Box | None) -> bool:
    for a, b in zip(poly, poly[1:], strict=False):
        if abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6:
            return False
        if any(segment_crosses_box(a, b, o) for o in obstacles):
            return False
    if holder is not None:
        for x, y in poly[1:-1]:
            if not (holder.x + GRID <= x <= holder.right - GRID):
                return False
            if not (holder.y <= y <= holder.bottom - GRID):
                return False
    return True


def _grid_range(lo: float, hi: float) -> list[float]:
    start = int(lo // GRID) + 1
    stop = int(hi // GRID)
    return [float(k * GRID) for k in range(start, stop + 1)]


def _z_routes(geo: DiagramGeometry, e: EdgeGeom, poly: Sequence[Point]) -> list[list[Point]]:
    """Z-shaped alternatives with the same contacts (see module docstring)."""
    fe, fq = _face(e.exit, True), _face(e.entry, False)
    if fe is None or fq is None:
        return []
    P, Q = poly[0], poly[-1]
    ox, oy = _outward(fe)
    P1 = (P[0] + ox * _STUB, P[1] + oy * _STUB)
    ix, iy = _outward(fq)
    Q1 = (Q[0] + ix * _STUB, Q[1] + iy * _STUB)
    holder = _holder(geo, e) or _canvas(geo)
    if holder is None:
        return []
    obstacles = _obstacles(geo, frozenset())

    def row_ok(y: float, x0: float, x1: float) -> bool:
        a, b = (min(x0, x1), y), (max(x0, x1), y)
        return not any(segment_crosses_box(a, b, o) for o in obstacles)

    # Rows: the stub rows, then the gaps between band groups nearest each
    # stub, then the strip just under the caption of the target's own group.
    groups = _group_boxes(geo)
    rows = _grid_range(holder.y, holder.bottom - GRID)
    gap = [y for y in rows if not any(g.y - GRID <= y <= g.bottom + GRID for g in groups)]
    inner_b: list[float] = []
    t = geo.nodes[e.target]
    for g in groups:
        if g.x <= t.x and t.right <= g.right and g.y <= t.y and t.bottom <= g.bottom:
            inner_b = [y for y in rows if g.y + _GROUP_STRIP + GRID <= y <= t.y - GRID]
    rows_a = [P1[1], *sorted(gap, key=lambda y: (abs(y - P1[1]), y))[:_MAX_ROWS]]
    rows_b = [
        Q1[1],
        *sorted(gap, key=lambda y: (abs(y - Q1[1]), y))[:_MAX_ROWS],
        *sorted(inner_b, key=lambda y: (abs(y - Q1[1]), y))[:2],
    ]
    cols = _grid_range(holder.x + GRID, holder.right - GRID)
    out: list[list[Point]] = []
    for ya in rows_a:
        lead = [P, P1, (P1[0], ya)]
        if fe in ("bottom", "top") and (ya - P1[1]) * oy < 0:
            continue  # the stub would turn back into the source
        for yb in rows_b:
            if fq in ("bottom", "top") and (Q1[1] - yb) * (-iy) < 0:
                continue  # the approach would come up into the target
            tail = [(Q1[0], yb), Q1, Q]
            for xv in cols:
                if not row_ok(ya, P1[0], xv) or not row_ok(yb, xv, Q1[0]):
                    continue
                out.append(collapse_collinear([*lead, (xv, ya), (xv, yb), *tail]))
    return out


def _head_on(e: EdgeGeom, poly: Sequence[Point]) -> bool:
    """The first leg leaves the exit face outward, the last enters the entry
    face inward, each at least one grid step long."""
    fe, fq = _face(e.exit, True), _face(e.entry, False)
    if fe is None or fq is None or len(poly) < 2:
        return False
    ox, oy = _outward(fe)
    (ax, ay), (bx, by) = poly[0], poly[1]
    if (bx - ax) * ox + (by - ay) * oy < GRID - 1e-6:
        return False
    ix, iy = _outward(fq)
    (cx, cy), (dx, dy) = poly[-2], poly[-1]
    return (cx - dx) * ix + (cy - dy) * iy >= GRID - 1e-6


#: Entry contacts tried besides the edge's own (left face first: a left entry
#: lets the approach run under a caption instead of dropping through it).
_ENTRY_ALTERNATIVES = ((0.0, 0.5), (0.0, 0.25), (0.0, 0.75), (0.5, 0.0), (0.25, 0.0), (0.75, 0.0))

Cand = tuple[EdgeGeom, list[Point]]


def _candidates(geo: DiagramGeometry, e: EdgeGeom, cuts: int) -> list[Cand]:
    poly = edge_polyline(geo, e)
    raw: list[tuple[int, EdgeGeom, list[Point]]] = []
    for i in _vertical_legs(poly):
        x0 = poly[i][0]
        for k in range(1, _SHIFT_STEPS + 1):
            raw.append((0, e, _shifted(poly, i, x0 + k * GRID)))
            raw.append((0, e, _shifted(poly, i, x0 - k * GRID)))
    raw.extend((0, e, z) for z in _z_routes(geo, e, poly))
    for rank, frac in enumerate(_ENTRY_ALTERNATIVES, 1):
        if tuple(e.entry) == frac:
            continue
        v = replace(e, entry=frac, points=[])
        vpoly = edge_polyline(geo, v)
        raw.extend((rank, v, z) for z in _z_routes(geo, v, vpoly))
    holder = _holder(geo, e) or _canvas(geo)
    obstacles = _obstacles(geo, frozenset({e.source, e.target}))
    ends = [geo.nodes[e.source], geo.nodes[e.target]]
    polys = _cr._polylines(geo)
    others = [_cr._segs(polys[o]) for o in sorted(polys) if o != e.id]
    scored: list[tuple[tuple, Cand]] = []
    seen: set[tuple] = set()
    for rank, v, cand in raw:
        key = (tuple(v.entry), tuple((round(x), round(y)) for x, y in cand))
        if key in seen or len(cand) < 2:
            continue
        seen.add(key)
        if not _head_on(v, cand):
            continue
        sp = _cr._segs(cand)
        x = sum(_cr._cross_segs(sp, o) for o in others)
        xs = tuple(p[0] for p in cand)
        scored.append(((x, rank, round(_length(cand)), len(cand), xs, key), (v, cand)))
    scored.sort(key=lambda r: r[0])
    out: list[Cand] = []
    for _k, (v, cand) in scored:
        if len(out) >= _ORACLE_BUDGET:
            break
        if not _clean(cand, obstacles, holder):
            continue
        # Interior legs must not run through either endpoint's own icon.
        inner = cand[1:-1]
        if any(
            segment_crosses_box(a, b, n)
            for a, b in zip(inner, inner[1:], strict=False)
            for n in ends
        ):
            continue
        if len(caption_cuts(geo, replace(v, points=list(cand[1:-1])))) >= cuts:
            continue
        out.append((v, cand))
    return out


def _acceptable(sc: _cr._Score, base: _cr._Score, removed: int) -> bool:
    """No error, collinear pair or own-caption cut is added and the warnings
    drop; no crossing is added (``build_diagram`` drops a finishing plan that
    adds one). A move may add one rail (a long run beside a node column) per
    warning it saves. ``removed`` is the number of caption cuts the move
    removes (at least one)."""
    return (
        sc.errors <= base.errors
        and removed >= 1
        and sc.crossings <= base.crossings
        and sc.collinear <= base.collinear
        and sc.own <= base.own
        and sc.vis <= base.vis
        and sc.warnings < base.warnings
        and sc.warnings + sc.rails <= base.warnings + base.rails
    )


def _best_move(
    work: DiagramGeometry, e: EdgeGeom, base: _cr._Score, base_findings: frozenset, cuts: int
) -> tuple[DiagramGeometry, Route] | None:
    rides = set(check_edge_on_container_border(replace(work, edges=[e])))
    for v, cand in _candidates(work, e, cuts)[:_ORACLE_BUDGET]:
        route = _route(v, cand)
        moved_e = replace(v, points=list(route[2]))
        # The lint reach (one grid step), stricter than the solver's 4px.
        if set(check_edge_on_container_border(replace(work, edges=[moved_e]))) - rides:
            continue
        trial = _cr._with_route(work, e.id, route)
        removed = cuts - len(caption_cuts(trial, next(o for o in trial.edges if o.id == e.id)))
        if not _acceptable(_cr._score(trial), base, removed):
            continue
        errors, warnings = _cr._violations(trial)
        if (frozenset(errors) | frozenset(warnings)) - base_findings:
            continue
        return trial, route
    return None


@joined_scoped
def plan_band_caption_repair_geo(
    geo: DiagramGeometry,
    frozen: AbstractSet[str] = frozenset(),
) -> tuple[CaptionPlan, DiagramGeometry]:
    """Plan the moves described in the module docstring. Returns the plan and
    the geometry it produces; ``geo`` is not modified."""
    work = replace(
        geo, edges=list(geo.edges), containers=dict(geo.containers), text_boxes=dict(geo.text_boxes)
    )
    routes: dict[str, Route] = {}
    if not is_band_mode(geo):
        return CaptionPlan(routes, {}), work
    for eid in sorted(e.id for e in geo.edges):
        if eid in frozen:
            continue
        for _ in range(_MAX_PASSES):
            e = next(o for o in work.edges if o.id == eid)
            if None in e.exit or None in e.entry or not is_node_edge(work, e):
                break
            cuts = len(caption_cuts(work, e))
            if not cuts:
                break
            base = _cr._score(work)
            errors, warnings = _cr._violations(work)
            found = _best_move(work, e, base, frozenset(errors) | frozenset(warnings), cuts)
            if found is None:
                break
            work, route = found
            routes[eid] = route
    return CaptionPlan(routes, {}), work


__all__ = ["plan_band_caption_repair_geo", "caption_cuts", "is_band_mode"]
