"""Geometry: routes (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

from rule_engine.geometry.captions import caption_lines, node_caption_box
from rule_engine.geometry.model import Box, DiagramGeometry, EdgeGeom
from rule_engine.geometry.orthogonal import AXIS_EPS, Point, leg_axis

# --------------------------------------------------------------------------- #
# Route quality cost (v1.6.0)
#
# The routers choose every corridor, lane, and face by RULE, with no view of the
# diagram as a whole — ~25 named patterns in diagram-standards.md, each distilled
# from a hand-edit. That works until two patterns want the same plane, and then
# only a measurement can say which route is better.
#
# Two reviewer hand-edits of the AWS HA landscape (2026-09-26) made the case and
# also pinned down the objective:
#
#   * The first edit removed 2 parallel rails while *adding* a crossing (7 -> 6
#     crossings, 4 -> 2 rails). A crossing-only objective would have rejected it,
#     so rails must be weighted at least as heavily as crossings.
#   * The second edit improved every number at once (3 crossings, 2 rails, 45
#     turns, 10.0k ink against 7 / 4 / 50 / 11.0k), which is what a scored router
#     should be able to find.
#
# A third, decisive experiment: turning on the straight-drop spine route for
# landscapes (it is currently gated to compact diagrams) cuts turns 50 -> 41 and
# ink 11.0k -> 10.5k but raises crossings 7 -> 11. So the choice between two legal
# shapes genuinely varies per edge and per layout — it cannot be settled by
# another fixed rule, only by scoring the alternatives.
#
# This function is that score. It does not choose anything yet; see
# docs/REVIEW.md -> Open gaps for why acting on it needs the contact pipeline
# inverted (contacts are currently decided by eight global passes before any edge
# is routed, so there is no per-edge decision point to score).
# --------------------------------------------------------------------------- #

#: A vertical run must span at least this much to read as a "rail" beside a column
#: rather than a step between adjacent rows (roughly two row steps).
RAIL_MIN_SPAN = 300.0


#: How close a rail may come to an unrelated node's side border before it reads as
#: part of that column. Roughly half a column gap.
RAIL_CLEARANCE = 40.0


def rail_penalty(clearance: float) -> float:
    """Graded penalty for one rail run, by how close it passes an icon.

    This is the module-level penalty *function* (distinct from the
    :attr:`RouteCost.rail_penalty` *field*, which is the sum of this function
    over a diagram's rail runs). It replaces the binary "within
    :data:`RAIL_CLEARANCE`, yes/no" verdict with a value that grades the run:
    a vertical 2px from an icon is the defect a reviewer objects to, while one
    30px away is barely a rail, and the two must not score the same.

    Contract (the required properties — see design Component 4, Property 6):

    * **monotonically non-increasing in clearance** — for clearances
      ``d1 <= d2``, ``rail_penalty(d1) >= rail_penalty(d2)``. A run that passes
      closer is never penalised less than one that passes farther.
    * **zero at and above** :data:`RAIL_CLEARANCE` — ``rail_penalty(d) == 0``
      for every ``d >= RAIL_CLEARANCE``. Once a run clears the threshold it is
      no longer a rail, so it carries no rail penalty (it may still be scored on
      turns/ink elsewhere).

    The concrete curve is a clamped linear ramp
    ``max(0, (RAIL_CLEARANCE - clearance) / RAIL_CLEARANCE)``, chosen against the
    shipped corpus: the only rail runs in the corpus (the four HA landscapes)
    pass at exactly :data:`RAIL_CLEARANCE` (40px), so they sit at the zero end of
    the ramp, and any future run that creeps closer registers a strictly larger
    penalty (``d=20 -> 0.5``, ``d=2 -> 0.95``, ``d=0 -> 1.0``). The exact shape
    is a task detail; only monotonicity and the zero-at-threshold contract are
    required. A negative clearance (a run that has crossed into the node) is
    clamped to the maximum penalty of ``1.0``.
    """
    if clearance >= RAIL_CLEARANCE:
        return 0.0
    if clearance <= 0.0:
        return 1.0
    return (RAIL_CLEARANCE - clearance) / RAIL_CLEARANCE


def edge_polyline(geo: DiagramGeometry, edge: EdgeGeom) -> list[Point]:
    """Return an edge's full polyline: exit contact, waypoints, entry contact.

    An endpoint may be a **container** id (a boundary-to-boundary peering edge,
    WS10/C15), so each endpoint resolves against ``geo.nodes`` first and then
    ``geo.containers`` — the contact fraction is a unit-square face fraction, so
    it applies to a container box exactly as to a node box."""
    src = geo.nodes.get(edge.source) or geo.containers.get(edge.source)
    tgt = geo.nodes.get(edge.target) or geo.containers.get(edge.target)
    if src is None or tgt is None or None in edge.exit or None in edge.entry:
        return []
    return (
        [(src.x + edge.exit[0] * src.w, src.y + edge.exit[1] * src.h)]
        + [(x, y) for x, y in edge.points]
        + [(tgt.x + edge.entry[0] * tgt.w, tgt.y + edge.entry[1] * tgt.h)]
    )


def is_node_edge(geo: DiagramGeometry, edge: EdgeGeom) -> bool:
    """True when BOTH endpoints are node boxes (not container boxes).

    A boundary-to-boundary edge (container endpoint, WS10/C15) is anchored on a
    container face and routed deterministically; the node-facing repair passes
    (caption-safety, crossing repair, collinear shift) reason about node
    captions and node-to-node routes, so they SKIP a non-node edge rather than
    try to reroute it (and KeyError on the missing node box)."""
    return edge.source in geo.nodes and edge.target in geo.nodes


def content_bbox(geo: DiagramGeometry) -> Box | None:
    """Return the model bounding box of everything the page draws, or None.

    Every container, every text cell (title / Flow / Legend), every node icon
    plus its caption (:func:`node_caption_box`) and every edge contact and
    waypoint — the same definition ``scripts/canvas_metrics.py`` uses for its
    ``bbox`` / ``page_ok`` columns. The shared builder sizes ``pageWidth`` /
    ``pageHeight`` to cover it (1.10.12 WS1, defect C14)."""
    boxes: list[Box] = list(geo.containers.values()) + list(geo.text_boxes.values())
    for nid, box in geo.nodes.items():
        boxes.append(box)
        label = geo.node_labels.get(nid, "")
        if caption_lines(label):
            boxes.append(node_caption_box(box, label))
    pts: list[Point] = [p for e in geo.edges for p in edge_polyline(geo, e)]
    if not boxes and not pts:
        return None
    x0 = min([b.x for b in boxes] + [p[0] for p in pts])
    y0 = min([b.y for b in boxes] + [p[1] for p in pts])
    x1 = max([b.right for b in boxes] + [p[0] for p in pts])
    y1 = max([b.bottom for b in boxes] + [p[1] for p in pts])
    return Box("bbox", x0, y0, x1 - x0, y1 - y0)


def segments_cross(s1: tuple[Point, Point], s2: tuple[Point, Point]) -> bool:
    """True when an H segment and a V segment intersect strictly inside both.

    Touching at an endpoint is not a crossing — two edges may legitimately meet at
    a shared trunk corner.
    """
    for (p1, q1), (p2, q2) in ((s1, s2), (s2, s1)):
        if leg_axis(p1, q1) != "H" or leg_axis(p2, q2) != "V":
            continue
        y, x = p1[1], p2[0]
        x0, x1 = sorted((p1[0], q1[0]))
        y0, y1 = sorted((p2[1], q2[1]))
        if x0 + AXIS_EPS < x < x1 - AXIS_EPS and y0 + AXIS_EPS < y < y1 - AXIS_EPS:
            return True
    return False
