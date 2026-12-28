"""Geometry: markers (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from rule_engine import text_metrics as _tm
from rule_engine.diagram_layout import COL_STEP
from rule_engine.geometry.captions import (
    container_caption_geom,
    group_caption_band,
    node_caption_box,
)
from rule_engine.geometry.model import (
    CAPTION_LINE_H,
    GRID,
    Box,
    DiagramGeometry,
    EdgeGeom,
    _box_inside,
)
from rule_engine.geometry.orthogonal import AXIS_EPS, Point

# --------------------------------------------------------------------------- #
# Edge hygiene — flow-marker de-collision, port distribution, parallel trunks
# (1.10.5, Feature A). Pure geometry, deterministic, idempotent.
# --------------------------------------------------------------------------- #

#: Minimum on-canvas separation (px) between two edge flow-marker labels before
#: they read as merged. A numbered marker is a ~12px glyph; two anchored closer
#: than this overprint (the GCP ``4``/``6`` merge, OCI ``3``/``5`` and ``6``/``7``
#: overlaps). Named so the threshold is declared once and shared by the
#: de-collision pass and the ``marker-collision`` lint check (1.10.5 A1/B1).
MARKER_MIN_SEP = 24.0


#: Minimum on-canvas clearance (px) between a flow-marker anchor and a segment of
#: a *different* edge (1.10.7 D37). Closer than this and that edge's line strikes
#: the number (the quick summary's ``9`` run printed straight through ``8``).
#: One grid step — about half of one 12px glyph — not :data:`MARKER_MIN_SEP`,
#: which is a marker-to-marker distance covering two glyphs. The comparison is
#: strict (``d < clearance``): the sanctioned one-grid-step parallel corridor
#: puts a neighbour's line exactly 10px from a marker, and must not be flagged.
MARKER_EDGE_CLEARANCE = float(GRID)


#: Radius (px) of a rendered numbered flow-marker badge: a one- or two-digit
#: 12px label on its background (1.13.0).
MARKER_BADGE_RADIUS = 10.0


#: Minimum clearance (px) between a flow-marker anchor and a container / group
#: border (1.13.0): the badge radius plus a 6px margin, so the badge does not
#: touch the frame. One grid step (the pre-1.13.0 value) left a badge drawn
#: over the border it was "clear" of. Strict comparison (``d < clearance``).
MARKER_BORDER_CLEARANCE = MARKER_BADGE_RADIUS + 6.0


#: The fixed step (as an along-edge fraction of the signed ``[-1, 1]`` label
#: position) by which a colliding marker is nudged along its edge. One nudge
#: moves a marker ~⅒ of the route toward one end; small enough not to slide the
#: label off a short leg, large enough that one step clears a 24px overprint on
#: any route longer than ~240px. Deterministic and bounded so the pass is
#: idempotent (a separated pair is left untouched). (1.10.5 A1)
MARKER_NUDGE_STEP = 0.2


#: The extra grid step by which two co-linear parallel trunk runs are separated
#: so they do not draw as one line (1.10.5 A3). One :data:`GRID` step is the
#: minimum offset diagram-standards already mandates for parallel corridors.
PARALLEL_TRUNK_OFFSET = GRID


#: Routed-polyline length (px) above which an unpinned flow-marker is anchored
#: NEAR ITS SOURCE instead of at the geometric midpoint (ITEM C, audit E-08).
#: A long edge's midpoint can land far from both endpoints — in dead space, on a
#: container border, or on an unrelated caption — so a long run reads more
#: clearly with its step number close to where the flow leaves. 2.5 x
#: :data:`COL_STEP` is the same long-run threshold the detour / tier-skip rules
#: use; a short edge keeps the midpoint, so no short-edge golden shifts.
LONG_EDGE_MARKER_LEN = 2.5 * COL_STEP


#: The arc-length offset (px) from the source at which a long unpinned marker is
#: anchored: ~1.2 columns down the run, capped at half the route so the marker
#: never passes the midpoint (which would defeat the "near the source" intent on
#: a route only a little over the long threshold). Deterministic and pure.
LONG_EDGE_MARKER_OFFSET = 1.2 * COL_STEP


#: Detour coefficient: an edge whose routed (Manhattan) length exceeds the
#: straight Manhattan distance between its contacts by more than this factor is
#: a "detour hook" — it loops out and back instead of going where it is going
#: (1.10.5 B3). 2.5 clears the legitimate one-stair dog-leg every orthogonal
#: route needs while catching a genuine hook.
DETOUR_HOOK_COEFF = 2.5


def _edge_contacts(geo: DiagramGeometry, e: EdgeGeom) -> tuple[Point, Point] | None:
    """Return ``(exit_abs, entry_abs)`` for an edge, or ``None`` when unresolved."""
    src, tgt = geo.nodes.get(e.source), geo.nodes.get(e.target)
    if src is None or tgt is None:
        return None
    exit_pt, entry_pt = e.exit_point(src), e.entry_point(tgt)
    if exit_pt is None or entry_pt is None:
        return None
    return (exit_pt, entry_pt)


def marker_anchor(poly: Sequence[Point], label_pos: float | None) -> Point | None:
    """Return the on-canvas point where an edge label renders.

    draw.io places an edge label at a signed arc-length fraction ``label_pos`` of
    the full polyline: ``0`` the geometric midpoint, ``-1`` the source end, ``+1``
    the target end. This walks the polyline to the point at normalized arc-length
    ``t = (label_pos + 1) / 2`` — the same point the reader sees the number at.
    Returns ``None`` for a degenerate (zero-length) route.

    1.13.0 (lint == render): an **unpinned** marker (``label_pos is None``)
    resolves to the **midpoint**, exactly where draw.io draws an edge label whose
    ``mxGeometry`` carries no ``x``. The ITEM C near-source anchor for a long
    route is no longer implied here: the builder writes it into the file
    (:func:`near_source_label_pos`, applied by
    ``orthogonalise.pin_long_marker_anchors_text``), so the position lint
    judges is the position the file says.
    """
    pts = [(p[0], p[1]) for p in poly]
    if len(pts) < 2:
        return None
    seg_len = [abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(pts, pts[1:], strict=False)]
    total = sum(seg_len)
    if total <= 0:
        return pts[0]
    t = ((label_pos if label_pos is not None else 0.0) + 1.0) / 2.0
    t = min(1.0, max(0.0, t))
    target = t * total
    run = 0.0
    for (a, b), ln in zip(zip(pts, pts[1:], strict=False), seg_len, strict=False):
        if ln == 0:
            continue  # a duplicated point carries no arc length; walk past it
        if run + ln >= target:
            frac = (target - run) / ln
            return (a[0] + (b[0] - a[0]) * frac, a[1] + (b[1] - a[1]) * frac)
        run += ln
    return pts[-1]


def _marker_edges(geo: DiagramGeometry) -> list[EdgeGeom]:
    """Return edges carrying a numeric flow-marker label, in stable id order."""
    return sorted(
        (e for e in geo.edges if e.label.strip().isdigit()),
        key=lambda e: e.id,
    )


def marker_anchors(geo: DiagramGeometry) -> dict[str, Point]:
    """Return ``{edge_id: anchor_point}`` for every numeric-marker edge."""
    out: dict[str, Point] = {}
    for e in _marker_edges(geo):
        contacts = _edge_contacts(geo, e)
        if contacts is None:
            continue
        poly = [contacts[0]] + [(p[0], p[1]) for p in e.points] + [contacts[1]]
        anchor = marker_anchor(poly, e.label_pos)
        if anchor is not None:
            out[e.id] = anchor
    return out


def _text_label_edges(geo: DiagramGeometry) -> list[EdgeGeom]:
    """Edges carrying a NON-numeric, non-empty text label (1.13.0 phase 3 item
    17), in stable id order. A numeric flow-marker is handled by
    :func:`_marker_edges`; this is its text sibling (a ``peering`` leg label, a
    descriptive edge label)."""
    return sorted(
        (e for e in geo.edges if e.label.strip() and not e.label.strip().isdigit()),
        key=lambda e: e.id,
    )


def text_label_boxes(geo: DiagramGeometry) -> dict[str, Box]:
    """Return ``{edge_id: label Box}`` for every text-labelled edge (1.13.0
    phase 3 item 17).

    draw.io draws an edge's text label as a box CENTRED on the label anchor
    (the leg midpoint for an unpinned label, :func:`marker_anchor`); its width
    is the text estimate (:func:`_tm.caption_text_width` at 7.0px/char) and its
    height one caption line. Used by :func:`check_text_label_on_container_border`
    (a text label riding a container frame — F3's ``peering`` leg on the account
    border) with a rectangle-vs-line test, the text sibling of the numeric
    :func:`check_marker_on_container_border`."""
    out: dict[str, Box] = {}
    for e in _text_label_edges(geo):
        contacts = _edge_contacts(geo, e)
        if contacts is None:
            continue
        poly = [contacts[0]] + [(p[0], p[1]) for p in e.points] + [contacts[1]]
        anchor = marker_anchor(poly, e.label_pos)
        if anchor is None:
            continue
        w = max(_tm.caption_text_width(e.label.strip(), font_px=e.font_px), float(GRID))
        h = _tm.scaled(CAPTION_LINE_H, e.font_px)
        out[e.id] = Box(e.id, anchor[0] - w / 2.0, anchor[1] - h / 2.0, w, h)
    return out


def _all_caption_boxes(geo: DiagramGeometry) -> list[tuple[str, Box]]:
    """``(container_or_group_id, caption box)`` for every Boundary container
    (``<id>``) and every decorative group (``group:<id>``), in sorted id order."""
    out: list[tuple[str, Box]] = []
    for cid in sorted(geo.containers):
        cap, _ext = container_caption_geom(
            geo.container_labels.get(cid, ""), geo.container_styles.get(cid), geo.containers[cid]
        )
        out.append((cid, cap))
    for gid in sorted(geo.group_boxes):
        cap, _ext = container_caption_geom(
            geo.group_labels.get(gid, ""),
            geo.group_styles.get(gid),
            geo.group_boxes[gid],
            group_caption_band(gid),
        )
        out.append((f"group:{gid}", cap))
    return out


def _boxes_overlap(a: Box, b: Box) -> bool:
    return (
        a.x < b.right - AXIS_EPS
        and b.x < a.right - AXIS_EPS
        and a.y < b.bottom - AXIS_EPS
        and b.y < a.bottom - AXIS_EPS
    )


def check_text_label_on_container_caption(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, container_or_group_id)`` for a NON-numeric text edge
    label (``read-only``, ``peering``) whose centred text box
    (:func:`text_label_boxes`) overlaps a Boundary container's or a
    ``flowgroup-*`` / ``bandgroup-*`` box's caption (PR-D 1b-D, 1.26.0). The
    text sibling of :func:`check_marker_on_container_caption`, which judges
    numeric markers only. Lint-only; a group is reported as ``group:<id>``."""
    caps = _all_caption_boxes(geo)
    out: list[tuple[str, str]] = []
    for eid, b in sorted(text_label_boxes(geo).items()):
        for cid, cap in caps:
            if _boxes_overlap(b, cap):
                out.append((eid, cid))
    return sorted(set(out))


#: Slide step for a text label: finer than a marker's, since a text box is
#: several grid steps wide and a coarse step jumps past the one clear spot.
TEXT_LABEL_NUDGE_STEP = 0.05


def _slide_text_labels_off_captions(
    geo: DiagramGeometry, step: float = TEXT_LABEL_NUDGE_STEP
) -> dict[str, float]:
    """``{edge_id: new_label_pos}`` for text labels sitting on a caption.

    Like marker phase 4 for numbers: a label whose text box overlaps a container
    or group caption slides along its own edge, nearest first (toward the source
    before the target), to the first position whose box clears every caption and
    every node footprint. A label already clear is never moved, so a diagram
    without such a label returns ``{}``."""
    labels = text_label_boxes(geo)
    if not labels:
        return {}
    caps = [c for _cid, c in _all_caption_boxes(geo)]
    if not any(_boxes_overlap(b, c) for b in labels.values() for c in caps):
        return {}
    obstacles: list[Box] = []
    for nid in sorted(geo.nodes):
        box = geo.nodes[nid]
        obstacles.append(box)
        obstacles.append(node_caption_box(box, geo.node_labels.get(nid, "")))
    edges = {e.id: e for e in _text_label_edges(geo)}
    border_hits = set(check_text_label_on_container_border(geo))
    out: dict[str, float] = {}
    for eid in sorted(labels):
        b = labels[eid]
        if not any(_boxes_overlap(b, c) for c in caps):
            continue
        e = edges[eid]
        contacts = _edge_contacts(geo, e)
        if contacts is None:
            continue
        poly = [contacts[0]] + [(p[0], p[1]) for p in e.points] + [contacts[1]]
        start = e.label_pos if e.label_pos is not None else 0.0
        borders = {f for f in border_hits if f[0] == eid}
        tried: set[float] = set()
        for k in range(1, int(2 * _MARKER_SLIDE_LIMIT / step) + 2):
            done = False
            for sgn in (-1.0, 1.0):
                cpos = round(start + sgn * k * step, 6)
                if abs(cpos) > _MARKER_SLIDE_LIMIT + 1e-9 or cpos in tried:
                    continue
                tried.add(cpos)
                anchor = marker_anchor(poly, cpos)
                if anchor is None:
                    continue
                cand = Box(eid, anchor[0] - b.w / 2.0, anchor[1] - b.h / 2.0, b.w, b.h)
                if any(_boxes_overlap(cand, o) for o in caps + obstacles):
                    continue
                moved = replace(
                    geo,
                    edges=[replace(o, label_pos=cpos) if o.id == eid else o for o in geo.edges],
                )
                if {
                    f for f in check_text_label_on_container_border(moved) if f[0] == eid
                } - borders:
                    continue  # never slide a label onto a container border
                out[eid] = round(cpos, 4)
                done = True
                break
            if done:
                break
    return out


def check_text_label_on_container_border(
    geo: DiagramGeometry, clearance: float = MARKER_BORDER_CLEARANCE
) -> list[tuple[str, str]]:
    """Return ``(edge_id, "<container>.<side>")`` for a NON-numeric text edge
    label drawn on a Boundary container border (1.13.0 phase 3 item 17, F3).

    The text sibling of :func:`check_marker_on_container_border` (which covers
    numeric flow-markers only): a descriptive or ``peering`` leg label whose
    centred text box (:func:`text_label_boxes`) comes within ``clearance`` of a
    container's left / right / top / bottom border — and overlaps that border's
    extent along its axis — overprints the account / VPC frame (08's ``peering``
    leg label printed exactly on the account border). A rectangle-vs-line test:
    a vertical border (left / right) is judged only when the box's y-span meets
    the border's y-extent, a horizontal one only within its x-extent. Every
    container is checked; sorted and de-duplicated. Lint-only — reported under
    the same ``marker-on-container-border`` rule as the numeric case."""
    tol = clearance - AXIS_EPS
    out: list[tuple[str, str]] = []
    boxes = text_label_boxes(geo)
    edge_by_id = {e.id: e for e in geo.edges}

    def _crosses_container(eid: str, cid: str) -> bool:
        """True when the edge legitimately enters/leaves container ``cid`` — one
        of its endpoints is that container itself, or a node drawn inside it. A
        label near the face the edge crosses by design (a peering leg exiting the
        VPC bottom border) is expected, not a ride, so that container is exempt;
        only an UNRELATED border (F3's `peering` label along the account frame it
        never touches) is flagged."""
        e = edge_by_id.get(eid)
        if e is None:
            return False
        c = geo.containers.get(cid)
        for end in (e.source, e.target):
            if end == cid:
                return True
            nb = geo.nodes.get(end)
            if nb is not None and c is not None and _box_inside(nb, c):
                return True
        return False

    for eid in sorted(boxes):
        b = boxes[eid]
        for cid in sorted(geo.containers):
            if _crosses_container(eid, cid):
                continue
            c = geo.containers[cid]
            # vertical borders: judged over the box's y-span
            if b.bottom >= c.y - clearance and b.y <= c.bottom + clearance:
                if min(abs(b.x - c.x), abs(b.right - c.x)) < tol or (
                    b.x - tol <= c.x <= b.right + tol
                ):
                    out.append((eid, f"{cid}.left"))
                elif min(abs(b.x - c.right), abs(b.right - c.right)) < tol or (
                    b.x - tol <= c.right <= b.right + tol
                ):
                    out.append((eid, f"{cid}.right"))
            # horizontal borders: judged over the box's x-span
            if b.right >= c.x - clearance and b.x <= c.right + clearance:
                if min(abs(b.y - c.y), abs(b.bottom - c.y)) < tol or (
                    b.y - tol <= c.y <= b.bottom + tol
                ):
                    out.append((eid, f"{cid}.top"))
                elif min(abs(b.y - c.bottom), abs(b.bottom - c.bottom)) < tol or (
                    b.y - tol <= c.bottom <= b.bottom + tol
                ):
                    out.append((eid, f"{cid}.bottom"))
    return sorted(set(out))


def check_marker_collision(
    geo: DiagramGeometry, min_sep: float = MARKER_MIN_SEP
) -> list[tuple[str, str]]:
    """Return ``(edge_a, edge_b)`` id pairs whose flow-markers render < ``min_sep`` apart.

    The anchor is each marker's rendered point (:func:`marker_anchor`); two whose
    Euclidean distance is below :data:`MARKER_MIN_SEP` overprint and read as one
    number (1.10.5 B1). Pairs are sorted within and across for a deterministic,
    de-duplicated list.
    """
    anchors = marker_anchors(geo)
    ids = sorted(anchors)
    out: list[tuple[str, str]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            (ax, ay), (bx, by) = anchors[ids[i]], anchors[ids[j]]
            if ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 < min_sep - AXIS_EPS:
                out.append((ids[i], ids[j]))
    return sorted(set(out))


def check_marker_label_collision(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, node_id)`` for flow-markers drawn on a node caption.

    A numbered marker whose rendered anchor (:func:`marker_anchors`) falls
    inside a node's caption rectangle (:func:`node_caption_box`, inclusive with
    :data:`AXIS_EPS` tolerance) overprints the service name: the reader sees
    "4" printed across "alerts" (1.10.7). Every node is checked, endpoints
    included — a marker on its own target's caption is as unreadable. Lint-only;
    not part of :func:`rule_violations`."""
    out: list[tuple[str, str]] = []
    for eid, (px, py) in sorted(marker_anchors(geo).items()):
        for nid in sorted(geo.nodes):
            cap = node_caption_box(geo.nodes[nid], geo.node_labels.get(nid, ""))
            if (
                cap.x - AXIS_EPS <= px <= cap.right + AXIS_EPS
                and cap.y - AXIS_EPS <= py <= cap.bottom + AXIS_EPS
            ):
                out.append((eid, nid))
    return out


def check_marker_icon_collision(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, node_id)`` for flow-markers drawn on a node ICON.

    The icon-box companion of :func:`check_marker_label_collision` (1.10.12
    WS7): a marker whose rendered anchor falls inside a node's icon box
    (inclusive, :data:`AXIS_EPS` tolerance) prints the step number over the
    glyph. The caption check never saw it, because a caption rectangle starts
    below the icon. Every node is checked, endpoints included. Lint-only."""
    out: list[tuple[str, str]] = []
    for eid, (px, py) in sorted(marker_anchors(geo).items()):
        for nid in sorted(geo.nodes):
            b = geo.nodes[nid]
            if (
                b.x - AXIS_EPS <= px <= b.right + AXIS_EPS
                and b.y - AXIS_EPS <= py <= b.bottom + AXIS_EPS
            ):
                out.append((eid, nid))
    return out


def _markers_on_borders(
    geo: DiagramGeometry, boxes: Mapping[str, Box], clearance: float
) -> list[tuple[str, str]]:
    """``(edge_id, "<box>.<side>")`` for every marker anchor strictly closer
    than ``clearance`` to a border of one of ``boxes`` (within its extent)."""
    out: list[tuple[str, str]] = []
    tol = clearance - AXIS_EPS
    for eid, (px, py) in sorted(marker_anchors(geo).items()):
        for cid in sorted(boxes):
            c = boxes[cid]
            if c.y - clearance <= py <= c.bottom + clearance:
                if abs(px - c.x) < tol:
                    out.append((eid, f"{cid}.left"))
                elif abs(px - c.right) < tol:
                    out.append((eid, f"{cid}.right"))
            if c.x - clearance <= px <= c.right + clearance:
                if abs(py - c.y) < tol:
                    out.append((eid, f"{cid}.top"))
                elif abs(py - c.bottom) < tol:
                    out.append((eid, f"{cid}.bottom"))
    return sorted(set(out))


def check_marker_on_group_border(
    geo: DiagramGeometry, clearance: float = MARKER_BORDER_CLEARANCE
) -> list[tuple[str, str]]:
    """Return ``(edge_id, "<group>.<side>")`` for flow-markers drawn on the
    frame of a decorative ``flowgroup-*`` / ``bandgroup-*`` box (1.13.0) —
    the group sibling of :func:`check_marker_on_container_border`, same
    :data:`MARKER_BORDER_CLEARANCE`. Lint-only (``marker-on-group-border``)."""
    return _markers_on_borders(geo, geo.group_boxes, clearance)


def check_marker_on_container_border(
    geo: DiagramGeometry, clearance: float = MARKER_BORDER_CLEARANCE
) -> list[tuple[str, str]]:
    """Return ``(edge_id, "<container>.<side>")`` for flow-markers drawn on a
    Boundary container border.

    The container-border sibling of :func:`check_marker_label_collision` (on a
    node caption) and :func:`check_marker_icon_collision` (on a node icon): a
    numbered flow-marker whose rendered anchor (:func:`marker_anchors`) lies
    within one grid step (``clearance`` = :data:`MARKER_EDGE_CLEARANCE`, with
    :data:`AXIS_EPS` tolerance) of a Boundary container's left / right / top /
    bottom border — and within that border's extent along the border axis —
    overprints the box edge, so the reader sees the step number smeared along the
    account / VPC frame rather than on its edge. This is the defect the 01 /
    01b review surfaced: marker "9" rendered on the SEP account box border.

    Modelled on :func:`check_edge_on_container_border` (which flags a long edge
    *leg* that rides a border); here the anchor *point* is what sits on the
    border. A vertical border (left / right) is judged only when the anchor's y
    lies within the border's y-extent; a horizontal border (top / bottom) only
    when the anchor's x lies within its x-extent, so a marker beside — but off
    the end of — a border is not flagged. Every container is checked; sorted and
    de-duplicated. Lint-only — **not** part of :func:`rule_violations` (the
    solver oracle)."""
    # A vertical border (left / right) is judged only when the anchor's y lies
    # within its y-extent, a horizontal one only within its x-extent.
    return _markers_on_borders(geo, geo.containers, clearance)


def check_marker_on_container_caption(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, container_id)`` for flow-markers drawn on a Boundary
    container's caption text (1.13.0 phase 3 item 16).

    The caption sibling of :func:`check_marker_on_container_border` (on a box
    border), :func:`check_marker_label_collision` (on a node caption) and
    :func:`check_marker_icon_collision` (on a node glyph): a numbered marker
    whose rendered anchor (:func:`marker_anchors`) falls inside a container's
    left-aligned caption band — as wide as the caption TEXT
    (:func:`container_caption_geom`), inclusive with :data:`AXIS_EPS` — prints
    the step number across the account / VPC / subnet name (10's marker 4 on
    the "private-app 1a" caption, marker 9 on the Atlas peer caption). Every
    container is checked. Lint-only — **not** part of :func:`rule_violations`
    (the solver oracle), like the other ``marker-*`` rules."""
    out: list[tuple[str, str]] = []
    for eid, (px, py) in sorted(marker_anchors(geo).items()):
        for cid in sorted(geo.containers):
            c = geo.containers[cid]
            cap, _extent = container_caption_geom(
                geo.container_labels.get(cid, ""),
                geo.container_styles.get(cid),
                c,
            )
            if (
                cap.x - AXIS_EPS <= px <= cap.right + AXIS_EPS
                and cap.y - AXIS_EPS <= py <= cap.bottom + AXIS_EPS
            ):
                out.append((eid, cid))
    return sorted(set(out))


def _edge_polylines(geo: DiagramGeometry) -> dict[str, list[Point]]:
    """Return ``{edge_id: [exit, *waypoints, entry]}`` for every resolved edge.

    Labelled or not: any edge's line can strike another edge's marker."""
    out: dict[str, list[Point]] = {}
    for e in geo.edges:
        contacts = _edge_contacts(geo, e)
        if contacts is None:
            continue
        out[e.id] = [contacts[0]] + [(p[0], p[1]) for p in e.points] + [contacts[1]]
    return out


def _dist_point_segment(p: Point, a: Point, b: Point) -> float:
    """Euclidean distance from point ``p`` to the closed segment ``a``-``b``."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    cx, cy = ax + t * dx, ay + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def _dist_to_foreign_edges(
    p: Point, eid: str, polys: Mapping[str, Sequence[Point]]
) -> tuple[float, str | None]:
    """Return ``(distance, nearest_edge_id)`` from ``p`` to any edge other than ``eid``."""
    best, best_id = math.inf, None
    for oid in sorted(polys):
        if oid == eid:
            continue
        poly = polys[oid]
        for a, b in zip(poly, poly[1:], strict=False):
            d = _dist_point_segment(p, a, b)
            if d < best:
                best, best_id = d, oid
    return best, best_id


def check_marker_on_edge(
    geo: DiagramGeometry, clearance: float = MARKER_EDGE_CLEARANCE
) -> list[tuple[str, str]]:
    """Return ``(marker_edge_id, foreign_edge_id)`` for markers struck by another line.

    A numbered marker whose rendered anchor (:func:`marker_anchors`) lies closer
    than ``clearance`` (strict, with :data:`AXIS_EPS` tolerance) to any segment of
    a **different** edge reads as crossed out by that edge (1.10.7 D37). Sorted,
    de-duplicated; every foreign edge within range is reported, not only the
    nearest."""
    polys = _edge_polylines(geo)
    out: list[tuple[str, str]] = []
    for eid, p in sorted(marker_anchors(geo).items()):
        for oid in sorted(polys):
            if oid == eid:
                continue
            poly = polys[oid]
            if any(
                _dist_point_segment(p, a, b) < clearance - AXIS_EPS
                for a, b in zip(poly, poly[1:], strict=False)
            ):
                out.append((eid, oid))
    return sorted(set(out))


#: Largest ``|label_pos|`` the on-edge slide may choose: keeps a slid marker off
#: the arrowhead and the exit stub at either end of its own edge (1.10.7 D37).
_MARKER_SLIDE_LIMIT = 0.8


def near_source_label_pos(poly: Sequence[Point]) -> float | None:
    """The signed ``label_pos`` that anchors a marker NEAR ITS SOURCE, or None.

    ITEM C (audit E-08): a long route's midpoint can land far from both
    endpoints — in dead space, on a container border, or on an unrelated
    caption — so a route longer than :data:`LONG_EDGE_MARKER_LEN` reads more
    clearly with its step number ``min(0.5 * total, LONG_EDGE_MARKER_OFFSET)``
    down the run from the exit. Returns the signed fraction (``2 t - 1``) of
    that point, rounded to 6 decimals; ``None`` for a short or degenerate route
    (which keeps the midpoint). 1.13.0: the builder WRITES this value into the
    edge's ``mxGeometry x`` (``orthogonalise.pin_long_marker_anchors_text``)
    so draw.io renders the marker where lint judges it."""
    pts = [(p[0], p[1]) for p in poly]
    if len(pts) < 2:
        return None
    total = sum(abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(pts, pts[1:], strict=False))
    if total <= 0 or total <= LONG_EDGE_MARKER_LEN:
        return None
    target = min(0.5 * total, LONG_EDGE_MARKER_OFFSET)
    # signed position: t in [0,1] along the route maps to label_pos = 2*t - 1
    return round(2.0 * (target / total) - 1.0, 6)


def pin_long_marker_label_pos(geo: DiagramGeometry) -> dict[str, float]:
    """``{edge_id: near_source_label_pos}`` for every UNPINNED numeric marker on
    a long route (1.13.0). The builder writes these into the file before the
    marker de-collision pass, so the pass starts from the near-source anchor."""
    out: dict[str, float] = {}
    for e in _marker_edges(geo):
        if e.label_pos is not None:
            continue
        contacts = _edge_contacts(geo, e)
        if contacts is None:
            continue
        pos = near_source_label_pos(
            [contacts[0]] + [(p[0], p[1]) for p in e.points] + [contacts[1]]
        )
        if pos is not None:
            out[e.id] = pos
    return out


def with_long_markers_pinned(geo: DiagramGeometry) -> DiagramGeometry:
    """``geo`` with :func:`pin_long_marker_label_pos` applied — the marker
    positions the shared builder will write (1.13.0). Finishing passes judge
    markers on this view so they see where the number will be drawn."""
    pins = pin_long_marker_label_pos(geo)
    if not pins:
        return geo
    return replace(
        geo, edges=[replace(e, label_pos=pins[e.id]) if e.id in pins else e for e in geo.edges]
    )


def _default_label_pos(poly: Sequence[Point], label_pos: float | None) -> float:
    """Return the effective signed ``label_pos`` a marker renders at.

    An explicitly pinned marker keeps its value; an unpinned marker renders at
    the midpoint (``0.0``), which is what draw.io does with an edge label that
    carries no ``x`` (1.13.0: lint == render). Used to seed and to diff
    :func:`resolve_marker_collisions`."""
    if label_pos is not None:
        return float(label_pos)
    return 0.0


def _separate_colliding_markers(
    ids: list[str],
    pos: dict[str, float],
    anchor_of: Callable[[str], Point | None],
    min_sep: float,
    step: float,
) -> None:
    """Phase 1: slide colliding marker pairs apart, in place (extracted from :func:`resolve_marker_collisions`)."""
    # Bounded: at most ``step`` fits (2 / step) times end-to-end; double it as a
    # safety cap so a dense cluster still terminates deterministically.
    max_iter = int(4.0 / step) + 2
    for _ in range(max_iter):
        moved_any = False
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                a, b = ids[i], ids[j]
                pa, pb = anchor_of(a), anchor_of(b)
                if pa is None or pb is None:
                    continue
                dist = ((pa[0] - pb[0]) ** 2 + (pa[1] - pb[1]) ** 2) ** 0.5
                if dist >= min_sep - AXIS_EPS:
                    continue
                new_a = max(-1.0, min(1.0, pos[a] - step))
                new_b = max(-1.0, min(1.0, pos[b] + step))
                if new_a != pos[a] or new_b != pos[b]:
                    pos[a], pos[b] = new_a, new_b
                    moved_any = True
        if not moved_any:
            break


def _slide_off_foreign_edges(
    ids: list[str],
    pos: dict[str, float],
    anchor_of: Callable[[str], Point | None],
    polys: Mapping[str, Sequence[Point]],
    clearance: float,
    step: float,
    in_box: Callable[[Point], bool],
    clear_of_markers: Callable[[str, Point], bool],
    on_container_border: Callable[[Point], bool],
    on_container_caption: Callable[[Point], bool],
) -> None:
    """Phase 2: slide a marker off a foreign edge or a node box, in place (extracted from :func:`resolve_marker_collisions`)."""
    for eid in ids:
        here = anchor_of(eid)
        if here is None:
            continue
        # 1.10.12 (WS4): a marker printed on a node icon or caption slides too
        # (diagram-standards → Numbered Flow Legend: "slide the marker along
        # its edge clear of every caption"); a short drop under a two-line
        # (wrapped) caption otherwise keeps its number on the service name.
        if _dist_to_foreign_edges(here, eid, polys)[0] >= clearance - AXIS_EPS and not (
            clearance > 0 and in_box(here)
        ):
            continue
        start = pos[eid]
        for k in range(1, 5):
            chosen = None
            for sign in (-1.0, 1.0):
                cand = round(start + sign * k * step, 6)
                if abs(cand) > _MARKER_SLIDE_LIMIT + 1e-9:
                    continue
                pos[eid] = cand
                p = anchor_of(eid)
                pos[eid] = start
                if p is None:
                    continue
                if _dist_to_foreign_edges(p, eid, polys)[0] < clearance - AXIS_EPS:
                    continue
                if (
                    not clear_of_markers(eid, p)
                    or in_box(p)
                    or on_container_border(p)
                    or on_container_caption(p)
                ):
                    continue
                chosen = cand
                break
            if chosen is not None:
                pos[eid] = chosen
                break


def _slide_off_container_border(
    ids: list[str],
    pos: dict[str, float],
    anchor_of: Callable[[str], Point | None],
    polys: Mapping[str, Sequence[Point]],
    clearance: float,
    step: float,
    in_box: Callable[[Point], bool],
    clear_of_markers: Callable[[str, Point], bool],
    on_container_border: Callable[[Point], bool],
    on_container_caption: Callable[[Point], bool],
) -> None:
    """Phase 3: slide a marker off a container border, in place (extracted from :func:`resolve_marker_collisions`)."""
    # Phase 3 — slide a marker off a Boundary container BORDER (FEAT-002 /
    # backlog G30). A numbered marker whose anchor lands within one grid step of
    # an account / VPC / region frame prints the step number along the box edge
    # (the owner's 09 marker-25-on-the-Sandbox-mgmt-box finding). It slides along
    # its OWN edge, nearest candidate first (``pos ∓ k·step``, toward the source
    # before the target, ``|pos| ≤`` :data:`_MARKER_SLIDE_LIMIT`), accepting the
    # first spot that clears every container border AND every foreign segment,
    # other marker, node icon and caption. When none qualifies the marker stays
    # put and lint (``marker-on-container-border``) still reports it. Lint-only
    # rule, so this nudge is the engine's own remedy — never a hand coordinate.
    for eid in ids:
        here = anchor_of(eid)
        if here is None or not on_container_border(here):
            continue
        start = pos[eid]
        # 1.13.0: a marker on a leg routed exactly one grid step (the sanctioned
        # lane) beside a border is inside MARKER_BORDER_CLEARANCE along the
        # whole leg, so it must slide OFF the leg: search the full slide range,
        # nearest first, with the slide limit itself as the last stop either
        # way (the k-grid alone can step past it).
        # The pre-1.13.0 candidates (k = 1..4, in-limit only) come first and
        # unchanged, so a marker it placed keeps its place.
        tried: set = set()
        seq = [
            (k, sgn, round(start + sgn * k * step, 6)) for k in range(1, 5) for sgn in (-1.0, 1.0)
        ]
        seq = [(k, sgn, cpos) for k, sgn, cpos in seq if abs(cpos) <= _MARKER_SLIDE_LIMIT + 1e-9]
        for k in range(1, int(2 * _MARKER_SLIDE_LIMIT / step) + 2):
            for sgn in (-1.0, 1.0):
                cpos = round(start + sgn * k * step, 6)
                if abs(cpos) > _MARKER_SLIDE_LIMIT + 1e-9:
                    cpos = round(sgn * _MARKER_SLIDE_LIMIT, 6)
                    if (cpos - start) * sgn <= 0:
                        continue
                seq.append((k, sgn, cpos))
        for _k, _s, cand in seq:
            if cand in tried:
                continue
            tried.add(cand)
            pos[eid] = cand
            p = anchor_of(eid)
            pos[eid] = start
            if p is None or on_container_border(p) or on_container_caption(p):
                continue
            if _dist_to_foreign_edges(p, eid, polys)[0] < clearance - AXIS_EPS:
                continue
            if not clear_of_markers(eid, p) or in_box(p):
                continue
            pos[eid] = cand
            break


def _slide_off_container_caption(
    ids: list[str],
    pos: dict[str, float],
    anchor_of: Callable[[str], Point | None],
    polys: Mapping[str, Sequence[Point]],
    clearance: float,
    step: float,
    in_box: Callable[[Point], bool],
    clear_of_markers: Callable[[str, Point], bool],
    on_container_border: Callable[[Point], bool],
    on_container_caption: Callable[[Point], bool],
) -> None:
    """Phase 4: slide a marker off a container caption, in place (extracted from :func:`resolve_marker_collisions`)."""
    # Phase 4 — slide a marker off a Boundary container CAPTION (1.13.0 phase 3
    # item 16). A marker whose anchor lands inside an account / VPC / subnet
    # caption text box prints the step number across the name (10's marker 4 on
    # "private-app 1a", marker 9 on the Atlas peer caption). Same mechanics as
    # phase 3: slide along its own edge, nearest first, accepting the first spot
    # that clears every caption AND every border, foreign segment, marker and
    # node box. When none qualifies the marker stays put and
    # ``marker-on-container-caption`` reports it. Lint-only rule, so this is the
    # engine's own remedy.
    for eid in ids:
        here = anchor_of(eid)
        if here is None or not on_container_caption(here):
            continue
        start = pos[eid]
        tried4: set = set()
        for k in range(1, int(2 * _MARKER_SLIDE_LIMIT / step) + 2):
            placed = False
            for sgn in (-1.0, 1.0):
                cpos = round(start + sgn * k * step, 6)
                if abs(cpos) > _MARKER_SLIDE_LIMIT + 1e-9:
                    cpos = round(sgn * _MARKER_SLIDE_LIMIT, 6)
                    if (cpos - start) * sgn <= 0:
                        continue
                if cpos in tried4:
                    continue
                tried4.add(cpos)
                pos[eid] = cpos
                p = anchor_of(eid)
                pos[eid] = start
                if p is None or on_container_caption(p) or on_container_border(p):
                    continue
                if _dist_to_foreign_edges(p, eid, polys)[0] < clearance - AXIS_EPS:
                    continue
                if not clear_of_markers(eid, p) or in_box(p):
                    continue
                pos[eid] = cpos
                placed = True
                break
            if placed:
                break


def resolve_marker_collisions(
    geo: DiagramGeometry,
    min_sep: float = MARKER_MIN_SEP,
    step: float = MARKER_NUDGE_STEP,
    clearance: float = MARKER_EDGE_CLEARANCE,
    border_clearance: float = MARKER_BORDER_CLEARANCE,
) -> dict[str, float]:
    """Return ``{edge_id: new_label_pos}`` for markers that must move to separate.

    Phase 1 (marker vs marker, 1.10.5): for each colliding pair (in sorted id
    order), the lower-id edge's marker slides toward its **source** and the
    higher-id edge's toward its **target**, by :data:`MARKER_NUDGE_STEP` along
    the signed ``[-1, 1]`` position, clamped to that range. The pass repeats
    until no pair is within ``min_sep`` or a bounded iteration cap is reached,
    so a cluster of three separates too.

    Phase 2 (marker vs foreign edge, 1.10.7 D37): each marker whose anchor lies
    closer than ``clearance`` to a segment of a **different** edge is slid along
    its **own** edge, nearest candidate first (``pos ∓ k·step``, k = 1…4, toward
    the source before the target, ``|pos| ≤ 0.8``). A candidate is accepted only
    when it clears every foreign segment by ``clearance``, every other marker by
    ``min_sep``, and every node icon and caption. When none qualifies the marker
    stays put and lint (``marker-collision`` ``marker-on-edge-<id>``) reports it.

    Only edges that actually move appear in the result; re-running on an
    already-separated diagram returns ``{}`` (idempotent).
    """
    text_moves = _slide_text_labels_off_captions(geo)
    markers = _marker_edges(geo)
    if not markers:
        return text_moves
    by_id = {e.id: e for e in markers}
    contacts = {e.id: _edge_contacts(geo, e) for e in markers}

    def _poly_of(e: EdgeGeom) -> list[Point] | None:
        c = contacts[e.id]
        if c is None:
            return None
        return [c[0]] + [(p[0], p[1]) for p in e.points] + [c[1]]

    # ITEM C: an unpinned LONG edge seeds from its near-source default anchor, so
    # the de-collision passes (2 and 3) start from the SAME point the renderer
    # draws, not the midpoint. A pinned or short edge seeds from its own value.
    def _seed(e: EdgeGeom) -> float:
        poly = _poly_of(e)
        if poly is None:
            return e.label_pos if e.label_pos is not None else 0.0
        return _default_label_pos(poly, e.label_pos)

    pos: dict[str, float] = {e.id: _seed(e) for e in markers}
    base: dict[str, float] = dict(pos)

    def anchor_of(eid: str) -> Point | None:
        c = contacts[eid]
        if c is None:
            return None
        poly = [c[0]] + [(p[0], p[1]) for p in by_id[eid].points] + [c[1]]
        return marker_anchor(poly, pos[eid])

    ids = sorted(pos)
    _separate_colliding_markers(ids, pos, anchor_of, min_sep, step)

    # Phase 2 — slide a marker off a foreign edge's line (1.10.7 D37).
    polys = _edge_polylines(geo)
    boxes: list[Box] = []
    for nid in sorted(geo.nodes):
        box = geo.nodes[nid]
        boxes.append(box)
        boxes.append(node_caption_box(box, geo.node_labels.get(nid, "")))

    def in_box(p: Point) -> bool:
        return any(
            b.x - AXIS_EPS <= p[0] <= b.right + AXIS_EPS
            and b.y - AXIS_EPS <= p[1] <= b.bottom + AXIS_EPS
            for b in boxes
        )

    def clear_of_markers(eid: str, p: Point) -> bool:
        for oid in ids:
            if oid == eid:
                continue
            q = anchor_of(oid)
            if (
                q is not None
                and ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5 < min_sep - AXIS_EPS
            ):
                return False
        return True

    # 1.13.0 phase 3 item 16: container caption rectangles, so a marker is not
    # slid ONTO an account / VPC / subnet caption (the same box
    # :func:`check_marker_on_container_caption` flags). Precomputed once.
    caption_boxes: list[Box] = []
    for cid in sorted(geo.containers):
        c = geo.containers[cid]
        cap, _ext = container_caption_geom(
            geo.container_labels.get(cid, ""),
            geo.container_styles.get(cid),
            c,
        )
        caption_boxes.append(cap)

    def on_container_caption(p: Point) -> bool:
        """True when ``p`` falls inside a Boundary container's caption text box
        (the same box :func:`check_marker_on_container_caption` flags). A marker
        is never slid onto a container caption (1.13.0 phase 3 item 16)."""
        return any(
            b.x - AXIS_EPS <= p[0] <= b.right + AXIS_EPS
            and b.y - AXIS_EPS <= p[1] <= b.bottom + AXIS_EPS
            for b in caption_boxes
        )

    def on_container_border(p: Point) -> bool:
        """True when ``p`` lies within ``clearance`` of any Boundary container
        border (the same predicate :func:`check_marker_on_container_border`
        flags). Phase 3 (FEAT-002) slides a marker off such a border."""
        bc = border_clearance if clearance > 0 else 0.0
        if bc <= 0:
            return False
        tol = bc - AXIS_EPS
        px, py = p
        for boxes in (geo.containers, geo.group_boxes):
            for cid in sorted(boxes):
                c = boxes[cid]
                if c.y - bc <= py <= c.bottom + bc:
                    if abs(px - c.x) < tol or abs(px - c.right) < tol:
                        return True
                if c.x - bc <= px <= c.right + bc:
                    if abs(py - c.y) < tol or abs(py - c.bottom) < tol:
                        return True
        return False

    _slide_off_foreign_edges(
        ids,
        pos,
        anchor_of,
        polys,
        clearance,
        step,
        in_box,
        clear_of_markers,
        on_container_border,
        on_container_caption,
    )

    _slide_off_container_border(
        ids,
        pos,
        anchor_of,
        polys,
        clearance,
        step,
        in_box,
        clear_of_markers,
        on_container_border,
        on_container_caption,
    )

    _slide_off_container_caption(
        ids,
        pos,
        anchor_of,
        polys,
        clearance,
        step,
        in_box,
        clear_of_markers,
        on_container_border,
        on_container_caption,
    )

    moved = {eid: round(pos[eid], 4) for eid in by_id if abs(pos[eid] - base[eid]) > 1e-9}
    return {**text_moves, **moved}
