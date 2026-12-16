"""Geometry: collinear (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

from rule_engine.geometry.captions import caption_box, caption_lines, node_caption_box
from rule_engine.geometry.model import GRID, DiagramGeometry
from rule_engine.geometry.orthogonal import (
    AXIS_EPS,
    Point,
    contact_faces,
    leg_axis,
    segment_crosses_box,
)
from rule_engine.geometry.routes import edge_polyline

#: Collinear edges (1.10.12 WS0 metric, defect C5): parallel legs closer than
#: this read as one line; shorter legs are stubs; an along-line gap up to
#: ``COLLINEAR_GAP`` still reads as one broken line.
COLLINEAR_OFFSET = 2 * GRID


COLLINEAR_MIN_LEN = 2 * GRID


COLLINEAR_GAP = 120.0


#: 1.14.0 (RE-FB-003): minimum OVERLAP length (px) of two parallel legs of edges
#: sharing no endpoint node before the pair is a ``cross-source-overlap``.
CROSS_SOURCE_OVERLAP_MIN = 10.0


#: Reason priority when one pair of edges shows several collinear kinds.
_COLLINEAR_KIND_RANK = {
    "end-to-end-merge": 0,
    "cross-source-overlap": 1,
    "pass-through-illusion": 2,
    "collinear": 3,
}


def _same_face_trunk(ea, eb, shared) -> bool:
    """1.13.0 phase 3 (item 11, F16): True when ``ea`` and ``eb`` both LEAVE
    the shared node on the same face, or both ENTER it on the same face.

    Such a pair is a fan-out (fan-in) trunk whose two legs are held apart on
    distinct bands by ``exit-thirds`` / ``entry-thirds`` — they run parallel on
    one face and so never meet at a single contact point, but they belong to
    one node and read as a fan, not as one merged line. ``None`` contacts (a
    floated edge) are never a same-face trunk."""
    if ea is None or eb is None:
        return False
    for n in sorted(shared):
        if ea.source == n and eb.source == n and None not in ea.exit and None not in eb.exit:
            fa, fb = contact_faces(*ea.exit), contact_faces(*eb.exit)
            if fa & fb:
                return True
        if ea.target == n and eb.target == n and None not in ea.entry and None not in eb.entry:
            fa, fb = contact_faces(*ea.entry), contact_faces(*eb.entry)
            if fa & fb:
                return True
    return False


def collinear_edge_findings(
    geo: DiagramGeometry,
    polys: dict[str, list[Point]] | None = None,
) -> list[tuple[str, str, str]]:
    """Return ``(edge_a, edge_b, kind)`` (ids sorted) for edges whose parallel
    legs (each at least ``COLLINEAR_MIN_LEN``) are under ``COLLINEAR_OFFSET``
    apart with overlapping extents or a gap of at most ``COLLINEAR_GAP`` along
    the line, so the two edges read as one (1.13.0 kinds):

    * ``end-to-end-merge`` — two edges sharing NO endpoint whose legs do not
      overlap but whose facing ends sit within ``COLLINEAR_GAP``: the two lines
      read as ONE continuous edge between unrelated nodes;
    * ``pass-through-illusion`` — an edge INTO a node and an edge OUT of it
      meeting at a shared point on one line, so the flow reads as passing
      straight through (pre-1.13.0 this was exempt as a "trunk junction");
    * ``collinear`` — any other pair (parallel legs side by side).

    The trunk-junction exemption now applies only when both edges LEAVE the
    shared node or both ENTER it (a fan-out / fan-in trunk). A gap a node icon
    visibly terminates stays exempt. One kind per pair (the most severe, in
    :data:`_COLLINEAR_KIND_RANK` order). Sorted."""
    if polys is None:
        polys = {e.id: pl for e in geo.edges if len(pl := edge_polyline(geo, e)) >= 2}
    by_id = {e.id: e for e in geo.edges}
    ends = {e.id: {e.source, e.target} for e in geo.edges}
    legs: list[tuple[str, str, float, float, float, Point, Point]] = []
    for eid, poly in polys.items():
        for p, q in zip(poly, poly[1:], strict=False):
            ax = leg_axis(p, q)
            if ax == "H" and abs(q[0] - p[0]) >= COLLINEAR_MIN_LEN:
                lo, hi = sorted((p[0], q[0]))
                legs.append((eid, "H", p[1], lo, hi, p, q))
            elif ax == "V" and abs(q[1] - p[1]) >= COLLINEAR_MIN_LEN:
                lo, hi = sorted((p[1], q[1]))
                legs.append((eid, "V", p[0], lo, hi, p, q))
    found: dict[tuple[str, str], str] = {}
    for i, a in enumerate(legs):
        for b in legs[i + 1 :]:
            if a[0] == b[0] or a[1] != b[1]:
                continue
            if abs(a[2] - b[2]) >= COLLINEAR_OFFSET:
                continue
            gap = max(a[3], b[3]) - min(a[4], b[4])  # > 0 gap, <= 0 overlap
            if gap > COLLINEAR_GAP:
                continue
            kind = "collinear"
            shared = ends[a[0]] & ends[b[0]]
            if shared:
                ea, eb = by_id.get(a[0]), by_id.get(b[0])
                # A fan-out (both LEAVE the shared node) or fan-in (both ENTER
                # it) trunk of one node.
                trunk = (
                    ea is not None
                    and eb is not None
                    and any(
                        (ea.source == n and eb.source == n) or (ea.target == n and eb.target == n)
                        for n in sorted(shared)
                    )
                )
                pts_a, pts_b = {a[5], a[6]}, {b[5], b[6]}
                meet = any(
                    abs(pa[0] - pb[0]) < AXIS_EPS and abs(pa[1] - pb[1]) < AXIS_EPS
                    for pa in pts_a
                    for pb in pts_b
                )
                if trunk and (meet or _same_face_trunk(ea, eb, shared)):
                    # 1.13.0 phase 3 (item 11, F16): a fan-out / fan-in trunk is
                    # exempt EVEN when its two legs never meet at a single point
                    # — ``exit-thirds`` / ``entry-thirds`` force distinct bands
                    # on one face, so same-source (same-target) parallel legs
                    # leaving (entering) that face can never share a contact.
                    # Pre-1.13.0 the exemption required a shared meeting point,
                    # so the 08 trunks (IGW fan-out, NAT fan-in, RDS fan-in,
                    # CloudFront origins) were flagged ``collinear``.
                    continue
                if meet:
                    kind = "pass-through-illusion"
            if gap > 0:
                # A node icon in the gap terminates both lines visibly (a chain
                # running straight through a node), so they do not read as one.
                mid = (a[2] + b[2]) / 2.0
                lo, hi = min(a[4], b[4]), max(a[3], b[3])
                g0, g1 = ((lo, mid), (hi, mid)) if a[1] == "H" else ((mid, lo), (mid, hi))
                if any(segment_crosses_box(g0, g1, nb, inset=0.0) for nb in geo.nodes.values()):
                    continue
                if not shared:
                    kind = "end-to-end-merge"
            elif not shared and -gap >= CROSS_SOURCE_OVERLAP_MIN:
                # 1.14.0 (RE-FB-003): legs of edges with a different source AND
                # a different target that physically share a stretch of one
                # line: the reader cannot tell which source feeds which target.
                kind = "cross-source-overlap"
            key = tuple(sorted((a[0], b[0])))
            prev = found.get(key)  # type: ignore[arg-type]
            if prev is None or _COLLINEAR_KIND_RANK[kind] < _COLLINEAR_KIND_RANK[prev]:
                found[key] = kind  # type: ignore[index]
    return [(k[0], k[1], v) for k, v in sorted(found.items())]


def collinear_edge_pairs(
    geo: DiagramGeometry,
    polys: dict[str, list[Point]] | None = None,
) -> set[tuple[str, str]]:
    """Return the ``(edge_a, edge_b)`` pairs (ids sorted) that read as one line
    (``scripts/canvas_metrics.py`` ``col``) — the set view of
    :func:`collinear_edge_findings`, whatever the kind."""
    return {(a, b) for a, b, _kind in collinear_edge_findings(geo, polys)}


def check_edge_crosses_own_label(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, node_id)`` for edges whose polyline crosses the caption
    of their OWN source or target (1.10.12 WS2, defect C1).

    :func:`check_edge_crosses_label` exempts an edge's endpoints, so the commonest
    caption strike of all went unreported: a bottom exit drops straight through
    the service name centred under its own icon (``lb-pr|imary``). The caption is
    measured at its real text width (:func:`node_caption_box`) and only when the
    node's label is known and non-empty, so a programmatic geometry without
    labels yields nothing. Same :func:`segment_crosses_box` predicate as every
    other routing check. Advisory (WARNING), reported by the linter as
    ``edge-crosses-label`` reason ``edge-crosses-own-label``."""
    out: list[tuple[str, str]] = []
    nodes = geo.nodes
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) < 2:
            continue
        for nid in dict.fromkeys((e.source, e.target)):
            label = geo.node_labels.get(nid, "")
            if nid not in nodes or not caption_lines(label):
                continue
            cap = caption_box(geo, nid) or node_caption_box(nodes[nid], label)
            if any(segment_crosses_box(p, q, cap) for p, q in zip(poly, poly[1:], strict=False)):
                out.append((e.id, nid))
    return sorted(set(out))


def check_pin_crosses_caption(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, node_id)`` for a hand-pinned edge (``kiroPin=1``)
    whose polyline crosses a node caption, its own endpoints' included.

    The caption is :func:`caption_box` (the node's real label style). A pin is
    kept verbatim by ``build_diagram(respect_pins=True)``, so no finishing pass
    can repair the strike; the author has to move it. Reported by the linter as
    ``edge-crosses-label`` reason ``pin-crosses-caption``. Sorted."""
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        if not e.pinned:
            continue
        poly = edge_polyline(geo, e)
        if len(poly) < 2:
            continue
        for nid in geo.nodes:
            if not caption_lines(geo.node_labels.get(nid, "")):
                continue
            cap = caption_box(geo, nid)
            if cap is not None and any(
                segment_crosses_box(p, q, cap) for p, q in zip(poly, poly[1:], strict=False)
            ):
                out.append((e.id, nid))
    return sorted(set(out))


#: FB-HM-12: a fan-out / fan-in trunk is exempt from ``collinear`` only while its
#: parallel legs run together for a short stretch. Longer than this (px) the two
#: sources read as one line (``fan-trunk-long``).
FAN_TRUNK_MAX_RUN = 6 * GRID


def fan_trunk_long_runs(
    geo: DiagramGeometry,
    polys: dict[str, list[Point]] | None = None,
) -> list[tuple[str, str, float]]:
    """Return ``(edge_a, edge_b, run_px)`` (ids sorted) for same-node trunk pairs
    that :func:`collinear_edge_findings` exempts but whose parallel legs lie
    side by side (under ``COLLINEAR_OFFSET`` apart) for more than
    :data:`FAN_TRUNK_MAX_RUN` (FB-HM-12).

    Two sources entering one face of a shared target 14px apart over most of the
    canvas pass the same-face trunk exemption yet read as one line, the problem
    ``cross-source-overlap`` names for unrelated edges. Lint-only: the engine's
    repair passes read :func:`collinear_edge_findings`, which is unchanged."""
    if polys is None:
        polys = {e.id: pl for e in geo.edges if len(pl := edge_polyline(geo, e)) >= 2}
    by_id = {e.id: e for e in geo.edges}
    legs: list[tuple[str, str, float, float, float, Point, Point]] = []
    for eid, poly in polys.items():
        for p, q in zip(poly, poly[1:], strict=False):
            ax = leg_axis(p, q)
            if ax == "H" and abs(q[0] - p[0]) >= COLLINEAR_MIN_LEN:
                legs.append((eid, "H", p[1], min(p[0], q[0]), max(p[0], q[0]), p, q))
            elif ax == "V" and abs(q[1] - p[1]) >= COLLINEAR_MIN_LEN:
                legs.append((eid, "V", p[0], min(p[1], q[1]), max(p[1], q[1]), p, q))
    found: dict[tuple[str, str], float] = {}
    for i, a in enumerate(legs):
        for b in legs[i + 1 :]:
            if a[0] == b[0] or a[1] != b[1] or abs(a[2] - b[2]) >= COLLINEAR_OFFSET:
                continue
            run = min(a[4], b[4]) - max(a[3], b[3])
            if run <= FAN_TRUNK_MAX_RUN:
                continue
            if any(
                abs(pa[0] - pb[0]) < AXIS_EPS and abs(pa[1] - pb[1]) < AXIS_EPS
                for pa in (a[5], a[6])
                for pb in (b[5], b[6])
            ):
                continue  # the legs join at one point: the shared stub into the node
            ea, eb = by_id.get(a[0]), by_id.get(b[0])
            if ea is None or eb is None:
                continue
            shared = {ea.source, ea.target} & {eb.source, eb.target}
            same_end = any(
                (ea.source == n and eb.source == n) or (ea.target == n and eb.target == n)
                for n in sorted(shared)
            )
            if not same_end:
                continue  # an unrelated pair is collinear_edge_findings' business
            lo, hi = sorted((a[0], b[0]))
            found[(lo, hi)] = max(found.get((lo, hi), 0.0), run)
    return [(k[0], k[1], v) for k, v in sorted(found.items())]
