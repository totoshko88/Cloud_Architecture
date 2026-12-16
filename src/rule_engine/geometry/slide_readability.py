"""Geometry: slide-scale readability checks (1.23.0 PR A4).

Three pure checks behind the WARNING rules ``parallel-edge-min-gap``,
``marker-overlaps-edge-label`` and ``badge-over-arrowhead``. The linter gates
them to the ``slide`` and ``topology`` classes; nothing here runs on a build.
"""

from __future__ import annotations

from rule_engine.geometry.collinear import COLLINEAR_OFFSET
from rule_engine.geometry.markers import MARKER_BADGE_RADIUS, marker_anchors, text_label_boxes
from rule_engine.geometry.model import Box, DiagramGeometry
from rule_engine.geometry.orthogonal import AXIS_EPS, Point, leg_axis, segment_crosses_box
from rule_engine.geometry.routes import edge_polyline

#: Two parallel legs must share more than this many px of span to count.
PARALLEL_MIN_SPAN = 30.0

#: Default minimum gap (px) between parallel legs when the slide scale is
#: unknown (a ``topology`` figure, or a slide block without ``figure_width_in``).
PARALLEL_MIN_GAP = 24.0

#: Length (px) of the route end that carries the arrowhead.
ARROWHEAD_TAIL = 12.0

_MARKER_DECORATIONS = ("nodemarker-", "boxmarker-")


def parallel_edge_gaps(
    geo: DiagramGeometry, min_gap: float = PARALLEL_MIN_GAP
) -> list[tuple[str, str, float]]:
    """``(edge_a, edge_b, gap)`` for parallel legs of two edges that run closer
    than ``min_gap`` px over more than :data:`PARALLEL_MIN_SPAN` px of span.

    Legs under :data:`COLLINEAR_OFFSET` apart belong to ``collinear-edges`` and
    are not repeated. Two edges that leave (or enter) one node are a fan and are
    skipped, as are two edges of one ``trunk``. One entry per pair, with the
    smallest gap found. Sorted."""
    by_id = {e.id: e for e in geo.edges}
    legs: list[tuple[str, str, float, float, float]] = []
    for e in sorted(geo.edges, key=lambda x: x.id):
        poly = edge_polyline(geo, e)
        for p, q in zip(poly, poly[1:], strict=False):
            ax = leg_axis(p, q)
            if ax == "H":
                legs.append((e.id, "H", p[1], min(p[0], q[0]), max(p[0], q[0])))
            elif ax == "V":
                legs.append((e.id, "V", p[0], min(p[1], q[1]), max(p[1], q[1])))
    found: dict[tuple[str, str], float] = {}
    for i, a in enumerate(legs):
        for b in legs[i + 1 :]:
            if a[0] == b[0] or a[1] != b[1]:
                continue
            gap = abs(a[2] - b[2])
            if gap < COLLINEAR_OFFSET - AXIS_EPS or gap >= min_gap - AXIS_EPS:
                continue
            if min(a[4], b[4]) - max(a[3], b[3]) <= PARALLEL_MIN_SPAN:
                continue
            ea, eb = by_id[a[0]], by_id[b[0]]
            if ea.source == eb.source or ea.target == eb.target:
                continue
            if ea.trunk and ea.trunk == eb.trunk:
                continue
            key = (min(a[0], b[0]), max(a[0], b[0]))
            if key not in found or gap < found[key]:
                found[key] = gap
    return [(k[0], k[1], v) for k, v in sorted(found.items())]


def _overlap(a: Box, b: Box) -> bool:
    return (
        a.x < b.right - AXIS_EPS
        and b.x < a.right - AXIS_EPS
        and a.y < b.bottom - AXIS_EPS
        and b.y < a.bottom - AXIS_EPS
    )


def marker_label_overlaps(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """``(marker, edge_id)`` for a marker disc that overlaps an edge's text
    label box. Markers are the ``nodemarker-`` / ``boxmarker-`` discs and the
    numbered flow markers (a disc of :data:`MARKER_BADGE_RADIUS` on the anchor,
    never against its own edge). Sorted, de-duplicated."""
    labels = text_label_boxes(geo)
    discs: dict[str, tuple[Box, str]] = {
        cid: (b, "") for cid, b in geo.decorations.items() if cid.startswith(_MARKER_DECORATIONS)
    }
    r = MARKER_BADGE_RADIUS
    for eid, (px, py) in marker_anchors(geo).items():
        discs[f"marker-{eid}"] = (Box(eid, px - r, py - r, 2 * r, 2 * r), eid)
    out: set[tuple[str, str]] = set()
    for mid, (box, own) in discs.items():
        for eid, lab in labels.items():
            if eid != own and _overlap(box, lab):
                out.add((mid, eid))
    return sorted(out)


def _tail(poly: list[Point], length: float) -> list[tuple[Point, Point]]:
    """The last ``length`` px of a polyline as segments, end first."""
    segs: list[tuple[Point, Point]] = []
    left = length
    for q, p in zip(reversed(poly), reversed(poly[:-1]), strict=False):
        d = abs(q[0] - p[0]) + abs(q[1] - p[1])
        if d <= 0:
            continue
        if d >= left:
            f = left / d
            segs.append(((q[0] + (p[0] - q[0]) * f, q[1] + (p[1] - q[1]) * f), q))
            return segs
        segs.append((p, q))
        left -= d
    return segs


def badge_over_arrowhead(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """``(decoration_id, edge_id)`` for a badge, attachment tag or marker disc
    that sits on the last :data:`ARROWHEAD_TAIL` px of an edge route, where the
    arrowhead is drawn. Sorted."""
    out: set[tuple[str, str]] = set()
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) < 2:
            continue
        tail = _tail(poly, ARROWHEAD_TAIL)
        for cid, box in geo.decorations.items():
            if any(segment_crosses_box(p, q, box, inset=0.0) for p, q in tail):
                out.add((cid, e.id))
    return sorted(out)
