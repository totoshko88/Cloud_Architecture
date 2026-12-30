"""Geometry: containers (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from rule_engine import text_metrics as _tm
from rule_engine.constants import CROSS_CUTTING_CONTAINER_KINDS
from rule_engine.constants import NEUTRAL_CONTAINER_KINDS as _NEUTRAL_KINDS
from rule_engine.constants import ROOT_LAYER_ID as _ROOT_LAYER_ID
from rule_engine.diagram_layout import CONTAINER_PAD
from rule_engine.geometry.captions import (
    _DRAWIO_LABEL_SPACING,
    CONTAINER_LABEL_BAND,
    _style_value,
    caption_box,
    caption_lines,
    node_caption_box,
    node_footprint,
)
from rule_engine.geometry.model import (
    _SPILL_REACH,
    CAPTION_LINE_H,
    GRID,
    LABEL_BAND,
    Box,
    DiagramGeometry,
    _box_inside,
    _style_token,
)
from rule_engine.geometry.routes import content_bbox

# --------------------------------------------------------------------------- #
# Geometry-aware checks (pure; return the offending items, empty == clean)
# --------------------------------------------------------------------------- #


def check_grid_alignment(geo: DiagramGeometry, grid: int | None = None) -> list[str]:
    """Return ids of nodes whose absolute x or y is not a multiple of ``grid``.

    ``grid`` defaults to the geometry's own grid step (``geo.grid``, which
    ``build_geometry`` sets from ``page.grid_size``), so a page that declares a
    non-default ``gridSize`` is judged against its own grid rather than a
    hard-coded 10. Pass ``grid`` explicitly to override.

    Coordinates are compared after rounding to the nearest integer so that a
    value carrying float noise from accumulated coordinate math (e.g.
    ``219.9999999``) is judged against its intended integer origin rather than
    the raw float — the origins this engine emits are whole ``grid`` multiples,
    and a sub-pixel drift is not a real misalignment. (Node coordinates are
    always numeric here: :func:`~rule_engine.drawio_model.absolute_origin`
    coalesces a missing ``x``/``y`` to ``0.0`` before the box is built, so this
    never sees ``None``.)"""
    if grid is None:
        grid = geo.grid
    out = []
    for cid, b in geo.nodes.items():
        if (round(b.x) % grid) or (round(b.y) % grid):
            out.append(cid)
    return sorted(out)


def check_node_overlap(
    geo: DiagramGeometry, label_band: float = LABEL_BAND
) -> list[tuple[str, str]]:
    """Return id pairs whose node **footprints** overlap.

    The footprint is the icon box grown downward by ``label_band`` (the caption
    band), so two nodes whose icons clear each other but whose labels collide are
    still flagged — the defect a reader sees. Pass ``label_band=0`` for the
    legacy icon-only test."""
    boxes = [node_footprint(geo, nid, label_band) for nid in geo.nodes]
    out: list[tuple[str, str]] = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            if a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom:
                out.append(tuple(sorted((a.id, b.id))))  # type: ignore[arg-type]
    return sorted(set(out))


def check_caption_overlap(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return id pairs whose REAL footprints overlap only through a caption (1.13.0).

    A node's real footprint is its icon box united with its caption at the real
    text width (:func:`node_caption_box`, 7.0px/char). Two nodes 100px apart with
    25-char captions (SEP 10 IGW / NAT) clear each other's icon-width footprint
    (:func:`check_node_overlap`) while their names print over each other. A pair
    is reported when one node's caption intersects the other's caption or icon
    and the pair is not already an icon-footprint overlap. Nodes without a label
    have no caption. Sorted."""
    ids = sorted(geo.nodes)
    caps = {
        nid: caption_box(geo, nid) or node_caption_box(geo.nodes[nid], geo.node_labels.get(nid, ""))
        for nid in ids
        if caption_lines(geo.node_labels.get(nid, ""))
    }
    already = set(check_node_overlap(geo))
    out: list[tuple[str, str]] = []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            pair = (a, b)
            if pair in already:
                continue
            ca, cb = caps.get(a), caps.get(b)
            hit = False
            if ca is not None and (
                _boxes_intersect(ca, geo.nodes[b]) or (cb is not None and _boxes_intersect(ca, cb))
            ):
                hit = True
            if cb is not None and _boxes_intersect(cb, geo.nodes[a]):
                hit = True
            if hit:
                out.append(pair)
    return out


def check_caption_outside_container(geo: DiagramGeometry) -> list[tuple[str, str, float]]:
    """Return ``(node_id, container_id, overhang_px)`` for a node whose caption
    (real text width, :func:`node_caption_box`) runs past the LEFT or RIGHT border
    of the tightest container holding its icon (1.13.0, ``container-padding``
    reason ``caption-outside-container``). The icon is a member of the box but
    its name prints across the frame. Sorted by node id."""
    out: list[tuple[str, str, float]] = []
    boxes = list(geo.containers.values())
    for nid in sorted(geo.nodes):
        label = geo.node_labels.get(nid, "")
        if not caption_lines(label):
            continue
        icon = geo.nodes[nid]
        holders = [c for c in boxes if _box_inside(icon, c)]
        if not holders:
            continue
        c = min(holders, key=lambda b: (b.w * b.h, b.id))
        cap = caption_box(geo, nid) or node_caption_box(icon, label)
        over = max(c.x - cap.x, cap.right - c.right)
        if over > 0.5:
            out.append((nid, c.id, float(math.ceil(over))))
    return out


def check_container_padding(
    geo: DiagramGeometry,
    pad: int = GRID,
    label_band: float = LABEL_BAND,
    spill_exempt: Callable[[str], bool] | None = None,
) -> list[tuple[str, str, float]]:
    """Return ``(inner_id, container_id, min_pad)`` where a node **or a nested
    container** inside a container leaves less than ``pad`` on some side (or
    straddles the border).

    Two kinds of finding are produced, both against the same ``pad`` floor:

    * **node-in-container** — a node's **footprint** (icon + caption band) must
      clear its enclosing boundary by ``pad`` on all four sides, so a label that
      reaches the container border is caught even when the icon clears it.
    * **container-in-container** (v1.5.2) — a *nested* boundary must clear its
      **parent** boundary by ``pad`` on every side too. diagram-standards
      Container Padding requires "≥ 1 grid step ... between a nested container
      (for example a Network Boundary inside a Boundary) and its parent". The
      four sides are measured symmetrically against ``pad`` — the same convention
      the node-in-container loop uses — so the check agrees with what
      ``size_containers`` produces. Before v1.5.2 this loop only measured nodes,
      so a VPC box sharing an edge with its Account box (zero padding) was never
      evaluated — the exact defect this closes.

    In both cases the ``inside`` predicate uses ``<`` on the far edges so that a
    child sharing an edge *exactly* with its parent (``right == right``) is still
    treated as inside-with-zero-padding (a finding), not as "not inside".

    ``spill_exempt(node_id)`` (1.13.0, review E5) exempts a node from the
    vertical-spill test: a global/edge service or an ``external=1`` node sits
    above or below the account by design. Default: a node whose style carries
    ``external=1`` or ``scope=global``."""
    out: list[tuple[str, str, float]] = []
    if spill_exempt is None:

        def spill_exempt(nid: str) -> bool:
            st = geo.node_styles.get(nid, "")
            return _style_token(st, "external") == "1" or _style_token(st, "scope") == "global"

    # A node fully contained by SOME container is on its home turf; the spill
    # check below must not fire on it just because it also shares a band with a
    # neighbouring container a tier away. Precompute the set of "housed" nodes so
    # spill is reserved for genuinely orphaned nodes (in no container at all).
    housed: set = set()
    for ncid, _node in geo.nodes.items():
        n = node_footprint(geo, ncid, label_band)
        for c in geo.containers.values():
            if c.x <= n.x and c.y <= n.y and n.right <= c.right and n.bottom <= c.bottom:
                housed.add(ncid)
                break

    # --- node-in-container -------------------------------------------------- #
    for ncid, _node in geo.nodes.items():
        n = node_footprint(geo, ncid, label_band)
        for ccid, c in geo.containers.items():
            inside = c.x <= n.x and c.y <= n.y and n.right <= c.right and n.bottom <= c.bottom
            if not inside:
                # A node not fully inside is a finding when it *conflicts* with
                # the container border. Two conflict shapes are caught:
                #
                #  * **Straddle** — the boxes overlap on BOTH axes, so the node
                #    sits half in / half out (a corner or edge overlap).
                #  * **Spill** (v1.5.3) — the node's projection is fully contained
                #    in the container's band on ONE axis (it shares the
                #    container's column, or its row), yet it has slid just past
                #    the container's border on the other axis. This is a node
                #    that lines up with the container's contents but is drawn
                #    outside the box — the EC2-az-c / S3 defect in the
                #    inventory-driven AWS diagram, where a node in the VPC's
                #    x-band fell below the VPC's bottom edge. The pre-1.5.3 check
                #    required overlap on BOTH axes, so that node was neither
                #    "inside" nor "straddle" and slipped through as clean.
                #
                # Spill is deliberately narrow to avoid false positives:
                #   0. the node is ORPHANED — no container fully contains it. A
                #      node housed by some other container (a sibling AZ / the
                #      parent Account) legitimately shares a band with THIS one
                #      and must never be read as spilled out of it (an edge-tier
                #      node above the VPC, a second-AZ node below the first AZ).
                #   1. the node's band on the containment axis is FULLY within
                #      the container's band (``contained_x`` / ``contained_y``) —
                #      a mere partial overlap is not a spill; and
                #   2. the overflow past the border on the other axis is within
                #      one row/column step (``_SPILL_REACH``) — a node many steps
                #      away is unrelated, not spilled out of this one.
                # A node disjoint on BOTH axes (an external actor drawn to the
                # left of and above/below the boundary, e.g. the internet user)
                # is neither straddle nor spill and is correctly NOT flagged.
                overlaps_x = n.x < c.right and c.x < n.right
                overlaps_y = n.y < c.bottom and c.y < n.bottom
                if overlaps_x and overlaps_y:
                    out.append((ncid, ccid, 0.0))  # straddle
                elif ncid not in housed and not spill_exempt(ncid):
                    contained_x = c.x <= n.x and n.right <= c.right
                    # Only VERTICAL spill is flagged (a node in the container's
                    # x-band that slid past its top/bottom border). Horizontal
                    # spill is deliberately NOT flagged: an external actor
                    # (lane `actors`/`on-premises`) is drawn just to the LEFT of
                    # the boundary by design (diagram-standards: actors sit
                    # OUTSIDE the cloud boundaries), and geometry alone cannot
                    # tell that legitimate placement from a node that slid out
                    # the side. A row that does not fit the container's HEIGHT,
                    # by contrast, is unambiguously a spilled tier — the
                    # canonical EC2-az-c / S3 "fell below the VPC" defect.
                    vert_spill = contained_x and (
                        0 < n.y - c.bottom <= _SPILL_REACH or 0 < c.y - n.bottom <= _SPILL_REACH
                    )
                    if vert_spill:
                        out.append((ncid, ccid, 0.0))  # spill past top/bottom
                continue
            min_pad = min(n.x - c.x, n.y - c.y, c.right - n.right, c.bottom - n.bottom)
            if min_pad < pad:
                out.append((ncid, ccid, float(min_pad)))

    # --- container-in-container (nested boundaries) ------------------------- #
    # A child boundary must clear its parent by ``pad`` on every side. We pick,
    # for each container, the *smallest* enclosing container as its parent so a
    # triple nest (Account ⊃ VPC ⊃ AZ) is measured against the immediate parent,
    # not the grandparent. The four gaps are measured symmetrically against plain
    # ``pad`` — the same convention the node-in-container loop above uses (a
    # parent's top caption shares the child's top padding, exactly as it shares a
    # top-row node's padding), so the check agrees with what ``size_containers``
    # produces and does not demand a stricter top rule than nodes get.
    boxes = list(geo.containers.values())
    for child in boxes:
        parent = _tightest_enclosing(child, boxes)
        if parent is None:
            continue
        left = child.x - parent.x
        right = parent.right - child.right
        top = child.y - parent.y
        bottom = parent.bottom - child.bottom
        min_pad = min(left, right, top, bottom)
        if min_pad < pad:
            out.append((child.id, parent.id, float(min_pad)))

    return out


def _tightest_enclosing(child: Box, boxes: list[Box]) -> Box | None:
    """Return the smallest container that strictly encloses ``child``.

    "Encloses" allows a shared edge (``<=``), because a child sharing a border
    with a candidate parent is still that parent's child (with zero padding, a
    finding) — not a disjoint sibling. Among all enclosing candidates the one
    with the smallest area is the *immediate* parent, so a grandparent never
    masks the tighter parent for the padding measurement."""
    best: Box | None = None
    best_area = float("inf")
    for cand in boxes:
        if cand.id == child.id:
            continue
        encloses = (
            cand.x <= child.x
            and cand.y <= child.y
            and child.right <= cand.right
            and child.bottom <= cand.bottom
        )
        if not encloses:
            continue
        area = cand.w * cand.h
        # Skip a candidate identical in area (same box) to avoid ties on a
        # duplicate; strictly-larger-or-tighter wins.
        if area < best_area:
            best, best_area = cand, area
    return best


def check_container_overlap(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return id pairs of **sibling** containers whose boxes overlap.

    Two containers are siblings when neither fully contains the other; a proper
    nesting (Account ⊃ Region ⊃ AZ) is expected and never flagged. But two peer
    boundaries that partially overlap (e.g. a primary-VPC box bleeding into the
    passive-VPC box) put shared area under two labelled groups at once — a
    structural defect that makes a node ambiguous about which boundary it lives
    in. This is the container-level twin of :func:`check_node_overlap`."""

    def _contains(outer: Box, inner: Box) -> bool:
        return (
            outer.x <= inner.x
            and outer.y <= inner.y
            and inner.right <= outer.right
            and inner.bottom <= outer.bottom
        )

    boxes = list(geo.containers.values())
    # 1.22.0: a cross-cutting box (an Auto Scaling group spanning AZ boxes) is
    # declared with ``kind=auto_scaling_group`` and may overlap its siblings.
    cross = {
        cid
        for cid, st in geo.container_styles.items()
        if _style_tokens(st).get("kind") in CROSS_CUTTING_CONTAINER_KINDS
    }
    out: list[tuple[str, str]] = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            if _contains(a, b) or _contains(b, a):
                continue  # proper nesting, not a sibling overlap
            if a.id in cross or b.id in cross:
                continue
            if a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom:
                out.append(tuple(sorted((a.id, b.id))))  # type: ignore[arg-type]
    return sorted(set(out))


_TEXT_CELL_RE = re.compile(r'<mxCell\b[^>]*\bstyle="([^"]*text;[^"]*)"[^>]*>', re.I)


_SPACING_TOKENS = ("spacingleft", "spacingright", "spacingtop", "spacingbottom")


def check_text_padding(text: str) -> list[str]:
    """Return the styles of text cells missing uniform inner padding.

    Every ``text;`` cell (Flow / Legend / note box) must set all four
    ``spacing{Left,Right,Top,Bottom}`` tokens so no line abuts the border
    (diagram-standards → text-box padding). A text cell missing any of the four
    is returned (as its style string) so the linter can flag ``text-padding``.
    The diagram *title* cell (``fillColor=none``, no border) is exempt — it has
    no visible box to pad against."""
    out: list[str] = []
    for style in _TEXT_CELL_RE.findall(text or ""):
        low = style.lower()
        # A text cell has a visible box only when it sets BOTH a concrete fill and
        # a concrete stroke color. A borderless cell (no fill/stroke, or an
        # explicit ``none``) — e.g. the diagram title or a free label — has no box
        # to pad and is exempt. Only a filled+stroked box (Flow/Legend/note) must
        # carry uniform inner padding.
        has_fill = bool(re.search(r"fillcolor=#[0-9a-f]{3,8}", low))
        has_stroke = bool(re.search(r"strokecolor=#[0-9a-f]{3,8}", low))
        if not (has_fill and has_stroke):
            continue
        if not all(tok in low for tok in _SPACING_TOKENS):
            out.append(style)
    return out


#: How close (model units) a long edge leg may sit to a container border before
#: it reads as riding ON that border. 1.13.0: strictly closer than one grid
#: step (``GRID - 0.5``). The pre-1.13.0 4px caught the 2px corpus defect (a
#: grid-aligned corridor at 730 beside a region right edge at 728) but passed a
#: leg 6-8px off a border, which still reads as a second rail along it. Exactly
#: one grid step away is the sanctioned lane and is not flagged.
_BORDER_RIDE_TOL = GRID - 0.5


#: A leg shorter than this is a stub, not a "long run" that reads as a rail
#: alongside a border. Matches the STAIR_STEP the routers use (three grid steps).
_BORDER_RIDE_MIN_LEN = 3 * GRID


def check_geometric_containment(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(node_id, container_id)`` for a node drawn geometrically INSIDE a
    Boundary it is not a structural MEMBER of (Theme 27).

    The "lint-clean but structurally wrong" class: an external peer-account node
    drawn inside the SEP account box purely because column packing ran past its
    right edge (08-network-crossaccount), contradicting the diagram's own
    anti-pattern yet raising 0 findings — because membership was purely visual.

    Membership is now STRUCTURAL (Wave C): a node parented to a boundary id is a
    member of it; a node parented to the root layer is a flat node. A flat node
    whose icon box is fully inside a boundary's box is visually contained WITHOUT
    being a member — the defect. A structural member is never flagged for its own
    boundary (or any boundary), and a node genuinely outside every boundary (an
    external actor to the left/above) is not flagged. A programmatic geometry
    with no parent info cannot judge membership and is skipped.

    Escalated to ERROR on landscape / network classes by the linter (a hidden
    non-membership is a correctness failure); advisory elsewhere."""
    out: list[tuple[str, str]] = []
    if not geo.node_parent_ids:
        return out

    def _inside(box: Box, c: Box) -> bool:
        return (
            c.x <= box.x and box.x + box.w <= c.right and c.y <= box.y and box.y + box.h <= c.bottom
        )

    for nid, box in geo.nodes.items():
        parent = geo.node_parent_ids.get(nid, _ROOT_LAYER_ID)
        # A node structurally parented to a boundary IS a member — never flagged.
        if parent in geo.containers:
            continue
        for cid, c in geo.containers.items():
            if _inside(box, c):
                out.append((nid, cid))
    return out


#: The pre-1.13.0 border-ride reach, frozen for the solver's scored objective
#: (:func:`rule_violations`). Scoring the tighter lint reach made the solver
#: trade two border-ride warnings for a crossing on a shipped golden.
SOLVER_BORDER_RIDE_TOL = 4.0


def check_edge_on_container_border(
    geo: DiagramGeometry,
    tol: float | None = None,
) -> list[tuple[str, str]]:
    """Return ``(edge_id, "<container>.<side>")`` for edges with a **long,
    axis-aligned leg that coincides with a container border** it does not belong
    to.

    A run sitting exactly on (or a hair beside) a Boundary box edge reads as part
    of that edge — the diagram-standards rule *"A long vertical never coincides
    with a container border"*. The canonical defect is a grid-aligned vertical
    corridor allocated at ``source_right + GRID`` that lands ~2px past a
    container whose right edge is **not** grid-aligned (a region box ending at
    728 while the corridor snaps to 730). The router's ``CorridorAllocator``
    only avoids other *edges*, not container borders, so nothing prevented it
    before; this check makes the defect visible and regression-proof.

    A leg is judged only when it is **long** (≥ :data:`_BORDER_RIDE_MIN_LEN`) and
    its constant coordinate lies within :data:`_BORDER_RIDE_TOL` of a container's
    left/right (vertical leg) or top/bottom (horizontal leg) edge, and the leg's
    extent overlaps that border's extent.

    Note this is a **parallel-ride** test, not a crossing test: a long *vertical*
    leg is compared only against *vertical* (left/right) borders, a long
    *horizontal* leg only against *horizontal* (top/bottom) borders. A leg that
    merely crosses a border perpendicularly (to enter or leave a container) runs
    across it, not along it, so it is never flagged — which is why, unlike
    ``edge-crosses-container``, there is no endpoint-inside exemption: a run
    *parallel* to and coincident with a border reads as part of that border even
    when one endpoint sits inside the box (the ``hub → obj`` fan-out whose drop
    lane hugged the region's right edge while ``hub`` sat inside the region).
    Advisory (WARNING). ``tol`` defaults to :data:`_BORDER_RIDE_TOL` (lint);
    :func:`rule_violations` passes :data:`SOLVER_BORDER_RIDE_TOL`."""
    if tol is None:
        tol = _BORDER_RIDE_TOL
    nodes = geo.nodes
    out: list[tuple[str, str]] = []

    for e in geo.edges:
        if e.source not in nodes or e.target not in nodes:
            continue
        s, t = nodes[e.source], nodes[e.target]
        exit_pt, entry_pt = e.exit_point(s), e.entry_point(t)
        if exit_pt is None or entry_pt is None:
            continue
        poly = [exit_pt] + [(x, y) for x, y in e.points] + [entry_pt]
        for (x0, y0), (x1, y1) in zip(poly, poly[1:], strict=False):
            vertical = abs(x0 - x1) < 1 and abs(y1 - y0) >= _BORDER_RIDE_MIN_LEN
            horizontal = abs(y0 - y1) < 1 and abs(x1 - x0) >= _BORDER_RIDE_MIN_LEN
            if not (vertical or horizontal):
                continue
            for cid, c in geo.containers.items():
                if vertical:
                    lo, hi = sorted((y0, y1))
                    if hi < c.y or lo > c.bottom:
                        continue
                    if abs(x0 - c.x) <= tol:
                        out.append((e.id, f"{cid}.left"))
                    elif abs(x0 - c.right) <= tol:
                        out.append((e.id, f"{cid}.right"))
                else:
                    lo, hi = sorted((x0, x1))
                    if hi < c.x or lo > c.right:
                        continue
                    if abs(y0 - c.y) <= tol:
                        out.append((e.id, f"{cid}.top"))
                    elif abs(y0 - c.bottom) <= tol:
                        out.append((e.id, f"{cid}.bottom"))
    return sorted(set(out))


def check_node_connectivity(geo: DiagramGeometry) -> list[str]:
    """Return ids of role-bearing nodes drawn with **no incident edge**.

    A diagram is an architecture, not an inventory listing, when its nodes are
    related to one another. A node with zero incident edges tells the reader
    nothing about how it participates — and when two thirds of the nodes float,
    the picture has stopped being a diagram. This was the headline finding of the
    2026-09-25 audit: every one of the four HA landscape examples drew **34 nodes
    joined by 12 edges, leaving 20 nodes entirely unconnected** (the same 20 ids
    on all four providers, since they share one spec).

    Two categories are legitimately exempt:

    * **Boundary containers** — an Account / VPC / AZ frame is a grouping device,
      not a participant. They are already absent from ``geo.nodes``, and text
      cells (Flow / Legend / title) likewise.
    * **Overlay-marked nodes** — a node carrying an overlay marker
      (``overlay=<term>``, e.g. a ``standby`` passive peer) is *declaring* why it
      has no edges, double-encoded and documented in the Legend. That is the
      sanctioned way to draw a symmetric mirror tier without duplicating every
      edge into it.

    A **container edge** (an endpoint that is a Boundary box, e.g. a VPC peering)
    attaches every node drawn inside that box (1.22.0, FB-65): the relation is
    the container's, and its members are not isolated. Membership is the same
    geometric containment ``graph-islands`` uses.

    Topology (node ids minus the union of edge endpoints) plus that containment,
    so it is cheap and independent of layout.
    """
    endpoints: set[str] = set()
    for e in geo.edges:
        for end in (e.source, e.target):
            if not end:
                continue
            endpoints.add(end)
            box = geo.containers.get(end)
            if box is not None:
                endpoints.update(nid for nid, nb in geo.nodes.items() if _box_inside(nb, box))
    return sorted(nid for nid in geo.nodes if nid not in endpoints and nid not in geo.overlay_nodes)


def graph_components(geo: DiagramGeometry) -> list[list[str]]:
    """Connected components of the drawn node graph, largest first (1.10.12 WS5).

    Only nodes with at least one incident edge take part: an edge-less node is
    ``node-connectivity``'s finding, not an island. Overlay-marked nodes
    (``standby``, ``supporting``) are left out too: they declare why they are
    not part of the flow. Each component is a sorted id list; components are
    ordered by size (descending), then by their first id, so the result is
    deterministic."""

    # 1.13.0 (item 5d, F18): a labelled container-endpoint leg (a peering drawn
    # from a VPC / peer-account box face) joins the box to the node on the other
    # end. ``graph-islands`` must treat it as connecting the container's MEMBERS,
    # or a peer box wired to the account only through such a leg reads as an
    # island. An endpoint is resolved to node ids: the node itself when it is a
    # node, else every node whose icon box falls geometrically inside the
    # container (the same geometric membership ``container-padding`` uses).
    def _endpoint_nodes(eid: str) -> list[str]:
        if eid in geo.nodes:
            return [eid]
        box = geo.containers.get(eid)
        if box is None:
            return []
        return sorted(nid for nid, nb in geo.nodes.items() if _box_inside(nb, box))

    resolved_edges: list[tuple[list[str], list[str]]] = []
    for e in geo.edges:
        src = _endpoint_nodes(e.source)
        tgt = _endpoint_nodes(e.target)
        if src and tgt:
            resolved_edges.append((src, tgt))

    members = {
        n
        for src, tgt in resolved_edges
        for n in (*src, *tgt)
        if n in geo.nodes and n not in geo.overlay_nodes
    }
    parent = {n: n for n in members}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for src, tgt in resolved_edges:
        # Union every resolved source node with every resolved target node
        # (a container endpoint fans to all its members).
        heads = [n for n in (*src, *tgt) if n in parent]
        for n in heads[1:]:
            parent[find(heads[0])] = find(n)
    groups: dict[str, list[str]] = {}
    for n in members:
        groups.setdefault(find(n), []).append(n)
    comps = [sorted(g) for g in groups.values()]
    comps.sort(key=lambda c: (-len(c), c[0]))
    return comps


# Calibrated dead-space threshold (placement-and-gates task 8). Measured across
# the 57 shipped corpus containers: the sparsest legitimate container packs at a
# ratio of 4.536 (container area / summed direct-child footprint+padding demand).
# The threshold is set to 5.0 — above the sparsest tier with headroom — so that
# 0 of 57 shipped containers flag. A container above this is sized far larger
# than its children legitimately demand: the opposite defect from
# ``container-padding`` (which checks the *minimum* clearance).
DEAD_SPACE_RATIO = 5.0


# The tighter dead-space threshold for an OUTER (top-level) Boundary — a
# container no other container encloses: the Account / Subscription / Project box
# (or, where a diagram draws no account, its region boxes). Calibrated in 1.10.7
# across the shipped corpus at 7.0px/char: the sparsest top-level container is
# the HA summary's region box at 2.08 (top-level because the summary draws no
# account); account boxes peak at 1.36 (oci/01; aws/01 = 1.05; the aws/03
# on-premises group = 1.94). The 1.10.0 quick run that shipped an account box
# with a large empty zone measured 4.04 (summary) and 3.71 (landscape) — both
# under the inner 5.0 threshold, which is why that defect linted clean. 2.5 sits
# above every legitimate corpus outer box with headroom and below both quick
# boxes. Inner (nested) containers keep :data:`DEAD_SPACE_RATIO`, whose 4.536
# sparsest legitimate tier is a nested box.
OUTER_DEAD_SPACE_RATIO = 2.5


# --- Canvas-quality thresholds (Theme 25) ---------------------------------- #
# "lint-clean" is not "readable": a diagram can satisfy every relationship rule
# (padding, crossings, labels) yet waste the canvas, run a wild aspect, or shove
# the titled subject into a corner. These three advisory checks catch that,
# calibrated against the shipped corpus so NO golden false-positives:
#   * aspect: the widest shipped canvas is the cross-cloud at 2.45 (w/h); 2.6
#     sits just above it. A diagram wider/taller than 2.6:1 is awkward to read.
#   * content coverage: summed outer-boundary area + non-contained node area over
#     the canvas bbox. The sparsest legitimate corpus diagram covers 0.28
#     (cross-cloud); 0.25 is just below it, so a canvas <25% covered (>75% dead
#     space — the 09 negative sat at ~0.15) is flagged while every golden passes.
CANVAS_ASPECT_MAX = 2.6


CANVAS_MIN_COVERAGE = 0.25


#: 1.10.12 WS6: the largest empty rectangle on the canvas, as a share of the
#: canvas bbox, above which ``canvas-quality`` reports ``empty-rectangle``. It
#: replaces the ``canvas-utilization`` coverage test, which counted only outer
#: boundary + uncontained icon AREA: a context diagram of bare icons around a
#: small account (SEP 01) measured 8% "coverage" while its canvas was evenly
#: used, and a diagram with one huge void (SEP 09 after WS5, 39% of the canvas
#: empty in one block) measured a passing 31%. The largest empty rectangle names
#: the void itself. Calibrated on the shipped corpus: every golden is <= 21%
#: (the HA summaries); see ``.agents/tasks/1.10.12-metrics.md`` WS6.
CANVAS_MAX_EMPTY_RECT = 0.25


#: Raster cell of the largest-empty-rectangle search (one grid step).
EMPTY_RECT_CELL = GRID


def largest_empty_rect(
    area: Box, obstacles: Sequence[Box], cell: int = EMPTY_RECT_CELL
) -> tuple[int, int]:
    """Return ``(w, h)`` of the largest obstacle-free rectangle inside ``area``.

    ``area`` is rasterised into ``cell``-sized squares; a square is blocked when
    any obstacle overlaps it. Classic maximal-rectangle-in-histogram, O(cells).
    Moved here from ``scripts/canvas_metrics.py`` (1.10.12 WS6) so the lint rule
    and the metrics script measure the same rectangle."""
    cols = max(0, int(area.w // cell))
    rows = max(0, int(area.h // cell))
    if not cols or not rows:
        return (0, 0)
    blocked = [bytearray(cols) for _ in range(rows)]
    for o in obstacles:
        c0 = max(0, int((o.x - area.x) // cell))
        c1 = min(cols, int(-(-(o.right - area.x) // cell)))
        r0 = max(0, int((o.y - area.y) // cell))
        r1 = min(rows, int(-(-(o.bottom - area.y) // cell)))
        for r in range(r0, r1):
            row = blocked[r]
            for c in range(c0, c1):
                row[c] = 1
    heights = [0] * cols
    best = (0, 0, 0)  # area, w, h
    for r in range(rows):
        row = blocked[r]
        for c in range(cols):
            heights[c] = 0 if row[c] else heights[c] + 1
        stack: list[int] = []
        for c in range(cols + 1):
            h = heights[c] if c < cols else 0
            while stack and heights[stack[-1]] >= h:
                top = stack.pop()
                height = heights[top]
                left = stack[-1] + 1 if stack else 0
                width = c - left
                if width * height > best[0]:
                    best = (width * height, width, height)
            stack.append(c)
    return (best[1] * cell, best[2] * cell)


def canvas_empty_rect(geo: DiagramGeometry) -> tuple[int, int, float] | None:
    """``(w, h, share)`` of the largest empty rectangle on the canvas (WS6).

    The canvas is :func:`content_bbox`; the obstacles are every text cell, every
    OUTER container (a container no other container encloses) and every node
    footprint (icon + caption, :func:`node_caption_box`). ``share`` is the
    rectangle's area over the canvas area. ``None`` for an empty page. This is
    the ``ler_out`` column of ``scripts/canvas_metrics.py``."""
    bb = content_bbox(geo)
    if bb is None or bb.w <= 0 or bb.h <= 0:
        return None
    conts = sorted(geo.containers.values(), key=lambda b: b.id)
    obst: list[Box] = list(geo.text_boxes.values())
    obst += [c for c in conts if _tightest_enclosing(c, conts) is None]
    for nid, box in geo.nodes.items():
        obst.append(box)
        label = geo.node_labels.get(nid, "")
        if caption_lines(label):
            obst.append(caption_box(geo, nid) or node_caption_box(box, label))
    w, h = largest_empty_rect(bb, obst)
    return w, h, (w * h) / (bb.w * bb.h)


def check_canvas_quality(
    geo: DiagramGeometry,
    aspect_max: float = CANVAS_ASPECT_MAX,
    max_empty: float = CANVAS_MAX_EMPTY_RECT,
) -> list[tuple[str, str]]:
    """Return ``(subject, reason)`` for canvas-quality defects (Theme 25).

    Separate from relationship lint: it asks "is the canvas used, is the aspect
    sane" — the questions 09-crosscloud-landscape passed every relationship rule
    yet failed.

    Two advisory findings, both pure canvas geometry (no membership needed, so
    independent of the container model):

    * ``aspect-ratio:<w>x<h>`` — the canvas bounding box is wider/taller than
      ``aspect_max`` : 1.
    * ``empty-rectangle:<w>x<h>=<pct>%`` (1.10.12 WS6) — the largest empty
      rectangle on the canvas (:func:`canvas_empty_rect`) covers more than
      ``max_empty`` of the canvas bbox: one void a reader sees as missing
      content. It replaces the 1.10.10 ``canvas-utilization`` coverage test,
      which summed icon and outer-boundary AREA and so flagged a well-spread
      context diagram of bare icons while passing a canvas with a single huge
      hole.

    A ``primary-boundary-prominence`` sub-check is deliberately NOT implemented
    here: it needs to know WHICH boundary is the titled subject, and a
    multi-region / multi-cloud diagram legitimately has several peer outer
    boundaries. Advisory (WARNING) on both classes."""
    out: list[tuple[str, str]] = []
    allb = list(geo.nodes.values()) + list(geo.containers.values()) + list(geo.text_boxes.values())
    if not allb:
        return out
    minx = min(b.x for b in allb)
    miny = min(b.y for b in allb)
    maxx = max(b.right for b in allb)
    maxy = max(b.bottom for b in allb)
    cw, ch = maxx - minx, maxy - miny
    if cw <= 0 or ch <= 0:
        return out

    aspect = max(cw / ch, ch / cw)
    if aspect > aspect_max:
        out.append(("canvas", f"aspect-ratio:{int(cw)}x{int(ch)}={aspect:.2f}"))

    ler = canvas_empty_rect(geo)
    if ler is not None and ler[2] > max_empty:
        w, h, share = ler
        out.append(("canvas", f"empty-rectangle:{w}x{h}={share * 100:.0f}%"))
    return out


# --- Container captions (1.10.12 WS6, defect C4) --------------------------- #


def container_caption_need(label: str, style: str | None) -> float:
    """Width a container needs to hold its caption on its widest line.

    Longest rendered line x :data:`_CAPTION_TEXT_CHAR_W` plus the style's
    ``spacingLeft`` + ``spacingRight`` + ``2 x spacing`` (draw.io default 2).
    0 for an empty caption. The ``capovf`` column of ``canvas_metrics`` and the
    engine's caption fit (``layout.place.fit_container_captions``) both use it."""
    lines = caption_lines(label)
    if not lines:
        return 0.0
    spacing = float(_style_value(style or "", "spacing") or _DRAWIO_LABEL_SPACING)
    sl = float(_style_value(style or "", "spacingLeft") or 0.0)
    sr = float(_style_value(style or "", "spacingRight") or 0.0)
    char_w = _tm.char_w(_tm.font_px_of(style))
    return max(len(ln) for ln in lines) * char_w + sl + sr + 2 * spacing


def container_caption_rect(label: str, style: str | None, box: Box) -> Box | None:
    """The rectangle a container caption's TEXT occupies, NOT capped at the box.

    Placed where draw.io draws it (``align`` default ``center``, the style's
    spacings) along the top edge, one caption strip tall plus one line per
    further line. ``None`` for an empty caption."""
    lines = caption_lines(label)
    if not lines:
        return None
    st = style or ""
    font = _tm.font_px_of(st)
    text_w = max(len(ln) for ln in lines) * _tm.char_w(font)
    spacing = float(_style_value(st, "spacing") or _DRAWIO_LABEL_SPACING)
    sl = float(_style_value(st, "spacingLeft") or 0.0) + spacing
    sr = float(_style_value(st, "spacingRight") or 0.0) + spacing
    align = (_style_value(st, "align") or "center").lower()
    if align == "left":
        x0 = box.x + sl
    elif align == "right":
        x0 = box.right - sr - text_w
    else:
        x0 = box.x + sl + (box.w - sl - sr) / 2.0 - text_w / 2.0
    h = _tm.scaled(CONTAINER_LABEL_BAND, font) + _tm.scaled(CAPTION_LINE_H, font) * (len(lines) - 1)
    return Box(box.id, x0, box.y, text_w, h)


def check_container_caption_overflow(
    geo: DiagramGeometry,
) -> list[tuple[str, int, tuple[str, ...]]]:
    """Return ``(container_id, overflow_px, overprinted_node_ids)`` (WS6, C4).

    A container whose caption (:func:`container_caption_need`) is wider than the
    box spills its text past the border, where a line or a neighbour's name can
    strike it (SEP 09: the ``se vpc-…`` caption ran 197px past its one-node VPC
    and printed over "API Gateway (5 APIs)"). ``overprinted_node_ids`` lists the
    nodes whose icon or caption the OUTSIDE part of the caption text overlaps;
    the linter reports those as an ERROR. Sorted by container id."""
    out: list[tuple[str, int, tuple[str, ...]]] = []
    for cid in sorted(geo.containers):
        box = geo.containers[cid]
        label = geo.container_labels.get(cid, "")
        style = geo.container_styles.get(cid, "")
        need = container_caption_need(label, style)
        if need <= box.w + 0.5:
            continue
        rect = container_caption_rect(label, style, box)
        strips: list[Box] = []
        if rect is not None and rect.right > box.right:
            strips.append(Box("r", box.right, rect.y, rect.right - box.right, rect.h))
        if rect is not None and rect.x < box.x:
            strips.append(Box("l", rect.x, rect.y, box.x - rect.x, rect.h))
        hit: list[str] = []
        for nid in sorted(geo.nodes):
            icon = geo.nodes[nid]
            targets = [
                icon,
                caption_box(geo, nid) or node_caption_box(icon, geo.node_labels.get(nid, "")),
            ]
            if any(_boxes_intersect(s, t) for s in strips for t in targets):
                hit.append(nid)
        out.append((cid, int(math.ceil(need - box.w)), tuple(hit)))
    return out


def check_container_caption_empty(geo: DiagramGeometry) -> list[str]:
    """Ids of Boundary containers and ``flowgroup-*`` / ``bandgroup-*`` boxes whose
    caption is empty or whitespace (``container-caption-empty``).

    A group the reader cannot name is unlabelled: Azure's guidance says to label
    every grouping container. The caption is the cell ``value`` as parsed
    (``container_labels`` / ``group_labels``); HTML-only markup that renders no
    text (``<br>``, ``&nbsp;``) counts as empty. Pure geometry; sorted ids."""
    import html
    import re

    def _blank(raw: str) -> bool:
        text = re.sub(r"<[^>]*>", "", raw or "")
        return not html.unescape(text).replace("\xa0", " ").strip()

    out = [cid for cid in geo.containers if _blank(geo.container_labels.get(cid, ""))]
    out += [gid for gid in geo.group_boxes if _blank(geo.group_labels.get(gid, ""))]
    return sorted(out)


def check_container_caption_struck(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(border_owner_id, captioned_id)`` where one box's border runs
    through another box's caption TEXT rectangle (``container-caption-struck``).

    Owners and captioned boxes are the Boundary containers plus the decorative
    ``flowgroup-*`` / ``bandgroup-*`` boxes. The caption rectangle is the one
    lint already uses (:func:`container_caption_rect`; a group strip is its own,
    shorter band). Only top-aligned captions are judged. A border strikes when
    it passes strictly inside the rectangle (a border coinciding with the
    rectangle's top or bottom edge does not), so a box whose frame sits one grid
    step below the caption strip is clean. The classic case: a band group's top
    border 12px under its region's top, inside the 30px caption strip. Pure
    geometry; sorted by owner id, then captioned id."""
    from rule_engine.geometry.captions import caption_placement, group_caption_band

    caps: list[tuple[str, Box]] = []
    owners: dict[str, Box] = {}
    for cid, box in geo.containers.items():
        owners[cid] = box
        style = geo.container_styles.get(cid, "")
        if caption_placement(style) == "top":
            rect = container_caption_rect(geo.container_labels.get(cid, ""), style, box)
            if rect is not None:
                caps.append((cid, rect))
    for gid, gbox in geo.group_boxes.items():
        owners[gid] = gbox
        rect = container_caption_rect(
            geo.group_labels.get(gid, ""), geo.group_styles.get(gid), gbox
        )
        if rect is not None:
            caps.append((gid, Box(gid, rect.x, rect.y, rect.w, group_caption_band(gid))))
    eps = 0.5
    out: set[tuple[str, str]] = set()
    for oid, o in owners.items():
        for cid, r in caps:
            if cid == oid:
                continue
            x_in = r.x + eps < o.right and o.x < r.right - eps
            y_in = r.y + eps < o.bottom and o.y < r.bottom - eps
            h_hit = x_in and any(r.y + eps < y < r.bottom - eps for y in (o.y, o.bottom))
            v_hit = y_in and any(r.x + eps < x < r.right - eps for x in (o.x, o.right))
            if h_hit or v_hit:
                out.add((oid, cid))
    return sorted(out)


def check_node_caption_over_container_caption(
    geo: DiagramGeometry,
) -> list[tuple[str, str]]:
    """Return ``(node_id, container_id)`` where a node's caption (real text width,
    :func:`node_caption_box`) overlaps the TEXT of a container caption (FB-HM-4,
    ``container-padding`` reason ``node-caption-over-container-caption``).

    The node footprint then straddles the container's top edge, which the generic
    ``padding`` finding reports without saying that two names print over each
    other. Only top-aligned captions are judged. Advisory (WARNING); no placement
    effect. Sorted by node id, then container id."""
    from rule_engine.geometry.captions import caption_placement

    out: list[tuple[str, str]] = []
    rects: list[tuple[str, Box]] = []
    for cid in sorted(geo.containers):
        style = geo.container_styles.get(cid, "")
        if caption_placement(style) != "top":
            continue
        rect = container_caption_rect(geo.container_labels.get(cid, ""), style, geo.containers[cid])
        if rect is not None:
            rects.append((cid, rect))
    for nid in sorted(geo.nodes):
        label = geo.node_labels.get(nid, "")
        if not caption_lines(label):
            continue
        cap = caption_box(geo, nid) or node_caption_box(geo.nodes[nid], label)
        out.extend((nid, cid) for cid, rect in rects if _boxes_intersect(cap, rect))
    return out


def _boxes_intersect(a: Box, b: Box) -> bool:
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


# --- Sibling size uniformity (1.10.12 WS6, defect C8) ---------------------- #


def _distinct(values: Sequence[float], tol: float) -> int:
    """How many clusters ``values`` form when values within ``tol`` merge."""
    n, last = 0, None
    for v in sorted(values):
        if last is None or v - last > tol:
            n += 1
        last = v
    return n


def check_sibling_size_uniformity(
    geo: DiagramGeometry, grid: int = GRID
) -> list[tuple[tuple[str, ...], str]]:
    """Return ``(container_ids, reason)`` for sibling boxes of unequal size (WS6).

    diagram-standards (*Container Nesting*): sibling containers in one column
    share a left edge AND a width, in one row a top edge AND a height; and
    sibling bands of one group use one slot pitch, so bands holding the same
    number of slots are identical. Siblings are containers with the same
    tightest enclosing container (or none). They are aligned when their left
    edges (a column) or their tops (a row) agree within one grid step.

    The dimension checked is the one the standard ties to each alignment: a
    **column** cluster (shared left edge) must share a **width**, a **row**
    cluster (shared top) a **height** — a row of bands legitimately differs in
    width per content, and a column of bands in height, so only the shared
    dimension is compared. Among aligned siblings only those with the same slot
    count ALONG THE COMPARED AXIS are compared (node COLUMNS for a width, node
    ROWS for a height), so a 2-node stack and a 2-node row are never compared.
    A spread above one grid step is a finding, reason
    ``<col|row>@<x|y>:width|height-spread:<px>``. WARNING, both classes."""
    conts = sorted(geo.containers.values(), key=lambda b: b.id)
    parent = {c.id: _tightest_enclosing(c, conts) for c in conts}
    xs: dict[str, list[float]] = {c.id: [] for c in conts}
    ys: dict[str, list[float]] = {c.id: [] for c in conts}
    for b in geo.nodes.values():
        p = _tightest_enclosing(b, conts)
        if p is not None:
            xs[p.id].append(b.x)
            ys[p.id].append(b.y)
    groups: dict[str, list[Box]] = {}
    for c in conts:
        par = parent[c.id]
        groups.setdefault(par.id if par else "", []).append(c)
    out: list[tuple[tuple[str, ...], str]] = []
    for sibs in groups.values():
        if len(sibs) < 2:
            continue
        # A column cluster shares a left edge → compare WIDTH (grouped by node
        # columns); a row cluster shares a top → compare HEIGHT (by node rows).
        for axis, key, dim, slots in (
            ("col", lambda b: b.x, "width", xs),
            ("row", lambda b: b.y, "height", ys),
        ):
            pool = sorted(sibs, key=lambda b: (key(b), b.id))
            clusters: list[list[Box]] = []
            for b in pool:
                if clusters and abs(key(b) - key(clusters[-1][0])) <= grid:
                    clusters[-1].append(b)
                else:
                    clusters.append([b])
            for cl in clusters:
                if len(cl) < 2:
                    continue
                by_slots: dict[int, list[Box]] = {}
                for b in cl:
                    if slots[b.id]:
                        by_slots.setdefault(_distinct(slots[b.id], grid), []).append(b)
                for same in by_slots.values():
                    if len(same) < 2:
                        continue
                    sizes = [b.w if dim == "width" else b.h for b in same]
                    spread = max(sizes) - min(sizes)
                    if spread > grid:
                        out.append(
                            (
                                tuple(sorted(b.id for b in same)),
                                f"{axis}@{int(key(cl[0]))}:{dim}-spread:{int(spread)}",
                            )
                        )
    return out


def check_container_dead_space(
    geo: DiagramGeometry,
    pad: int = CONTAINER_PAD,
    threshold: float = DEAD_SPACE_RATIO,
    label_band: float = LABEL_BAND,
    outer_threshold: float | None = OUTER_DEAD_SPACE_RATIO,
) -> list[tuple[str, float]]:
    """Return ``(container_id, ratio)`` for containers with excessive dead space.

    The mirror of :func:`check_container_padding`: where padding checks the
    *minimum* clearance a container leaves its children, this checks the
    *maximum* slack. For each Boundary container the ratio measured is

        ratio = container_area / Σ(direct-child footprint grown by ``pad`` on all 4 sides)

    A **direct child** is a node or nested container whose *tightest* enclosing
    container is this one (mirrors :func:`_tightest_enclosing`), so a node inside
    a nested AZ counts against the AZ, and the VPC counts the AZ (a nested
    container) as its child — exactly as ``check_container_padding`` attributes
    padding per parent tier. A node's demand is its **footprint** (icon + label
    band) grown by ``pad``; a nested container's demand is its own box grown by
    ``pad``. Summing that lower-bound demand and dividing the container's actual
    area by it yields a dead-space ratio: ~1.0 means packed to the mandated
    minimum, a large ratio means sized far larger than its children need.

    A container **with no direct children is skipped** (a childless container is
    not "dead space around children", and the ratio would divide by zero). The
    threshold defaults to the calibrated :data:`DEAD_SPACE_RATIO`, above the
    sparsest legitimate corpus tier so no Shipped_Diagram false-positives. Pure
    function of the parsed geometry; advisory (never blocks on its own).

    An **outer** container — one no other container encloses
    (``_tightest_enclosing(c, others) is None``) — is judged against the tighter
    ``outer_threshold`` (:data:`OUTER_DEAD_SPACE_RATIO`, 1.10.7): the outermost
    Boundary is what the reader sees first, and an account box with a large
    empty zone suggests missing content. ``outer_threshold=None`` applies
    ``threshold`` to every container (the pre-1.10.7 behaviour).
    """
    boxes = list(geo.containers.values())
    out: list[tuple[str, float]] = []
    for cbox in boxes:
        limit = threshold
        if outer_threshold is not None and _tightest_enclosing(cbox, boxes) is None:
            limit = outer_threshold
        demand = 0.0
        # Nodes whose tightest enclosing container is this one (by footprint).
        for nid in geo.nodes:
            fp = node_footprint(geo, nid, label_band)
            parent = _tightest_enclosing(fp, boxes)
            if parent is not None and parent.id == cbox.id:
                demand += (fp.w + 2 * pad) * (fp.h + 2 * pad)
        # Nested containers whose tightest enclosing container is this one.
        for child in boxes:
            if child.id == cbox.id:
                continue
            parent = _tightest_enclosing(child, boxes)
            if parent is not None and parent.id == cbox.id:
                demand += (child.w + 2 * pad) * (child.h + 2 * pad)
        if demand <= 0:
            # No direct children — skip, never divide by zero (design Error
            # Handling: a container with no children is skipped).
            continue
        ratio = (cbox.w * cbox.h) / demand
        if ratio > limit:
            out.append((cbox.id, ratio))
    return out


def is_outer_container(geo: DiagramGeometry, cid: str) -> bool:
    """Return True when no other container encloses container ``cid``."""
    boxes = list(geo.containers.values())
    box = geo.containers.get(cid)
    return box is not None and _tightest_enclosing(box, boxes) is None


# --------------------------------------------------------------------------- #
# Container style (1.10.7): a Boundary drawn in its provider's declared style
# --------------------------------------------------------------------------- #

#: Style tokens that identify WHICH declared container a drawn box is (its
#: shape signature). A box whose signature matches no declared container is
#: unrecognised and skipped — the rule judges colour, not invention. The
#: signature carries the non-colour line and caption tokens too (dash pattern,
#: stroke width, caption alignment): with only shape/rounded/dashed/fill, every
#: plain dashed borderless rectangle — a bespoke functional group, an overlay
#: box — was taken for AWS's AZ box and judged against its colours.
_CONTAINER_SIGNATURE_TOKENS = (
    "shape",
    "image",
    "rounded",
    "dashed",
    "fillColor",
    "dashPattern",
    "strokeWidth",
    "align",
    "verticalAlign",
)


def _signature_tokens(drawn: Mapping[str, str]) -> tuple[str, ...]:
    """The signature tokens compared for ``drawn`` (1.20.0, FB-23). ``opacity``
    and ``emphasis`` are not signature tokens; a ``highlight`` box carries a
    heavier ``strokeWidth`` of its own, so that one token is left out and the box
    is recognised as the container it is."""
    if drawn.get("emphasis") == "highlight":
        return tuple(t for t in _CONTAINER_SIGNATURE_TOKENS if t != "strokeWidth")
    return _CONTAINER_SIGNATURE_TOKENS


#: Style tokens whose value must equal the declared container's (the colour).
_CONTAINER_COLOUR_TOKENS = ("strokeColor", "fontColor")


_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{3,8}$")


def _style_tokens(style: str) -> dict[str, str]:
    """Parse a draw.io style into ``{key: value}`` (bare flags map to ``""``)."""
    out: dict[str, str] = {}
    for part in (style or "").split(";"):
        part = part.strip()
        if not part:
            continue
        key, sep, value = part.partition("=")
        out[key.strip()] = value.strip() if sep else ""
    return out


def _norm_token(value: str | None) -> str | None:
    """Normalise a token value for comparison (hex colours case-insensitively)."""
    if value is None:
        return None
    return value.lower() if _HEX_RE.match(value) else value


def check_container_style(
    geo: DiagramGeometry,
    providers: Sequence[str],
    mappings: Mapping[str, Mapping[str, Any]],
) -> list[tuple[str, str]]:
    """Return ``(container_id, reason)`` for containers drawn off their declared colour.

    ``mappings`` is ``{provider: <containers table of mappings/<provider>-icons.yaml>}``;
    ``providers`` the profiles the diagram may use (its title's provider, or all
    five for a multi-cloud title). Recognition, per drawn container style:

    * a style carrying ``grIcon=`` is an AWS group: the candidates are every
      ``aws`` container kind whose declared style names the same ``grIcon``
      (narrowed by equal ``fillColor`` when several share one, e.g. the private
      and public subnet groups);
    * any other style is matched by its shape signature — equal ``shape``,
      ``image``, ``rounded``, ``dashed``, ``fillColor``, ``dashPattern``,
      ``strokeWidth``, ``align`` and ``verticalAlign`` (an absent token equals
      only an absent token) — against every declared kind of ``providers``.

    A cell carrying an ``overlay=`` token (``spec-required-not-deployed``,
    ``observability-overlay``, …) is an overlay marker, not a Boundary, and is
    never judged. No candidate → the container is unrecognised and skipped. Otherwise it
    passes when ANY candidate's declared ``strokeColor`` and ``fontColor`` (only
    the tokens the declared style defines; hex compared case-insensitively)
    equal the drawn ones; a failure is reported against the closest candidate
    (fewest differing colour tokens, first on a tie) as
    ``'<provider>.<kind>:strokeColor expected <exp> got <act>[; fontColor …]'``.
    Pure; lint-only (not part of :func:`rule_violations`)."""
    out: list[tuple[str, str]] = []
    declared: list[tuple[str, str, dict[str, str]]] = []
    for provider in sorted(mappings):
        for kind, entry in sorted((mappings.get(provider) or {}).items()):
            style = entry.get("style") if isinstance(entry, Mapping) else None
            if isinstance(style, str) and style:
                declared.append((provider, kind, _style_tokens(style)))
    for cid in sorted(geo.container_styles):
        drawn = _style_tokens(geo.container_styles[cid])
        if "overlay" in drawn:
            # An overlay marker draws a dashed box in its own vocabulary colour
            # (diagram-standards → Overlay Vocabulary); it is not a container.
            continue
        if drawn.get("kind") in _NEUTRAL_KINDS:
            # 1.20.0: a neutral lane / panel belongs to no provider.
            continue
        gr = drawn.get("grIcon")
        if gr is not None:
            cands = [d for d in declared if d[0] == "aws" and d[2].get("grIcon") == gr]
            if len(cands) > 1:
                fill = _norm_token(drawn.get("fillColor"))
                narrowed = [d for d in cands if _norm_token(d[2].get("fillColor")) == fill]
                if narrowed:
                    cands = narrowed
        else:
            cands = [
                d
                for d in declared
                if d[0] in providers
                and "grIcon" not in d[2]
                and all(
                    _norm_token(d[2].get(t)) == _norm_token(drawn.get(t))
                    for t in _signature_tokens(drawn)
                )
            ]
        if not cands:
            continue
        failures: list[str] = []
        for provider, kind, tokens in cands:
            diffs = [
                f"{t} expected {tokens[t]} got {drawn.get(t, '<none>')}"
                for t in _CONTAINER_COLOUR_TOKENS
                if t in tokens and _norm_token(tokens[t]) != _norm_token(drawn.get(t))
            ]
            if not diffs:
                failures = []
                break
            failures.append(f"{provider}.{kind}:" + "; ".join(diffs))
        if failures:
            # Name the closest candidate (fewest differing colour tokens; the
            # first in declaration order on a tie) — several providers share
            # one dashed-rectangle signature on a multi-cloud diagram.
            out.append((cid, min(failures, key=lambda f: f.count(" expected "))))
    return out


# --------------------------------------------------------------------------- #
# scope-placement (1.11.0 ITEM A)
#
# The engine already validates a node's DECLARED container against its role scope
# (``layout()`` raises a ``SpecError`` when a regional/global node declares a
# network-boundary container). That catches the declared-container case. It does
# NOT catch a node that ends up GEOMETRICALLY inside the wrong boundary via
# layout / column packing with no (or a different) declared container — the exact
# gap the owner named (an AWS WAF wrongly inside a region; an external actor
# drawn inside the account). ``check_scope_placement`` closes it as a geometry
# lint, modelled on ``check_geometric_containment`` (Theme 27): it judges a
# node's geometric containment against its EFFECTIVE role scope, independent of
# the declared container. Lint-only (NOT part of ``rule_violations`` / the solver
# oracle).
# --------------------------------------------------------------------------- #

#: Scope CATEGORY of each declared container kind. A boundary's category is what
#: scope-placement reasons about: ``account`` (the account/subscription/project/
#: tenancy box), ``region`` (an OCI/AWS region or zone level that is NOT a
#: network), or ``network`` (a VPC/VNet/VCN and its nested subnet / security-group
#: / namespace / availability-domain leaves — a service inside one sits in the
#: network). A kind not listed has no scope category (it never narrows a node's
#: scope).
_CONTAINER_SCOPE_CATEGORY: dict[str, str] = {
    "boundary": "account",
    "region": "region",
    "network_boundary": "network",
    "subnet": "network",
    "public_subnet": "network",
    "security_group": "network",
    "namespace": "network",
    "availability_domain": "network",
    "fault_domain": "network",
    # ``on_premises`` is an external datacentre boundary, not a cloud scope tier;
    # it has no scope category (a node inside it is not judged for cloud scope).
}


def _container_scope_category(kinds: set[str]) -> str | None:
    """Return the single scope category a container's matched ``kinds`` resolve to.

    The style-signature classifier (:func:`classify_container_kinds`) is the only
    container-kind source (R2-med-2: there is NO ``container_kinds`` map). On the
    plain-rectangle providers (azure / gcp / kubernetes / generic) the
    ``boundary`` / ``region`` / ``network_boundary`` / ``security_group`` kinds
    share ONE dashed-rectangle signature, so a drawn box matches several kinds at
    once. When those kinds span more than one scope **category** (account vs
    region vs network) the box is genuinely AMBIGUOUS — style alone cannot say
    which tier it is — so it resolves to ``None`` and scope-placement does NOT
    judge nodes against it (never invent a scope). Only an UNAMBIGUOUS box (every
    matched kind in one category, e.g. an AWS ``grIcon`` group or an OCI box with
    a distinct signature) drives a finding."""
    cats = {_CONTAINER_SCOPE_CATEGORY[k] for k in kinds if k in _CONTAINER_SCOPE_CATEGORY}
    return next(iter(cats)) if len(cats) == 1 else None


def classify_container_kinds(
    style: str,
    providers: Sequence[str],
    mappings: Mapping[str, Mapping[str, Any]],
) -> set[str]:
    """Return the declared container KIND name(s) a drawn container style matches.

    The same style-signature recognition :func:`check_container_style` uses
    (R2-med-2 — NOT a ``container_kinds`` map, which does not exist): a style
    carrying ``grIcon=`` is matched against every ``aws`` container kind naming
    the same ``grIcon`` (narrowed by equal ``fillColor`` when several share one);
    any other style is matched by its shape signature (equal ``shape`` / ``image``
    / ``rounded`` / ``dashed`` / ``fillColor`` / ``dashPattern`` / ``strokeWidth``
    / ``align`` / ``verticalAlign``) against every declared kind of ``providers``.

    ``mappings`` is ``{provider: <containers table>}``. An ``overlay=`` cell is an
    overlay marker, not a Boundary, and yields the empty set. A style matching no
    declared kind yields the empty set (unrecognised → its nodes are not judged),
    which is what keeps the rule default-inert on a bespoke box.

    1.13.0 item 15c: an explicit ``kind=<name>`` style token (emitted by the
    builder when a boundary is built from ``resolve_container``) is TRUSTED over
    the signature match — it disambiguates the accepted signature overlaps the
    signature match cannot tell apart (the AWS primary ``boundary`` and
    ``peer_account`` share ``grIcon=group_account`` + ``fillColor=none``; a
    neutral dashed ``external_cloud`` with ``align=left`` can match a region /
    availability-domain box on a plain-rectangle provider). The token is honoured
    only when it names a known container kind of some ``provider`` here; an
    unknown token falls back to the signature match. No shipped golden carries a
    ``kind=`` token, so the signature path is unchanged for every golden. Pure."""
    drawn = _style_tokens(style)
    if "overlay" in drawn or drawn.get("kind") in _NEUTRAL_KINDS:
        return set()
    hint = drawn.get("kind")
    if hint:
        known = {kind for provider in providers for kind in (mappings.get(provider) or {})}
        if hint in known:
            return {hint}
    gr = drawn.get("grIcon")
    kinds: set[str] = set()
    for provider in providers:
        for kind, entry in (mappings.get(provider) or {}).items():
            decl = entry.get("style") if isinstance(entry, Mapping) else None
            if not isinstance(decl, str) or not decl:
                continue
            tokens = _style_tokens(decl)
            if gr is not None:
                if tokens.get("grIcon") != gr:
                    continue
                dfill = _norm_token(drawn.get("fillColor"))
                # When several AWS group kinds share one grIcon (the private /
                # public subnet groups), narrow by fillColor; if the drawn fill
                # matches none, keep the grIcon match (do not drop the kind).
                tfill = _norm_token(tokens.get("fillColor"))
                if tfill is not None and dfill is not None and tfill != dfill:
                    continue
                kinds.add(kind)
            else:
                if "grIcon" in tokens:
                    continue
                if all(
                    _norm_token(tokens.get(t)) == _norm_token(drawn.get(t))
                    for t in _signature_tokens(drawn)
                ):
                    kinds.add(kind)
    return kinds


def check_scope_placement(
    geo: DiagramGeometry,
    scope_of: Callable[[str], str | None],
    is_external: Callable[[str], bool],
    providers: Sequence[str],
    mappings: Mapping[str, Mapping[str, Any]],
    scope_is_explicit: Callable[[str], bool] | None = None,
    is_vpc_edge: Callable[[str], bool] | None = None,
    provider_scope: Callable[[str], str | None] | None = None,
) -> list[tuple[str, str]]:
    """Return ``(node_id, reason)`` for a node drawn geometrically inside a
    boundary STRICTER than its effective role scope allows (1.11.0 ITEM A).

    ``provider_scope(node_id)`` (1.13.0) returns ``'network'`` /
    ``'outside_vpc'`` / ``None`` — the node's ROLE judged against the provider's
    Service Scope table (``profiles/service-scope.yaml``). It lets the two
    provider-dependent cases fire from the role too: ``regional-in-vpc`` when
    the node is explicitly ``scope=regional`` OR ``provider_scope`` says
    ``outside_vpc``; ``vpc-scoped-outside-vpc`` when it is explicitly
    ``scope=network`` OR ``provider_scope`` says ``network`` (still only when the
    diagram draws a network boundary). ``None`` (default) keeps the
    explicit-token-only behaviour.

    ``scope_of(node_id)`` returns ``network`` / ``regional`` / ``global`` for a
    node (its ``scope=`` override else its role→``ROLE_SCOPE``), or ``None`` when
    the scope is not resolvable — an unresolvable-scope node is **not judged**,
    so the rule never invents a scope (the default-inert contract). ``is_external``
    returns True when the node carries ``external=1``. ``providers`` / ``mappings``
    are the same inputs :func:`check_container_style` takes, used here to classify
    each containing boundary's kind via :func:`classify_container_kinds`.

    The four cases (design §2.2):

    * ``global-in-region:<node>`` — effective ``global`` node inside a
      region/vpc/az/subnet boundary (a global/edge service must sit at the edge);
    * ``regional-in-vpc:<node>`` — effective ``regional`` node inside a
      vpc/az/subnet (network) boundary (a regional service stays outside the VPC);
    * ``vpc-scoped-outside-vpc:<node>`` — effective ``network`` node inside NO
      network boundary (a VPC-scoped service must be inside the VPC);
    * ``external-in-account:<node>`` — an ``external`` node inside the account
      boundary (an external actor/system belongs OUTSIDE every cloud boundary;
      an external node OUTSIDE the account raises nothing — R2-2).
    * ``edge-service-in-subnet:<node>`` — a VPC-edge device (IGW / NAT / VPN /
      Transit gateway / egress-only IGW; ``is_vpc_edge(node)`` True) drawn
      geometrically INSIDE a PRIVATE ``subnet`` container (E-EDGE, 1.13.0). A
      VPC-edge device attaches to the VPC and routes across its boundary, so it
      belongs at the VPC level, outside every PRIVATE subnet; sitting in the
      VPC/network boundary but NOT in a private subnet is clean. A ``public_subnet``
      is an ALLOWED home: a NAT gateway (and any VPC-edge device) inside a public
      subnet is the canonical AWS pattern, so the rule is suppressed when the
      device sits inside a ``public_subnet`` box (owner decision, 1.13.0).
      ``is_vpc_edge`` is ``None`` (default) => no node is ever an edge device =>
      this case never fires (the existing four callers are byte-inert).

    **Precision over noise (the owner's rule, round 3).** The rule becomes an
    ERROR on a network diagram, so a false ERROR is worse than a missed one. The
    provider-INDEPENDENT violations are driven by the role→scope fallback
    reliably — ``global-in-region`` (an edge role is global on every provider)
    and ``external-in-account``. The provider-DEPENDENT cases ``regional-in-vpc``
    and ``vpc-scoped-outside-vpc`` fire **only from an explicit ``scope=``
    override** (``scope_is_explicit(node)`` True), because ``base.ROLE_SCOPE`` is
    provider-agnostic and cannot know that Azure SQL is regional (unlike AWS RDS)
    or that an EFS correctly sits in the regional column outside the VPC — judging
    those from the role fallback flags correct goldens. ``scope_is_explicit`` is
    ``None`` → every scope is treated as role-derived (so the two provider-
    dependent cases never fire — the safe default for a caller that does not
    distinguish the source).

    A container whose style matches no declared ``containers.*.style`` is
    unrecognised and never classified, so a node inside only such boxes is not
    judged. The WAF nuance lives entirely in ``scope_of`` + ``scope_is_explicit``:
    a default WAF resolves ``global`` from its role (case 1 inside a region, which
    fires); a ``scope=regional`` WAF resolves ``regional`` from its explicit token
    (case 2 fires only if drawn inside the VPC, fine in the region).
    Pure; lint-only (not in :func:`rule_violations`)."""
    if scope_is_explicit is None:
        scope_is_explicit = lambda _nid: False  # noqa: E731
    if is_vpc_edge is None:
        is_vpc_edge = lambda _nid: False  # noqa: E731
    if provider_scope is None:
        provider_scope = lambda _nid: None  # noqa: E731

    def _inside(box: Box, c: Box) -> bool:
        return (
            c.x <= box.x and box.x + box.w <= c.right and c.y <= box.y and box.y + box.h <= c.bottom
        )

    # Classify every container once (by id) into a single, UNAMBIGUOUS scope
    # category; an ambiguous box (plain-rectangle region/vpc/account sharing one
    # signature) resolves to None and never narrows a node's scope.
    category_of: dict[str, str | None] = {}
    kinds_of: dict[str, set[str]] = {}
    for cid, style in geo.container_styles.items():
        kinds = classify_container_kinds(style, providers, mappings)
        kinds_of[cid] = kinds
        category_of[cid] = _container_scope_category(kinds)
    # Does the diagram draw ANY unambiguous network boundary at all? Case 3
    # (``vpc-scoped-outside-vpc``) only fires when a network boundary exists for
    # the node to be *outside of*: a VPC-less summary that draws only region
    # boxes is a deliberate simplification, not a misplacement.
    has_network_boundary = any(c == "network" for c in category_of.values())

    out: list[tuple[str, str]] = []
    for nid, box in sorted(geo.nodes.items()):
        external = bool(is_external(nid))
        scope = scope_of(nid)
        pscope = None if external else provider_scope(nid)
        if scope is None and not external and pscope is None:
            # Neither a resolvable scope nor an external marker -> not judged.
            continue

        categories: set[str] = set()
        in_private_subnet = False
        in_public_subnet = False
        in_external_box = False  # 1.13.0 item 15b: inside a peer_account / external_cloud
        for cid, c in geo.containers.items():
            if cid in geo.nodes:  # a container is never a node, but be safe
                continue
            if not _inside(box, c):
                continue
            cat = category_of.get(cid)
            if cat is not None:
                categories.add(cat)
            # 1.13.0 item 15b: a node inside an UNAMBIGUOUS peer_account /
            # external_cloud leaf is drawn in the peer's box by design (its VPC
            # is not drawn). "Unambiguous" means the box classifies to ONLY those
            # leaf kinds — not also the primary ``boundary`` (the AWS account and
            # peer_account share ``grIcon=group_account`` + ``fillColor=none``, an
            # accepted signature overlap) nor a region / network box. A builder
            # that wants the exemption emits ``kind=peer_account`` /
            # ``kind=external_cloud`` (item 15c), which classifies to exactly that
            # kind; a bare grey account box stays ambiguous and is NOT exempted,
            # so the primary-account case keeps flagging vpc-scoped-outside-vpc.
            ck = kinds_of.get(cid, set())
            if ck and ck <= {"peer_account", "external_cloud"}:
                in_external_box = True
            # E-EDGE: a VPC-edge device belongs at the VPC edge, outside every
            # PRIVATE subnet; but a NAT gateway (and any VPC-edge device) sitting
            # inside a PUBLIC subnet is the canonical AWS pattern (a NAT needs a
            # public-subnet route to the IGW), so a ``public_subnet`` is an
            # allowed home. The rule therefore fires only for a private
            # ``subnet`` and is suppressed when the device is drawn inside a
            # ``public_subnet`` box (owner decision, 1.13.0).
            kinds = kinds_of.get(cid, set())
            if "public_subnet" in kinds:
                in_public_subnet = True
            elif "subnet" in kinds:
                in_private_subnet = True
        if is_vpc_edge(nid) and in_private_subnet and not in_public_subnet:
            out.append((nid, f"edge-service-in-subnet:{nid}"))

        if external:
            # Case 4: external node inside the account boundary. An external node
            # OUTSIDE the account (the sanctioned placement) raises nothing.
            if "account" in categories:
                out.append((nid, f"external-in-account:{nid}"))
            # An external node is not additionally judged for role scope.
            continue

        if pscope is not None and not scope_is_explicit(nid):
            # 1.13.0: the provider's Service Scope table decides a role-derived
            # scope (an explicit scope= token still wins).
            if pscope == "outside_vpc" and "network" in categories:
                out.append((nid, f"regional-in-vpc:{nid}"))
            elif (
                pscope == "network"
                and has_network_boundary
                and "network" not in categories
                and not in_external_box
            ):
                # 1.13.0 item 15b (F11/D): a VPC-scoped role drawn inside a
                # peer_account / external_cloud box is NOT "outside its VPC" —
                # the peer account is external and its VPC is not drawn, so the
                # node is shown in the peer's box by design.
                out.append((nid, f"vpc-scoped-outside-vpc:{nid}"))
            if scope != "global":
                continue
        if scope == "global":
            # Provider-INDEPENDENT (an edge role is global on every provider):
            # driven by the role fallback too. A global/edge service must sit at
            # the edge (above the account), so being inside a region OR a network
            # boundary is a finding.
            if categories & {"region", "network"}:
                out.append((nid, f"global-in-region:{nid}"))
        elif scope == "regional":
            # Provider-DEPENDENT: fire ONLY from an explicit scope= override.
            # ROLE_SCOPE cannot know Azure SQL is regional (unlike AWS RDS), so a
            # role-derived "regional" must not flag a correct golden.
            if scope_is_explicit(nid) and "network" in categories:
                out.append((nid, f"regional-in-vpc:{nid}"))
        elif scope == "network":
            # Provider-DEPENDENT: fire ONLY from an explicit scope= override.
            # An EFS correctly sits in the regional column outside the VPC, so a
            # role-derived "network" must not flag it. When explicit, fire only
            # when a network boundary exists (else a VPC-less summary is a
            # simplification) and this node is in none.
            if (
                scope_is_explicit(nid)
                and has_network_boundary
                and "network" not in categories
                and not in_external_box  # 1.13.0 item 15b: peer-account member
            ):
                out.append((nid, f"vpc-scoped-outside-vpc:{nid}"))

    return out


def _container_nesting(geo: DiagramGeometry) -> tuple[bool, bool]:
    """Return ``(has_outer, has_inner)`` for the drawn Boundary containers.

    Structural, provider-neutral (WS11, C10): the parsed ``.drawio`` carries no
    semantic ``kind`` (``account`` / ``vpc``), but nesting is a reliable proxy
    for the outer/inner distinction the Legend names.

    * ``has_outer`` — at least one Boundary container is drawn, so a stack
      Boundary ("Outer boundary") exists on the canvas.
    * ``has_inner`` — at least one Boundary container is drawn strictly INSIDE
      another Boundary container, so a Network Boundary ("Inner boundary") is on
      the canvas. An account that wraps a VPC (``account ⊃ vpc``) has one; an
      account-only context diagram, or a set of sibling region boxes (the HA
      summaries), has none.

    A box is "strictly inside" another when it is contained and the two are not
    the same box (equal boxes are not nesting). Containment is border-inclusive,
    matching :func:`_box_inside`.
    """
    boxes = list(geo.containers.items())
    has_outer = len(boxes) > 0
    has_inner = False
    for cid, inner in boxes:
        for oid, outer in boxes:
            if cid == oid:
                continue
            if (
                outer.x <= inner.x
                and inner.right <= outer.right
                and outer.y <= inner.y
                and inner.bottom <= outer.bottom
                and (outer.w * outer.h) > (inner.w * inner.h)
            ):
                has_inner = True
                break
        if has_inner:
            break
    return has_outer, has_inner


def check_legend_boundary_coverage(
    geo: DiagramGeometry,
    legend_lines: Sequence[str],
    drawn_kinds: set[str] | None = None,
) -> list[str]:
    """Return the Legend boundary lines that name a boundary NOT drawn (WS11, C10).

    The Mandatory Legend Block names the outer/inner boundary only when that
    boundary is actually on the canvas (diagram-standards →
    ``legend_lines_for``). A Legend that lists ``Inner boundary = Network
    Boundary …`` on a diagram that draws no nested (network) boundary — e.g. an
    account-only context diagram — describes something the reader cannot find
    (SEP 01/04 before this fix). The mirror holds for ``Outer boundary``.

    The outer/inner check is pure, provider-neutral and structural: the drawn
    boundaries are read from the nesting of the parsed container boxes
    (:func:`_container_nesting`), and a legend line is an outer/inner-boundary
    line when its text before ``=``, casefolded and stripped, starts with
    ``outer boundary`` / ``inner boundary``.

    1.13.0 phase 3 item 17 (F5): when ``drawn_kinds`` is supplied (the set of
    container KIND names actually drawn, classified by the caller against the
    provider mapping via :func:`classify_container_kinds`), a Legend line that
    NAMES a Region / Availability Zone / Subnet which is not among the drawn
    kinds is also flagged — the 08 pre-fix Legend "Account > Region > VPC" with
    no Region box on the canvas. This half is precision-first: it runs only when
    the caller could classify the drawn containers (``drawn_kinds is not None``);
    an unrecognised-style diagram passes ``None`` and only the outer/inner check
    runs (unchanged). Returns the offending legend line(s), empty when the
    Legend is consistent with what is drawn. WARNING in the ruleset."""
    if not legend_lines:
        return []
    has_outer, has_inner = _container_nesting(geo)
    out: list[str] = []
    # Named-kind phrases → the container kind(s) that satisfy them. A line
    # mentioning the word anywhere (not only before ``=``) is enough: a reader
    # scanning the Legend expects to find that level drawn.
    _KIND_WORDS = (
        ("availability zone", {"availability_domain", "az"}),
        (" az ", {"availability_domain", "az"}),
        ("region", {"region"}),
        ("subnet", {"subnet", "public_subnet"}),
    )
    for raw in legend_lines:
        line = str(raw).strip()
        head = line.split("=", 1)[0].strip().casefold()
        if head.startswith("outer boundary") and not has_outer:
            out.append(line)
            continue
        if head.startswith("inner boundary") and not has_inner:
            out.append(line)
            continue
        if drawn_kinds is None:
            continue
        low = f" {line.casefold()} "
        for phrase, kinds in _KIND_WORDS:
            if phrase in low and not (kinds & drawn_kinds):
                out.append(line)
                break
    # Preserve first-seen order, de-duplicated.
    seen: set[str] = set()
    ordered: list[str] = []
    for line in out:
        if line not in seen:
            seen.add(line)
            ordered.append(line)
    return ordered
