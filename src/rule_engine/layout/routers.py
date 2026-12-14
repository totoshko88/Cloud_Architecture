"""Edge classification and per-class routing (Req 7).

This module is the routers slice of the ``layout/`` package split
(scored-router release 1.8.0, Phase A, task 1.2). It holds :func:`classify_edge`,
the five per-class routers (:func:`route_straight`, :func:`route_spine`,
:func:`route_fan_out_row`, :func:`route_cross_region`, :func:`route_back_edge`),
the :data:`ROUTERS` dispatch table and :func:`route_edge`, the whole-row
lane-side decision (:func:`decide_lane_sides`) and every routing helper —
relocated **verbatim** from ``layout_engine.py``, so ``layout_engine`` (which
re-imports them) resolves every router symbol with no caller edit.

This is a **behavior-preserving mechanical relocation**: every symbol name,
default and body is identical to its pre-split definition.

Dependencies, all leaf or already-defined by import time (no cycle):

* canonical constants + geometry helpers from :mod:`rule_engine.diagram_layout`
  / :mod:`rule_engine.geometry`;
* the model types (:class:`EdgeSpec`, :data:`Contact`, :data:`Point`) from
  :mod:`rule_engine.layout.model`;
* the two exit-band quarter constants (:data:`_UPPER_QUARTER`,
  :data:`_LOWER_QUARTER`) from :mod:`rule_engine.layout.contacts`;
* :class:`CorridorExhaustedError` from :mod:`rule_engine.layout.corridors`;
* two base symbols still living in ``layout_engine`` — :class:`SpecError` and
  :func:`_snap` — imported back by name (``layout_engine`` defines both before
  it imports this module).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping

try:  # package-relative import when used as ``rule_engine.layout.routers``
    from ..diagram_layout import COL_STEP, CONTAINER_PAD, GRID, ICON_SIZE, ROW_STEP, STAIR_STEP  # noqa: F401
    from ..geometry import (
        CONTAINER_LABEL_BAND,
        LABEL_BAND,
        RAIL_CLEARANCE,
        RAIL_MIN_SPAN,
        Box,
        segment_crosses_box,
    )
    from .base import REGION_GAP, SpecError, _snap, col_step, region_gap, row_step
    from .contacts import _LOWER_QUARTER, _UPPER_QUARTER
    from .corridors import CorridorAllocator, CorridorExhaustedError
    from .model import Contact, DiagramSpec, EdgeSpec, Point
except ImportError:  # pragma: no cover - fallback for flat-module execution
    from diagram_layout import COL_STEP, CONTAINER_PAD, GRID, ICON_SIZE, STAIR_STEP  # type: ignore[no-redef]
    from geometry import (  # type: ignore[no-redef]
        CONTAINER_LABEL_BAND,
        LABEL_BAND,
        RAIL_CLEARANCE,
        RAIL_MIN_SPAN,
        Box,
        segment_crosses_box,
    )
    from layout.base import REGION_GAP, SpecError, _snap, col_step, region_gap, row_step  # type: ignore[no-redef]
    from layout.contacts import _LOWER_QUARTER, _UPPER_QUARTER  # type: ignore[no-redef]
    from layout.corridors import CorridorAllocator, CorridorExhaustedError  # type: ignore[no-redef]
    from layout.model import Contact, DiagramSpec, EdgeSpec, Point  # type: ignore[no-redef]


EDGE_KINDS = ("straight", "spine", "fan-out-row", "cross-region", "back-edge")

#: A rightward source→target separation at or beyond this distance reads as a
#: *cross-region* hop (A→B) rather than an in-region same-row fan-out. It must
#: sit **above** the widest in-region fan-out span and **below** the region-B
#: offset: with 4-column bands an in-region fan-out spans up to 3·COL_STEP (660),
#: while region B is region-A-extent + REGION_GAP away (~1180). ``REGION_GAP +
#: 2·COL_STEP`` (880) lands cleanly between them, so a 3-column in-region fan-out
#: (e.g. app→objstore) is NOT mistaken for a cross-region hop. Genuine
#: cross-region edges are additionally declared via ``kind_hint`` in the spec.
#: Retained as the canonical module constant for API/back-compat (re-exported by
#: ``layout_engine`` and referenced by tests); the DEFAULT value, equal to
#: ``REGION_GAP + 2 * COL_STEP``.
CROSS_REGION_SPAN = REGION_GAP + 2 * COL_STEP


#: Active cross-region threshold. Scales with the live steps (Theme 36) —
#: resolved per ``layout()`` call, not at import — so a widened spec's region
#: classifier tracks its wider grid. Equal to :data:`CROSS_REGION_SPAN` under the
#: default (unwidened) spacing.
def _cross_region_span() -> int:
    return region_gap() + 2 * col_step()


class UnclassifiableEdgeError(ValueError):
    """Raised when an edge matches none of the five :data:`EDGE_KINDS`.

    The engine covers exactly the classes present in the HA diagrams; an edge
    that classifies as none raises rather than emitting a guessed route
    (fail-honest, Req 7.1 / design.md scope guard). The message names the edge
    and the source/target geometry so the gap is actionable."""


class CoincidentNodesError(UnclassifiableEdgeError):
    """An edge whose two endpoints occupy the SAME placed position (1.13.0 phase
    3 item 19, F11).

    A subtype of :class:`UnclassifiableEdgeError` for the ``dx == dy == 0`` case:
    the edge is not an unknown route *class*, its two nodes simply coincide
    (lane/region/slot/sub resolved to one point via some path the duplicate-slot
    key did not catch — the SEP 08 IGW at slot 9 that landed on the public-subnet
    EC2). ``layout()`` catches this subtype and re-raises it as a
    :class:`~rule_engine.layout.base.SpecError` naming both nodes, so the author
    gets "give one a different slot / sub" rather than an internal routing error.
    """


def _same_row(a: Box, b: Box) -> bool:
    """True when two boxes share a row (equal top edge)."""
    return a.y == b.y


def classify_edge(edge: EdgeSpec, placed: dict[str, Box]) -> str:
    """Classify ``edge`` into one of the five :data:`EDGE_KINDS` (Req 7.1).

    Classification is pure geometry from the source/target boxes, applied in a
    fixed priority order so it is deterministic:

    1. ``back-edge`` — the target's column is **left of** the source
       (``target.x < source.x``): the edge must loop out the right and re-enter
       the target's left (Req 7.6). Checked first because a left-ward target is
       a back-edge regardless of row.
    2. ``straight`` — the target sits **directly opposite on the same row**, to
       the right and adjacent (one column step), with nothing between: a single
       centred segment (Req 7.2).
    3. ``cross-region`` — the target is **far** to the right (≥
       :data:`CROSS_REGION_SPAN`) on roughly the same tier: a region A→B hop
       that rises into its own over-row corridor and enters the target's top
       (Req 7.5).
    4. ``fan-out-row`` — the target is on the **same row**, to the right, but not
       adjacent (a later column on the row): the source fans out to several
       same-row targets, each in its own below-row lane (Req 7.4).
    5. ``spine`` — otherwise a tier hop within a region (a different row, to the
       right or same column-ish): route through a side corridor beside the
       column into the target's near face (Req 7.3).

    An ``edge.kind_hint`` that names a valid kind overrides the derivation
    (design.md — an optional hint, never a coordinate). An edge matching none of
    the five raises :class:`UnclassifiableEdgeError` (Req 7.1 scope guard).
    """
    if edge.kind_hint is not None:
        if edge.kind_hint not in EDGE_KINDS:
            raise UnclassifiableEdgeError(
                f"edge {edge.id!r} declares unknown kind_hint {edge.kind_hint!r}; "
                f"kind must be one of {EDGE_KINDS}"
            )
        return edge.kind_hint

    src = placed[edge.source]
    tgt = placed[edge.target]
    dx = tgt.x - src.x
    dy = tgt.y - src.y

    # 1. back-edge: target column strictly left of the source.
    if dx < 0:
        return "back-edge"

    # 2. straight: same row, adjacent to the right, nothing between.
    if _same_row(src, tgt) and 0 < dx <= col_step() + src.w:
        return "straight"

    # 2b. (1.10.6) straight at ANY distance: same row, and no other icon stands
    #     on the run between the two faces. A level hop with a clear row is one
    #     segment however far it goes; classifying it ``fan-out-row`` only because
    #     the target is two columns away sent it up into a lane and back down for
    #     nothing (GCP ``api-gateway → pubsub-events``: three corners around empty
    #     canvas). A run with an icon in the way stays a fan-out (or cross-region).
    if (
        _same_row(src, tgt)
        and dx > 0
        and not any(
            nid not in (edge.source, edge.target)
            and b.x < tgt.x
            and b.right > src.right
            and b.y < src.bottom
            and b.bottom > src.y
            for nid, b in placed.items()
        )
    ):
        return "straight"

    # 3. cross-region: a large rightward hop at roughly the same tier — but
    #    never between two nodes the spec places in ONE region (1.10.3: a zone
    #    app feeding the regional object store column is long, not cross-region).
    if dx >= _cross_region_span() and abs(dy) <= row_step() and edge.same_region is not True:
        return "cross-region"

    # 4. fan-out-row: same row, to the right, but not adjacent.
    if _same_row(src, tgt) and dx > 0:
        return "fan-out-row"

    # 4b. (1.10.3) An UPWARD hop to the right — a zone's app writing the
    # regional object store that stands on a higher row — is a fan-out: it runs
    # in the SOURCE row's own below-row lane, clear of that row's icons, and
    # turns up in the gap before the target into its left face. The spine's
    # side corridor was built for DESCENDING tiers and cut straight across the
    # rows in between (``knee-through-db``).
    if dy < 0 and dx > 0:
        return "fan-out-row"

    # 5. spine: a tier hop within a region (different row, rightward/near column).
    if dy != 0 and dx >= 0:
        return "spine"

    # 1.13.0 phase 3 item 19: dx == dy == 0 means the two endpoints occupy the
    # same placed position (lane/region/slot/sub coincide via some path the
    # duplicate-slot key did not catch — the SEP 08 IGW at slot 9 that landed on
    # the public-subnet EC2). That is a spec authoring mistake, not an
    # unroutable edge class; the caller re-raises it as a SpecError naming both
    # nodes. The dedicated subtype lets the caller catch exactly this case.
    if dx == 0 and dy == 0:
        raise CoincidentNodesError(
            f"edge {edge.id!r}: nodes {edge.source!r} and {edge.target!r} "
            f"occupy the same position (lane/region/slot/sub coincide)"
        )
    raise UnclassifiableEdgeError(
        f"edge {edge.id!r} ({edge.source!r}->{edge.target!r}) matches no known "
        f"edge class (dx={dx}, dy={dy}); classes are {EDGE_KINDS}"
    )


# -- routing helpers --------------------------------------------------------


def _contact_point(box: Box, contact: Contact) -> Point:
    """Return the absolute ``(x, y)`` of a unit-square ``contact`` on ``box``."""
    fx, fy = contact
    return (box.x + fx * box.w, box.y + fy * box.h)


def _grid_contact(box: Box, contact: Contact) -> Contact:
    """Return ``contact`` adjusted so its ABSOLUTE point lands on the grid.

    An icon is 78px, so a face-centre fraction (0.5) resolves to ``x0+39`` — off
    the 10-grid — while routed waypoints are grid-snapped. That 1px mismatch is
    what skewed every arrowhead. Snapping the *fraction* so the absolute contact
    equals ``_snap(x0 + f·78)`` makes the arrow land exactly where the final
    grid-aligned waypoint sits: no kink, and every waypoint stays on the grid.
    The fraction is nudged by at most ~half a grid step, so the contact stays on
    the same face band (0.5 → ~0.513), preserving the directional contract and
    the distinct-exit spread."""
    fx, fy = contact
    ax = box.x + fx * box.w
    ay = box.y + fy * box.h
    nfx = (_snap(ax) - box.x) / box.w if box.w else fx
    nfy = (_snap(ay) - box.y) / box.h if box.h else fy
    return (nfx, nfy)


def _obstacles_between(p: Point, q: Point, obstacles: list[Box]) -> list[Box]:
    """Return the obstacle boxes a straight ``p``→``q`` run would cross.

    Uses the **same** segment-sampling predicate the ``check_edge_routing``
    validator uses (:func:`geometry.segment_crosses_box`), so the router's
    obstacle test and the acceptance oracle agree by construction (Req 7.7)."""
    return [b for b in obstacles if segment_crosses_box(p, q, b)]


def _relevant_obstacles(edge: EdgeSpec, obstacles: list[Box]) -> list[Box]:
    """Drop the edge's own endpoints from the obstacle set."""
    return [b for b in obstacles if b.id not in (edge.source, edge.target)]


def route_straight(
    edge: EdgeSpec,
    exit_pt: Contact,
    entry_pt: Contact,
    allocator: CorridorAllocator,
    obstacles: list[Box],
) -> list[Point]:
    """Route a ``straight`` edge as a single centred segment (Req 7.2).

    A straight edge connects a directly-opposite adjacent target, so no
    intermediate waypoint is needed: draw.io draws the orthogonal segment from
    the pinned exit to the pinned entry. Returns ``[]`` (no interior waypoints)
    — the empty list *is* the single centred segment. The caller supplies the
    placed boxes only to assert the run crosses nothing (it cannot, by the
    adjacency precondition)."""
    return []


def _stair_first_waypoint(src: Box, exit_pt: Contact, toward_down: bool) -> Point:
    """Return the first stair waypoint: a PURELY HORIZONTAL step off the exit.

    The stair rule (diagram-standards): step one grid corridor off the glyph
    **before** turning. The step-out must be **horizontal only** — it keeps the
    exit's own ``y`` and moves ``x`` right — so the first segment leaves the
    right face straight (not a diagonal), and the arrow/stub is not skewed at the
    glyph (the "перекошена стрілка" defect). The *next* waypoint (the corridor
    drop, set by each router) then moves ``y``, so the two waypoints together
    form a clean right-angle stair with neither axis collapsing.

    ``toward_down`` is retained for signature stability but no longer nudges
    ``y`` (that nudge is what skewed the stub); the vertical turn happens at the
    router's corridor waypoint instead. The exit ``y`` is grid-aligned because
    the contact fraction is grid-resolving (:func:`_grid_contact`), so the
    horizontal step-out is level and stays on the grid."""
    ex, ey = _contact_point(src, exit_pt)
    return (_snap(ex + GRID), _snap(ey))


def _gap_column_x(allocator: CorridorAllocator, src: Box, edge_id: str) -> float:
    """Allocate a distinct vertical-corridor x in the gap right of ``src``.

    Every vertical leg (a spine drop, or a fan-out / cross-region step-out) that
    runs in the gap immediately right of a source column takes a line from the
    SAME physical gap namespace (``vcol:<gap-left-x>``), so unrelated vertical
    runs in one gap land on DISTINCT grid lines instead of all defaulting to
    ``src_right + GRID`` and merging. This is what keeps a tier-skipping spine
    (e.g. lb→app-az2) off the fan-out step-out lanes in the same gap without any
    repair pass (``check_corridor_sharing`` clean by construction)."""
    gap_left = int(src.right)
    gap_low, gap_high = allocator.column_gap(src.x, src.x + col_step())
    return _snap(_allocate_or_first(allocator, f"vcol:{gap_left}", gap_low, gap_high))


def _straddling_container(src: Box, tgt: Box, containers: dict[str, Box] | None) -> Box | None:
    """Return the container ``src`` is inside but ``tgt`` is NOT (or vice-versa).

    That is the box a src↔tgt edge must skirt: an edge between an in-VPC node and
    a regional node outside the VPC must not run through the VPC interior
    (``edge-crosses-container``). Returns the smallest such straddled container,
    or ``None`` when both endpoints share every container (an ordinary in-box
    edge)."""
    if not containers:
        return None

    def _inside(b: Box, c: Box) -> bool:
        return c.x <= b.x and b.right <= c.right and c.y <= b.y and b.bottom <= c.bottom

    # A container that CONTAINS an endpoint is one the edge legitimately enters
    # or leaves (crossing its border on that node's side is correct). The box the
    # edge must SKIRT is one that contains NEITHER endpoint yet lies between them
    # on the axis separating them — an obstacle, not a home.
    best: Box | None = None
    for c in containers.values():
        if _inside(src, c) or _inside(tgt, c):
            continue
        lo_x, hi_x = min(src.x, tgt.x), max(src.right, tgt.right)
        lo_y, hi_y = min(src.y, tgt.y), max(src.bottom, tgt.bottom)
        # It is an obstacle only if it overlaps the bounding span of the two ends.
        if c.right <= lo_x or c.x >= hi_x or c.bottom <= lo_y or c.y >= hi_y:
            continue
        if best is None or (c.right - c.x) < (best.right - best.x):
            best = c
    return best


def _inter_container_gap_x(src: Box, tgt: Box, containers: dict[str, Box] | None) -> float | None:
    """Return a vertical-corridor x in the gap OUTSIDE the container an edge
    straddles, on the side facing the target — so the run turns beside the box
    rather than through it. ``None`` when the edge straddles no container."""
    box = _straddling_container(src, tgt, containers)
    if box is None:
        return None
    # Target to the right of the box → gap just past its right edge; to the left
    # → gap just before its left edge. Half a grid-column into the gap.
    if tgt.x >= box.right:
        return _snap(box.right + (col_step() - ICON_SIZE) // 2)
    return _snap(box.x - (col_step() - ICON_SIZE) // 2)


def _enclosing_container(box: Box, containers: dict[str, Box] | None) -> Box | None:
    """Return the SMALLEST container that fully encloses ``box`` (or ``None``)."""
    if not containers:
        return None
    best: Box | None = None
    for c in containers.values():
        if c.x <= box.x and c.y <= box.y and box.right <= c.right and box.bottom <= c.bottom:
            if best is None or (c.right - c.x) < (best.right - best.x):
                best = c
    return best


def _outermost_container(
    box: Box, containers: dict[str, Box] | None, exclude: Box | None = None
) -> Box | None:
    """Return the WIDEST container enclosing ``box`` but NOT ``exclude`` (or ``None``).

    For a cross-region hop this resolves to the source's own region container
    (its VPC): the account box encloses BOTH endpoints, so excluding a box in the
    other region drops it, leaving the widest region-local container. Used to
    push a region-rightmost source's exit stub clear of every box it sits in
    before the hop turns toward its lane (marker 11)."""
    if not containers:
        return None
    best: Box | None = None
    for c in containers.values():
        if not (c.x <= box.x and c.y <= box.y and box.right <= c.right and box.bottom <= c.bottom):
            continue
        if exclude is not None and (c.x <= exclude.x and exclude.right <= c.right):
            continue  # also encloses the excluded box → the shared account, skip
        if best is None or (c.right - c.x) > (best.right - best.x):
            best = c
    return best


def _free_left_corridor_x(
    src: Box,
    tgt: Box,
    obstacles: list[Box],
    containers: dict[str, Box] | None,
    edge_id: str,
) -> float | None:
    """Return a LEFT-side corridor x for a vertical tier-skip, or ``None``.

    Generalises the reviewer's hand-route (edge 4): when a source fans down to a
    target in the SAME COLUMN but past an intermediate node, route the vertical
    in the gap to the **left** of the column and enter the target's LEFT face —
    shorter and cleaner than a right corridor that must step back across the
    column. Only returned when that left gap is genuinely usable:

    * source and target share a column (``src.x == tgt.x``);
    * the enclosing container leaves >= one GRID step between its left edge and
      the column (``col_x - container_left >= 2*GRID``, room for a corridor with
      padding);
    * no OTHER node occupies that corridor's vertical span in the left gap.

    The corridor x is placed midway in the left gap, snapped to the grid. When
    any condition fails (no room, an obstacle in the gap, no container) it
    returns ``None`` and the caller falls back to the default right corridor +
    top entry — so a dense/edge-hugging layout is never forced into a left rail."""
    if abs(src.x - tgt.x) > 1e-9:
        return None
    # Use the SOURCE's enclosing container: the corridor runs from the source
    # (in the VPC service row, above the AZ boxes) down into the target, so it
    # must live in the VPC's left gap — the widest usable gap — not a narrow AZ
    # inset. Fall back to the target's container, then the canvas.
    container = _enclosing_container(src, containers) or _enclosing_container(tgt, containers)
    left_edge = container.x if container is not None else 0.0
    gap = src.x - left_edge
    if gap < 2 * GRID:
        return None  # no room for a left corridor with padding
    # Place the corridor MIDWAY in the left gap (v1.6.0), clamped to stay >= one
    # GRID inside both the container edge and the node column.
    #
    # The docstring above has always said "midway", but the code took
    # ``src.x - GRID`` — the lane NEAREST the column. On the HA landscape that put
    # the tier-skip vertical 10px from ``app_a1``/``api_a1``'s left border, where a
    # 540px run reads as a second rail beside the icons — the very defect
    # diagram-standards forbids ("no long vertical run parallel to a node column"),
    # and one a reviewer corrected by hand. Centring maximises the clearance to the
    # nearest border on either side (30px instead of 10px in that gap) and is what
    # the function always claimed to do.
    centre = (left_edge + src.x) / 2.0
    lo_x, hi_x = _snap(left_edge + GRID), _snap(src.x - GRID)
    corridor_x = _snap(min(max(centre, lo_x), hi_x))
    # v1.6.0: never land ON a container border. A long vertical that coincides with
    # a nested box's edge reads as part of that edge ("a line riding along a box
    # border reads as part of the border" — diagram-standards), and the centred
    # lane in a VPC's left gap lands exactly on the nested AZ box's left edge,
    # because both are derived from the same column. Step to the nearest grid line
    # in the gap that clears every container border by one grid step, preferring
    # the smallest move so the lane stays as centred as it can be.
    lo, hi = min(src.y, tgt.y), max(src.bottom, tgt.bottom)
    borders = [
        edge_x
        for c in (containers or {}).values()
        if not (c.bottom < lo or c.y > hi)
        for edge_x in (c.x, c.right)
    ]

    def _on_border(x: float) -> bool:
        return any(abs(x - b) < GRID for b in borders)

    if _on_border(corridor_x):
        candidates = sorted(
            (x for x in range(int(lo_x), int(hi_x) + 1, GRID) if not _on_border(x)),
            key=lambda x: (abs(x - corridor_x), x),
        )
        if candidates:
            corridor_x = candidates[0]
    # The corridor must clear every OTHER node's box: reject only when a node's
    # actual box (not a padded halo) sits on the corridor line within the run.
    for b in obstacles:
        if b.id in (src.id, tgt.id):
            continue
        if b.x <= corridor_x <= b.right and not (b.bottom < lo or b.y > hi):
            return None  # an icon actually sits on the left corridor's path
    return corridor_x


def _fanout_above_row(
    src: Box,
    obstacles: list[Box],
    containers: dict[str, Box] | None,
) -> bool:
    """True when a ``fan-out-row`` hop from ``src`` belongs in the ABOVE-row lane.

    A fan-out hop has to leave its row, run across, and come back — the question
    is which side of the row it runs on. The default has always been *below*, but
    the band **above** a container's first row is free **by construction**: the
    only thing between a container's caption strip and its topmost icons is
    padding, and nothing is ever placed there. The band *below* a row is the
    opposite — it is where the next tier's spine drops, the nested AZ boxes and
    their captions all live, so a hop routed there dips through other structure
    and needs the caption-avoidance machinery to stay legal.

    So: when ``src`` sits in the **topmost row inside its enclosing container**,
    the hop runs above the row. The predicate is exactly that — no node in the
    same container sits on a higher row — which makes the lane free without
    having to prove it, and is cheap and pure enough to be evaluated twice (the
    pipeline needs it to pick the exit band, the router to pick the lane).

    Returns ``False`` when there is no enclosing container, when the caption
    strip leaves no room for a lane with padding, or when any container-mate sits
    higher — in which case the caller keeps the below-row lane.

    (This reproduces both lane moves in the reviewer's hand-route of the AWS HA
    landscape: ``WAF -> CDN`` in the account edge tier and
    ``app -> object-store`` in the first AZ row, each lifted out of the crowded
    below-row band into the empty lane above.)
    """
    container = _enclosing_container(src, containers)
    if container is None:
        return False
    lane_low = container.y + CONTAINER_LABEL_BAND
    if src.y - lane_low < 2 * GRID:
        return False  # caption strip leaves no room for a lane with padding
    for b in obstacles:
        if b.id == src.id:
            continue
        if b.y < src.y and _box_contains(container, b):
            return False  # a higher row in this container → the band is not free
    return True


def route_spine(
    edge: EdgeSpec,
    exit_pt: Contact,
    entry_pt: Contact,
    allocator: CorridorAllocator,
    obstacles: list[Box],
    containers: dict[str, Box] | None = None,
) -> list[Point]:
    """Route a ``spine`` tier hop through a side corridor beside the column (Req 7.3).

    Shape: exit the source's right, step one ``GRID`` into the inter-column gap
    (the stair), drop in a corridor **beside** the node column (never straight
    down the column), then turn into the target's near face. The vertical drop x
    is an allocated corridor line in the gap immediately right of the source
    column, so the run clears the icons stacked in that column and stays distinct
    from any fan-out step-out sharing that gap.

    **Adaptive left corridor (v1.5.1).** When the target sits in the SAME COLUMN
    past an intermediate node and the column's LEFT gap is free
    (:func:`_free_left_corridor_x`), the run instead drops in the **left**
    corridor and enters the target's **LEFT** face — the reviewer's hand-route
    for edge 4 (lb→app-az2), shorter than a right corridor that must step back
    across the column. Both a left entry and a top entry are contract-legal, so
    ``edge-direction`` is unaffected; the left route is taken only when the gap
    is genuinely usable, else it falls back to the right-corridor + top entry."""
    src = obstacle_box(edge.source, obstacles)
    tgt = obstacle_box(edge.target, obstacles)
    others = _relevant_obstacles(edge, obstacles)

    # Straight vertical drop (Exception I, compact flow): a bottom-centre exit
    # into a top-centre entry on the same column is a single clean vertical —
    # no side corridor, no hook. draw.io draws the orthogonal segment between the
    # two pinned contacts, so no interior waypoints are needed.
    if exit_pt[1] >= 1.0 and entry_pt[1] <= 0.0 and abs(src.x - tgt.x) < 1e-9:
        return []

    # SYS-A mostly-below drop (1.11.0, G37): a bottom-centre exit into a
    # top-centre entry whose target is below but NOT in the exact same column
    # (:func:`contacts._box_mostly_below` cleared it — within half a column step
    # and the drop column free of any other icon). Draw the owner's straight
    # descent as a clean DROP-then-STEP-then-DROP: fall straight from the source's
    # bottom-centre, step across ABOVE the target in the inter-row gap, then
    # descend into its top-centre. No side corridor and no stair past the glyph —
    # the small horizontal lean the owner expects for "ціль знизу ⇒ вниз". GUARD 1
    # (nothing in the column) is already assured by the caller, so the straight
    # legs cross no icon.
    if exit_pt[1] >= 1.0 and entry_pt[1] <= 0.0 and abs(src.x - tgt.x) >= 1e-9:
        exit_src = _contact_point(src, exit_pt)
        entry_top = _contact_point(tgt, entry_pt)
        step_y = _snap(entry_top[1] - GRID)  # one grid above the target top
        waypoints: list[Point] = [
            (_snap(exit_src[0]), step_y),  # drop in the source's bottom column
            (_snap(entry_top[0]), step_y),  # step across above the target
        ]
        waypoints = _dedupe_axis_collapse(waypoints, waypoints[0])
        route = [exit_src] + waypoints + [entry_top]
        route = _detour_clockwise_if_blocked(route, others)
        return _interior_waypoints(route)

    # Level-run shortcut (wave-4 ITEM 4b): a spine whose SOURCE right-face exit
    # and TARGET left-face entry already resolve to the SAME absolute y, and
    # whose direct horizontal crosses no unrelated icon, is a straight single
    # segment — not a side-corridor jog. This fires when two nodes are classed
    # `spine` only because their ICON TOPS differ by a few px (a band-packing
    # quirk, e.g. a VPC data column sitting 20px above the workers column) while
    # their contact rows coincide, so the router otherwise jogged up to a lane
    # and back for nothing. Guarded on a right→left contract and a clear run, so
    # a genuine tier hop (contacts on different rows, or an icon in the way)
    # falls through to the side-corridor route below. Returns [] (the single
    # centred segment draw.io draws between the two pinned contacts).
    exit_abs = _contact_point(src, exit_pt)
    entry_abs = _contact_point(tgt, entry_pt)
    if (
        exit_pt[0] is not None
        and exit_pt[0] >= 1.0
        and entry_pt[0] is not None
        and entry_pt[0] <= 0.0
        and tgt.x > src.x
        and abs(exit_abs[1] - entry_abs[1]) < 1e-9
        and not _obstacles_between(exit_abs, entry_abs, others)
    ):
        return []

    # Adaptive LEFT corridor for a same-column tier-skip past an intermediate
    # node (edge-4 generalisation). The caller (_place_and_route) pins a bottom
    # exit + LEFT entry when the left gap is free; honour that here by dropping
    # in the left corridor into the target's left face. Guarded on the pinned
    # contacts AND a re-check that the left gap is usable, so a caller that did
    # not set this shape falls through to the default right-corridor route.
    bottom_exit = exit_pt[1] >= 1.0
    left_entry = entry_pt[0] is not None and entry_pt[0] <= 0.0
    left_x = _free_left_corridor_x(src, tgt, others, containers, edge.id)
    if bottom_exit and left_entry and left_x is not None:
        exit_src = _contact_point(src, exit_pt)
        entry_left = _contact_point(tgt, entry_pt)
        turn_y = _snap(entry_left[1])
        waypoints = [
            (_snap(exit_src[0]), _snap(src.bottom + GRID)),  # step down off the glyph
            (left_x, _snap(src.bottom + GRID)),  # into the left corridor
            (left_x, turn_y),  # drop to the target row
            (
                _snap(entry_left[0] - STAIR_STEP),
                turn_y,
            ),  # standardized approach: step in one stair (30px)
        ]
        waypoints = _dedupe_axis_collapse(waypoints, waypoints[0])
        route = [exit_src] + waypoints + [entry_left]
        route = _detour_clockwise_if_blocked(route, others)
        return _interior_waypoints(route)

    entry = _contact_point(tgt, entry_pt)
    down = tgt.y >= src.y
    first = _stair_first_waypoint(src, exit_pt, toward_down=down)

    # 1.10.3: a spine straddling a container -- api -> queue, from the account
    # edge row down into the regional column, both OUTSIDE the VPC between them
    # -- drops in the vertical gap BESIDE the straddled box (on the target side),
    # so the long vertical never runs through the box interior
    # (edge-crosses-container). Scoped so an ordinary in-box spine is untouched.
    straddle_x = _inter_container_gap_x(src, tgt, containers)
    _tgt_box = _enclosing_container(tgt, containers)
    if (
        straddle_x is not None
        and exit_pt[1] is not None
        and exit_pt[1] < 1.0
        and not (_tgt_box is not None and _box_contains(_tgt_box, src))
    ):
        ey = _snap(entry[1])
        top_entry = entry_pt[1] is not None and entry_pt[1] <= 0.0
        approach = _snap(entry[0]) if top_entry else _snap(tgt.x - (col_step() - ICON_SIZE) // 2)
        waypoints = _dedupe_axis_collapse(
            [(straddle_x, _snap(first[1])), (straddle_x, ey), (approach, ey)], first
        )
        route = (
            [_contact_point(src, exit_pt), (_snap(first[0]), _snap(first[1]))] + waypoints + [entry]
        )
        route = _detour_clockwise_if_blocked(route, others)
        return _interior_waypoints(route)

    # Side corridor x: an allocated grid line in the gap right of the source,
    # shared with every other vertical leg in that gap (see _gap_column_x).
    corridor_x = _gap_column_x(allocator, src, edge.id)
    # Theme 38a: keep the drop corridor off a NEIGHBOURING icon's footprint. The
    # allocated lane can land ~2px from a stacked glyph in the gap column (03-e2
    # beside SSM+KMS, a RAIL_CLEARANCE defect); nudge it to the nearest grid line
    # in the SAME gap (right of src, before the next column) that clears every
    # unrelated icon over the drop span. A route that already clears is untouched
    # (byte-inert); if nothing in the gap does better the lane stays put.
    _drop_lo, _drop_hi = _snap(first[1]), _snap(entry[1])
    corridor_x = _nudge_clear_of_icons(
        corridor_x,
        _drop_lo,
        _drop_hi,
        others,
        (src.id, tgt.id),
        src.right + GRID,
        src.x + col_step() - GRID,
    )
    # The stair's first waypoint moves onto the same allocated corridor x, so the
    # vertical leg and its step-out are one line (no doubled stub).
    first = (corridor_x, first[1])

    # Rule E: step INTO the target's corridor before entering its face — mirror
    # of the exit stair. A TOP entry (spine descending into a target below):
    # drop the corridor to one grid step above the target, step across to the
    # target's centre x, then descend into the top. A LEFT entry: drop to the
    # entry row, then run across into the left face.
    top_entry = entry_pt[1] <= 0.0
    if top_entry:
        # Approach lane above the TARGET's row, ALLOCATED from the same
        # ``hcorr-above:<row>`` namespace every long-haul corridor uses (v1.6.0).
        # It used to be a hard-coded ``entry_y - GRID``, which is the first line of
        # that band — so a cross-region or fan-out run that legitimately allocated
        # the same line ended up sharing the corridor with this step-across
        # (``l9``x``l10``). Allocating it makes the lane distinct by construction.
        band_lo, band_hi = _hcorridor_band(edge, tgt, tgt, False, containers)
        step_y = _snap(_allocate_or_first(allocator, f"hcorr-above:{int(tgt.y)}", band_lo, band_hi))
        waypoints = [
            first,
            (corridor_x, step_y),  # drop in the side corridor
            (_snap(entry[0]), step_y),  # step across above the target
            (_snap(entry[0]), _snap(entry[1])),  # descend into the top face
        ]
    else:
        turn_y = _snap(entry[1])
        waypoints = [first, (corridor_x, first[1]), (corridor_x, turn_y)]
    waypoints = _dedupe_axis_collapse(waypoints, first)

    route = [_contact_point(src, exit_pt)] + waypoints + [entry]
    route = _detour_clockwise_if_blocked(route, others)
    return _interior_waypoints(route)


def route_fan_out_row(
    edge: EdgeSpec,
    exit_pt: Contact,
    entry_pt: Contact,
    allocator: CorridorAllocator,
    obstacles: list[Box],
    containers: dict[str, Box] | None = None,
    lane_above: bool | None = None,
    lift_over: bool = False,
) -> list[Point]:
    """Route a ``fan-out-row`` edge in its own off-row lane (Req 7.4).

    Shape (right exit, the default): exit the source right (the stair moves both
    axes), step one ``GRID`` into an off-row corridor allocated for this edge, run
    across **clear of the row** to the gap immediately left of the target, then
    turn back into the target's left face. Each fan-out edge takes its own lane so
    parallel runs never merge (``check_corridor_sharing`` clean).

    **Lane side (v1.6.0).** The lane runs **above** the row when the source sits
    in the topmost row of its container and **below** otherwise — see
    :func:`_fanout_above_row` for why the above-row band is the better lane when
    it exists. The pipeline reads the same predicate to pick the exit band
    (:func:`_place_and_route` step 2b4), so an above-lane hop leaves from the
    *upper* band and a below-lane hop from the *lower* one; the stub therefore
    always leaves toward the lane it will run in and never crosses a sibling on
    the way there.

    Shape (BOTTOM exit — the overflow-valve spill, v1.5.1): when the source's
    RIGHT face is over-connected, the pipeline (:func:`_place_and_route` step 1d)
    spills the farthest fan-out edge(s) onto the source's **bottom** face
    (``exit_pt[1] >= 1.0``) so the right face keeps at most two clean lanes.
    A bottom-exit fan-out honours that exit: it drops **straight down** from the
    bottom contact into its OWN below-row lane (no right-side stair — the stair
    would run rightward across the row and re-tangle with the right-face
    siblings, the exact defect the valve exists to remove), then proceeds like
    the normal fan-out — across below the row, up into the target's left face.
    The drawn polyline therefore starts by going *down* from the pinned bottom
    contact, so the stored ``exit`` matches where the polyline actually begins
    (no exit/route mismatch).

    Shape (LIFT-OVER — the up-climb branch, 1.13.0 L3): ``lift_over`` routes the
    one branch of a single-hub fan-out whose target sits a row or more ABOVE the
    source. Its rise, laid amongst the descending siblings' nested turn columns,
    otherwise cuts their left-approach legs — the single-hub N-way fan-out
    crossing the finishing crossing-repair pass cannot clear (ENGINE-TODO L3).
    The lift-over exits right, steps into the gap column right of the source (the
    same ``step_x`` gap every fan-out step-out shares, which sits LEFT of every
    sibling's turn column), climbs that column to a lane ABOVE every node in the
    run's x-span, runs across that clear lane, and drops into the target's left
    face at its approach column. Rise left of the fan, cross above it: the climb
    never meets a descending sibling's corridor. Offered only as a scored
    :data:`~rule_engine.layout.variants.RoutePlan.LIFT_OVER` variant, so the
    solver commits it only when ``route_cost`` scores strictly fewer crossings
    (rule-based stays rank 0), keeping every shipped golden byte-identical."""
    src = obstacle_box(edge.source, obstacles)
    tgt = obstacle_box(edge.target, obstacles)
    others = _relevant_obstacles(edge, obstacles)

    entry = _contact_point(tgt, entry_pt)
    exit_abs = _contact_point(src, exit_pt)

    if lift_over:
        # The clear lane sits above every node whose x-span overlaps the run —
        # the whole fan, not just the climb target.
        x_lo = min(src.x, tgt.x)
        x_hi = max(src.right, tgt.right)
        top = min(src.y, tgt.y)
        for b in obstacles:
            if b.right < x_lo or b.x > x_hi:
                continue
            top = min(top, b.y)
        lane_y = _snap(top - 2 * GRID)
        # Step into the shared gap column right of the source (left of every
        # sibling turn column), climb to the clear lane, run across, and drop
        # into the target's left face at its approach column.
        step_x = _gap_column_x(allocator, src, edge.id)
        turn_x = _snap(tgt.x - (col_step() - ICON_SIZE) // 2)
        waypoints: list[Point] = [
            (step_x, _snap(exit_abs[1])),  # step out to the gap column
            (step_x, lane_y),  # climb to the clear lane
            (turn_x, lane_y),  # run across above the whole fan
            (turn_x, _snap(entry[1])),  # drop into the target's left face
        ]
        waypoints = _dedupe_axis_collapse(waypoints, waypoints[0])
        route = [exit_abs] + waypoints + [entry]
        route = _detour_clockwise_if_blocked(route, others)
        return _interior_waypoints(route)

    # Level-run shortcut (wave-4 ITEM 4b): a fan-out-row edge whose right-face
    # exit and left-face entry already resolve to the SAME absolute y, and whose
    # direct horizontal crosses no unrelated icon, is a straight single segment —
    # not an off-row lane jog. A node classed `fan-out-row` only because its
    # target's ICON TOP sits a few px off (the Req-7.4b "upward hop to the right"
    # when the two icons are effectively on one row — a VPC data column 20px
    # above the workers column, SEP 13 lambda→rds) is really a level run: both
    # contacts coincide at one y, so the up-to-the-target-row-and-back lane was a
    # redundant jog. Guarded on a right→left contract, coincident contact y, and
    # a clear run, so a genuine fan-out (parallel same-row targets, or a target
    # whose contact is on a different row, or an icon in the way) falls through to
    # the off-row lane route below. Mirrors the `route_spine` shortcut.
    if (
        not (exit_pt[1] is not None and exit_pt[1] >= 1.0)  # not a bottom-face spill
        and exit_pt[0] is not None
        and exit_pt[0] >= 1.0
        and entry_pt[0] is not None
        and entry_pt[0] <= 0.0
        and tgt.x > src.x
        and abs(exit_abs[1] - entry[1]) < 1e-9
        and not _obstacles_between(exit_abs, entry, others)
    ):
        return []

    bottom_exit = exit_pt[1] is not None and exit_pt[1] >= 1.0

    # Lane side (v1.6.0). ABOVE the row when the pipeline said so
    # (:func:`decide_lane_sides`), else the local default — the topmost row in a
    # container has a free band above it (:func:`_fanout_above_row`). A BOTTOM-face
    # exit (the overflow-valve spill) always stays below: it leaves the source
    # going down, so an above-row lane would make it double back across its own
    # caption. The band itself and its caption clamps are the one shared definition
    # every long-haul router uses (:func:`_hcorridor_band`), and so is the lane
    # namespace — a fan-out and a cross-region run in the same physical band get
    # DISTINCT grid lines (``check_corridor_sharing`` clean by construction).
    if lane_above is None:
        above = not bottom_exit and _fanout_above_row(src, obstacles, containers)
    else:
        above = not bottom_exit and lane_above
    row_low, row_high = _hcorridor_band(edge, src, tgt, not above, containers)
    side = "above" if above else "below"
    lane_y = _snap(_allocate_or_first(allocator, f"hcorr-{side}:{int(src.y)}", row_low, row_high))

    # Turn back toward the row in the gap just LEFT of the target (target_x -
    # ~half a gap): UP from a below-row lane, DOWN from an above-row one.
    turn_x = _snap(tgt.x - (col_step() - ICON_SIZE) // 2)
    # 1.10.3: several fan-outs into ONE target's left face (the regional object
    # store fed from every zone) must not share that turn column. The first keeps
    # the centred column; each later one (declared order — the lower source row)
    # turns two grid steps closer to the target, so its longer rise stays right
    # of every earlier run and no rise cuts a sibling's lane.
    if not (entry_pt[1] is not None and entry_pt[1] <= 0.0):
        claims = allocator._taken.setdefault(f"turn-left:{tgt.id}", set())
        # 1.10.12 WS3: a converging group is nested by source position
        # (:func:`decide_converging_turns`, set on the allocator by the
        # pipeline), so the column does not depend on the routing order.
        k = 0
        rank = getattr(allocator, "turn_rank", {}).get(edge.id)
        if rank:
            while k < rank and turn_x + (k + 1) * 2 * GRID < tgt.x - GRID:
                k += 1
        while int(turn_x + k * 2 * GRID) in claims and turn_x + (k + 1) * 2 * GRID < tgt.x - GRID:
            k += 1
        turn_x = _snap(turn_x + k * 2 * GRID)
        claims.add(int(turn_x))

    if bottom_exit:
        # Honour the bottom exit: drop STRAIGHT DOWN from the bottom contact into
        # this edge's own below-row lane, then run across and up into the target
        # left. No gap-column step-out and no right-side stair, so the run leaves
        # the source going down (matching the pinned bottom exit) and never runs
        # rightward across the source row where it would re-cross the right-face
        # siblings the valve spilled it away from.
        drop_x = _snap(exit_abs[0])
        waypoints = [
            (drop_x, lane_y),  # straight drop into the below-row lane
            (turn_x, lane_y),  # run across below the row
            (turn_x, _snap(entry[1])),  # turn up into the target's left face
        ]
        waypoints = _dedupe_axis_collapse(waypoints, waypoints[0])
        route = [exit_abs] + waypoints + [entry]
        route = _detour_clockwise_if_blocked(route, others)
        return _interior_waypoints(route)

    first = _stair_first_waypoint(src, exit_pt, toward_down=lane_y > src.y)

    # Step-out vertical leg: an allocated column line in the gap right of the
    # source, shared with every other vertical leg in that gap (see
    # _gap_column_x), so the fan-out step-out never coincides with a spine drop.
    step_x = _gap_column_x(allocator, src, edge.id)
    first = (step_x, first[1])

    top_entry = entry_pt[1] is not None and entry_pt[1] <= 0.0
    if top_entry:
        # A TOP-face entry (a fan-out retargeted off a contended left-approach
        # row, step 1b2) descends straight into the target's top-centre COLUMN —
        # run across the lane to ``entry[0]`` and drop, with no mid-gap turn. The
        # left-face ``turn_x`` (a column ~half a gap left of the target) would
        # leave a spurious 10px step-then-across nub before the top face
        # (``710 → down → 820`` on markers 8 / 14); running to the entry column
        # directly is the single clean drop the top entry is for.
        drop_x = _snap(entry[0])
        waypoints = [
            first,
            (first[0], lane_y),  # drop into the lane
            (drop_x, lane_y),  # run across to the target's top-centre column
            (drop_x, _snap(entry[1])),  # straight drop into the top face
        ]
    else:
        # Theme 39: on a SHORT diagonal hop the across-run between the step-out
        # column (``first[0]``) and the left-approach turn column (``turn_x``)
        # collapses to a <= STAIR_STEP nub — the drawn line climbs, jogs ~30px
        # sideways, then climbs again (the "needless staircase" the owner flagged
        # on 05-e6 / e8). The turn column is ``tgt.x - (col_step - ICON_SIZE)/2``
        # and the step-out column is ~``src.right + GRID``; when the target sits
        # just one column over those two land < half a column step apart in the
        # SAME gap right of the source, so the across segment is a redundant nub,
        # not a real traverse. Snap ``turn_x`` to the climb column so the two
        # corners fuse into one clean right angle (step out, single climb into
        # the target). Guarded tight: only when the nub is under half a column
        # step and the climb column is left of the target, so a real wide fan-out
        # keeps its distinct turn column.
        _turn_x: float = turn_x
        if abs(turn_x - first[0]) < col_step() // 2 and first[0] < tgt.x:
            _turn_x = first[0]
        waypoints = [
            first,
            (first[0], lane_y),
            (_turn_x, lane_y),
            (_turn_x, _snap(entry[1])),
        ]
    waypoints = _dedupe_axis_collapse(waypoints, first)
    route = [_contact_point(src, exit_pt)] + waypoints + [entry]
    route = _detour_clockwise_if_blocked(route, others)
    return _interior_waypoints(route)


def _hcorridor_below(src: Box, tgt: Box) -> bool:
    """True when a long horizontal run from ``src`` uses the corridor BELOW its row.

    Two reasons to run below rather than above: there is no room above (the source
    sits in the top band, so an above corridor would rise out of the account box),
    or the target sits a full row or more **below** — a downward hop reads better
    routed downward, and routing it above makes it climb over its own row only to
    come back down.

    Shared by :func:`route_cross_region` and :func:`route_back_edge` so that the
    exit band chosen by the pipeline (:func:`_place_and_route` step 2b4) is on the
    same side as the corridor the router will actually allocate. ``route_back_edge``
    used to decide this on canvas room alone, which sent the worker→API-tier hop
    UP over the edge tier and back down the far side of the diagram even though its
    target was two rows below it."""
    return (src.y - row_step()) <= CONTAINER_PAD or tgt.y >= src.y + row_step()


def _exit_band_rank(
    edge: EdgeSpec,
    kind: str,
    placed: dict[str, Box],
    lane_above: dict[str, bool],
) -> int:
    """Rank an edge along its exit face: negative = upper, 0 = centre, positive = lower.

    The rank is read off the route the edge will actually take — ``lane_above``
    holds the corridor side the pipeline already decided for it — which is what
    makes the band ordering correct rather than cosmetic:

    * a branch whose corridor runs **above** the row must leave from an **upper**
      band and one running **below** from a **lower** band. Leave from the wrong
      side and the stub has to travel back across the face to reach its lane,
      cutting through every sibling on the way — the ``l19``/``l20`` tangle, where
      a descending fan-out left from *above* the level run it then crossed.
    * a **level** branch (a straight run to a same-row neighbour) ranks 0 and keeps
      the centre: a straight line is the most readable route and it is the one
      route with no turn for a sibling to cross.
    * among branches on the same side, one that runs **back** (turns and heads
      left) ranks outermost. Its turn column is necessarily the *nearest* lane to
      the face, so a sibling turning farther out would cross it at the stub
      (``dns -> lb_a`` cutting ``dns -> lb_b``).
    """
    src, tgt = placed[edge.source], placed[edge.target]
    if kind == "straight":
        return 0
    if kind in ("fan-out-row", "cross-region", "back-edge"):
        above = lane_above.get(edge.id, False)
    elif kind == "spine":
        above = tgt.y < src.y
    else:
        return 0
    back = tgt.x <= src.x  # the run heads LEFT after its turn
    if above:
        return -2 if back else -1
    return 2 if back else 1


def exit_direction_key(edge: EdgeSpec, placed: dict[str, Box], side: str) -> float:
    """Order same-side exits by the TARGET's direction, not the marker (SYS-B, G36).

    The owner's rule R3 — "exit nearer the target" — means that when several edges
    leave ONE node on ONE face, which edge keeps the centre and which takes which
    quarter must follow where each target sits, so the upper-target edge gets the
    upper band and the two stubs never cross. The engine already did this on the
    BOTTOM face (pipeline step 2a-bottom) and ranked the RIGHT face by route lane
    (:func:`_exit_band_rank`); this is the shared key that generalises it to the
    generic same-side spread.

    The key is the target's centre coordinate ALONG the face: the vertical
    position (centre-y) for a right/left face (so a target higher up sorts first →
    upper band), the horizontal position (centre-x) for a top/bottom face (so a
    target farther left sorts first → left band). It is a pure read of the placed
    boxes, so it is deterministic; the caller pairs it with the marker as a
    tiebreak so two same-direction siblings keep a stable, distinct order."""
    tgt = placed[edge.target]
    if side in ("top", "bottom"):
        return tgt.x + tgt.w / 2.0
    return tgt.y + tgt.h / 2.0


def decide_lane_sides(
    spec: DiagramSpec,
    placed: dict[str, Box],
    containers: dict[str, Box] | None,
    exits: dict[str, Contact],
    entries: dict[str, Contact],
) -> dict[str, bool]:
    """Decide, per long-haul edge, whether its horizontal corridor runs ABOVE its row.

    A fan-out, a cross-region hop and a back-edge all run one long horizontal leg
    in a row gap. *Which* gap used to be decided inside each router from purely
    local rules — fan-out: always below; cross-region and back-edge: whether there
    was canvas room above — and a local rule cannot see the two things that
    actually decide it:

    * **The band above a container's first row is empty by construction**
      (:func:`_fanout_above_row`), so it is the better lane for a fan-out — *unless*
      an inbound TOP-entry approach has to cross it, in which case the fan-out
      would cut that approach. That is the ``l7``-into-``db_a2`` case: the drop
      into the lower AZ arrives through exactly the band the fan-out wanted. The
      test is per-run: an approach column strictly inside the run's horizontal
      extent blocks the above lane; one outside it (``l3`` dropping into
      ``app_a1`` at the far left, while the fan-out runs off to the right) does
      not.
    * **Two long runs leaving the same row in the same direction must not take the
      same side**, or the second's turn leg crosses the first's run — the two
      replication hops ``l10``x``l11``. They alternate: the first (by marker)
      keeps its natural side, the next flips, and so on. A flip is only taken when
      the other side is legal (there is no room above a top-row source, which is
      why the edge tier's two back-edges both stay below).

    Among several above-capable fan-out branches from ONE source, only the
    **farthest** takes the above lane and the rest stay below, so the two sides
    are used one each instead of stacking on one. That is the reviewer's split of
    ``app_a1``'s fan-out: the long ``-> object-store`` run gets the empty lane
    above, the shorter ``-> database`` run keeps the band below.

    Returns ``{edge_id: True}`` for an above corridor, ``False`` for below; edges
    with no horizontal corridor are absent.
    """
    order_index = {e.id: i for i, e in enumerate(spec.edges)}
    obstacles = list(placed.values())

    def _mk(eid: str):
        m = spec.edges[order_index[eid]].marker
        return (0, int(m)) if m.isdigit() else (1, m)

    # Approach columns: the x of every TOP-face entry, grouped by the target's row.
    # A fan-out lane above that row would cut any approach whose column falls
    # inside the run.
    approach_cols: dict[float, list[float]] = {}
    for edge in spec.edges:
        fx, fy = entries[edge.id]
        if fy is not None and fy <= 0.0:
            tgt = placed[edge.target]
            approach_cols.setdefault(tgt.y, []).append(
                tgt.x + (fx if fx is not None else 0.5) * tgt.w
            )

    sides: dict[str, bool] = {}

    # --- fan-out-row -------------------------------------------------------
    above_capable: dict[str, list[str]] = {}
    for edge in spec.edges:
        if classify_edge(edge, placed) != "fan-out-row":
            continue
        sides[edge.id] = False
        ey = exits[edge.id][1]
        if ey is not None and ey >= 1.0:
            continue  # a bottom-face spill leaves downward → below lane
        src, tgt = placed[edge.source], placed[edge.target]
        if not _fanout_above_row(src, obstacles, containers):
            continue
        # 1.10.3: the empty band above a container's first row belongs to that
        # container's OWN fan-outs. A run to a target OUTSIDE the source's box (a
        # zone app writing the regional object store beyond the VPC) keeps the
        # below lane, so the band above stays free for the long-haul replication
        # run that leaves the same row (decided next, against these claims).
        home = _enclosing_container(src, containers)
        if home is not None and not _box_contains(home, tgt):
            continue
        run_lo, run_hi = src.right, tgt.x - (col_step() - ICON_SIZE) // 2
        if any(run_lo < col < run_hi for col in approach_cols.get(src.y, ())):
            continue  # an inbound approach must cross this band
        above_capable.setdefault(edge.source, []).append(edge.id)
    # 1.10.3: a fan-out to a target exactly ONE row up runs in the band ABOVE
    # its row — that band is the gap between the two rows, so the run turns up
    # into the target's left face at once. In the below lane it would leave under
    # the source's level sibling and cut it on the way up (GenAI ``e9 × e8``).
    for edge in spec.edges:
        if classify_edge(edge, placed) != "fan-out-row":
            continue
        src, tgt = placed[edge.source], placed[edge.target]
        ey = exits[edge.id][1]
        if (ey is None or ey < 1.0) and 0 < src.y - tgt.y <= row_step():
            sides[edge.id] = True

    for src_id, eids in sorted(above_capable.items()):
        src = placed[src_id]
        farthest = min(
            eids,
            key=lambda e: (-(placed[spec.edges[order_index[e]].target].x - src.x), _mk(e)),
        )
        sides[farthest] = True

    # --- cross-region / back-edge -----------------------------------------
    # One band, non-overlapping runs. Two long horizontal runs in one row band do
    # get distinct *lanes* from the allocator, but distinct lanes are not enough:
    # each run turns vertically at its ends, and when two runs' horizontal extents
    # overlap, those turn legs cut through the sibling's lane whichever lane each
    # got. (``l8``'s turn down into the object store slicing ``l10``'s replication
    # run, both in the band above the app row — and symmetrically ``l10``'s rise
    # slicing ``l8``'s run, so no lane ordering fixes it.) Overlapping extents
    # therefore belong on OPPOSITE sides of the row.
    #
    # So: claim extents per (row, side). The fan-out runs decided above are seeded
    # first, because their side is forced by the container geometry, then each
    # long-haul edge takes the first side whose claims it does not overlap,
    # preferring its natural side. This is what puts the two replication hops on
    # opposite sides of the app row — the near one below with the fan-out that
    # overlaps it, the far one above where nothing does.
    claimed: dict[tuple[float, bool], list[tuple[float, float]]] = {}

    def _span(src: Box, tgt: Box) -> tuple[float, float]:
        """The horizontal extent a long run covers, conservatively."""
        return (min(src.x, tgt.x), max(src.right, tgt.right))

    def _overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
        return a[0] < b[1] and b[0] < a[1]

    for eid, above in sorted(sides.items()):
        edge = spec.edges[order_index[eid]]
        src, tgt = placed[edge.source], placed[edge.target]
        run_lo, run_hi = src.right, tgt.x - (col_step() - ICON_SIZE) // 2
        claimed.setdefault((src.y, above), []).append((min(run_lo, run_hi), max(run_lo, run_hi)))

    _below_left_entry_spans: list[tuple[float, float]] = []
    for edge in sorted(
        (e for e in spec.edges if classify_edge(e, placed) in ("cross-region", "back-edge")),
        key=lambda e: _mk(e.id),
    ):
        src, tgt = placed[edge.source], placed[edge.target]
        natural = not _hcorridor_below(src, tgt)
        room_above = (src.y - row_step()) > CONTAINER_PAD
        span = _span(src, tgt)
        # A same-tier LEFT-entry hop (a replication run: rises near A, runs across,
        # drops into the target's LEFT face near B) prefers the roomier gap BELOW
        # the row over the band ABOVE it. The above band is pinched between the
        # row-above label strip and this row's own icons (~one stair tall), so a
        # run there sits a hair over the service glyphs and rides the AZ/VPC
        # caption (marker 11 "наклався із vpc"); the below gap is a full row pitch.
        # Two such runs whose extents NEST (one fully contains the other, e.g.
        # obj_a1→obj_b1 over db_a1→db_b1) don't cross when they share a side — the
        # turn legs are nested, not interleaved — so nesting does not count as a
        # conflict for them.
        left_entry = entries.get(edge.id, (None, None))[0] == 0.0
        same_tier = abs(src.y - tgt.y) < 1e-6
        prefers_below = left_entry and same_tier
        if prefers_below:
            natural = False  # roomier below gap is the natural side for a replication run

        def _conflict(claims: list[tuple[float, float]]) -> bool:
            for c in claims:
                if not _overlaps(span, c):
                    continue
                if prefers_below and c in _below_left_entry_spans:
                    # Two same-direction replication runs (both rise near A, run
                    # across, drop into a LEFT face near B) are parallel: the
                    # allocator gives them distinct lanes and their turn legs do
                    # not interleave, so they share the below gap cleanly even when
                    # their extents overlap. (Verified: obj_a1→obj_b1 over
                    # db_a1→db_b1, crossings unchanged.)
                    continue
                return True
            return False

        options = [natural, not natural] if room_above else [False]
        chosen = options[0]
        for above in options:
            if not _conflict(claimed.get((src.y, above), [])):
                chosen = above
                break
        sides[edge.id] = chosen
        claimed.setdefault((src.y, chosen), []).append(span)
        if prefers_below and chosen is False:
            _below_left_entry_spans.append(span)

    return sides


def decide_converging_corridors(
    spec: DiagramSpec,
    placed: dict[str, Box],
    containers: dict[str, Box] | None,
    exits: dict[str, Contact],
    entries: dict[str, Contact],
    lane_sides: Mapping[str, bool | None],
) -> dict[str, float]:
    """Order the loop corridors of edges that CONVERGE on one target's top face.

    diagram-standards → *Converging edges: corridor y priority by entry x
    proximity*: when several edges **from different sources** enter the SAME
    target's top face, the edge whose vertical drop is **leftmost** (smallest
    entry x) must run on the **highest** corridor (smallest y), and the drops
    must occur left-to-right in the same order as the corridors run top-to-bottom
    — so no vertical drop crosses another edge's horizontal run.

    The per-edge router cannot arrange this: it allocates the next free lane in
    **routing order**, and the edge that must sit highest is not always routed
    first (in the AWS landscape ``dns→lb_a`` is declared before ``cdn→lb_a`` but
    ``cdn`` — nearer the target, smaller drop x — has to run over ``dns``). This
    whole-group pass computes each converging edge's corridor y up front and the
    routers pin it (:func:`_pin_corridor`), so the group is ordered correctly
    regardless of declared order — the ``l1``×``l15`` crossing.

    Only genuine convergences qualify: two or more **cross-region / back-edge**
    hops (the long-haul classes that run a loop corridor) from **distinct
    sources** onto one target's **top** face, sharing one ``hcorr`` band+side. A
    lone arrival, a shared-source fan, or a left-face entry is left to the normal
    per-edge allocation and is absent from the result.

    Returns ``{edge_id: corridor_y}`` for the coordinated edges only; every other
    edge keeps its default allocation.
    """
    order_index = {e.id: i for i, e in enumerate(spec.edges)}

    def _drop_x(eid: str) -> float:
        """Absolute x where the edge's vertical drop meets the target top face."""
        edge = spec.edges[order_index[eid]]
        tgt = placed[edge.target]
        fx, _fy = entries[eid]
        return tgt.x + (fx if fx is not None else 0.5) * tgt.w

    # Group the long-haul TOP-entry edges by (target, band-side). The band side
    # matches what the router will use, so the pinned line lands in the same
    # ``hcorr`` namespace the router allocates from.
    groups: dict[tuple[str, str, int], list[str]] = {}
    src_of: dict[tuple[str, str, int], set[str]] = {}
    for edge in spec.edges:
        kind = classify_edge(edge, placed)
        if kind not in ("cross-region", "back-edge"):
            continue
        fx, fy = entries[edge.id]
        if fy is None or fy > 0.0:
            continue  # only TOP-face arrivals share a drop-into-top geometry
        src, tgt = placed[edge.source], placed[edge.target]
        below = (
            _hcorridor_below(src, tgt)
            if lane_sides.get(edge.id) is None
            else not lane_sides[edge.id]
        )
        side = "below" if below else "above"
        key = (edge.target, side, int(src.y))
        groups.setdefault(key, []).append(edge.id)
        src_of.setdefault(key, set()).add(edge.source)

    out: dict[str, float] = {}
    for key, eids in groups.items():
        # A real convergence needs >= 2 edges from DISTINCT sources; otherwise the
        # per-edge allocator already does the right thing.
        if len(eids) < 2 or len(src_of[key]) < 2:
            continue
        target, side, src_y = key

        # Sort by drop x ascending (leftmost drop first), marker as a stable
        # tiebreak, then hand out corridor lines low→high (highest lane first) so
        # the leftmost drop runs on the highest corridor.
        def _mk(eid: str):
            m = spec.edges[order_index[eid]].marker
            return (0, int(m)) if m.isdigit() else (1, m)

        ordered = sorted(eids, key=lambda e: (_drop_x(e), _mk(e)))
        # Band + stride from the first edge's geometry (all share the band).
        e0 = spec.edges[order_index[ordered[0]]]
        src0, tgt0 = placed[e0.source], placed[e0.target]
        below = side == "below"
        row_low, row_high = _hcorridor_band(e0, src0, tgt0, below, containers)
        line = int(math.floor(row_low / GRID)) + 1
        y = line * GRID
        for eid in ordered:
            if y >= row_high:  # band exhausted — leave the rest to allocate
                break
            out[eid] = float(y)
            y += 2 * GRID  # stride, matching CorridorAllocator default
    return out


def decide_converging_turns(
    spec: DiagramSpec,
    placed: dict[str, Box],
    entries: dict[str, Contact],
) -> dict[str, int]:
    """Nest the turn columns of fan-outs that CONVERGE on one target's LEFT face
    by source position (1.10.12 WS3, C7).

    Several ``fan-out-row`` edges into one target's left face each turn in their
    own column left of the target (:func:`route_fan_out_row`). The columns do not
    cross only when the edge whose source is **farther** from its entry row turns
    **nearer** the target: its long vertical then stands between the target and
    every shorter one, and each shorter run's horizontal ends before it. Handing
    the columns out in declared order nested them backwards whenever the farther
    source was declared first (SEP 01 ``e4`` / ``e5``: one crossing, zero after
    the swap).

    Returns ``{edge_id: rank}`` for the edges of every such group of two or more
    distinct sources: rank 0 (the centred column, farthest from the target) for
    the source nearest its entry row, then outward. Ties keep declared order.
    Edges absent from the result keep the declared-order claim."""
    order_index = {e.id: i for i, e in enumerate(spec.edges)}
    groups: dict[str, list[str]] = {}
    for edge in spec.edges:
        if classify_edge(edge, placed) != "fan-out-row":
            continue
        fx, fy = entries[edge.id]
        if fx is None or fx > 0.0 or (fy is not None and fy <= 0.0):
            continue  # only LEFT-face arrivals turn in a column left of the target
        groups.setdefault(edge.target, []).append(edge.id)
    out: dict[str, int] = {}
    for target, eids in groups.items():
        sources = {spec.edges[order_index[e]].source for e in eids}
        if len(eids) < 2 or len(sources) < 2:
            continue
        tgt = placed[target]

        def _distance(eid: str) -> float:
            edge = spec.edges[order_index[eid]]
            src = placed[edge.source]
            entry_y = tgt.y + (entries[eid][1] if entries[eid][1] is not None else 0.5) * tgt.h
            return abs((src.y + src.h / 2.0) - entry_y)

        for rank, eid in enumerate(sorted(eids, key=lambda e: (_distance(e), order_index[e]))):
            out[eid] = rank
    return out


#: Two return-bus exits on one face closer than this merge into one line
#: (``check_exit_thirds``' near-merge floor, ~1/5 of the face).
_BUS_EXIT_MERGE = 0.2


def decide_return_bus_nesting(
    spec: DiagramSpec,
    placed: dict[str, Box],
    exits: dict[str, Contact] | None = None,
) -> dict[str, dict[str, tuple]]:
    """Nest the return-bus runs of replies that leave ONE source (1.10.12 WS5, F1).

    Two leftward / response edges from one node that both ride the return bus
    cross unless they nest: the run that reaches **farther left** takes the
    OUTER bus lane (farthest from the content rows) and the OUTER rise column
    (farthest from the source), and the inner run stays inside it. Handing the
    lanes out in routing order nested them backwards on SEP 05 (``e3`` outer,
    ``e7`` inner; ``e3``'s drop cut ``e7``'s lane: one crossing).

    The left extent is the target's x. On a tie (targets stacked in one column)
    the target farther from the bus is the outer one: its arrival must detour
    past the nearer target, so it reaches farther. That is the lower target for
    the upper bus and the higher one for the lower bus, so the rank is kept per
    side. The exit bands follow the same nesting: on the upper bus the inner run
    leaves from the upper band, so the outer run's stub passes below the inner
    rise (mirrored on the lower bus).

    Returns ``{edge_id: {"above": (rank, count), "below": (rank, count),
    "bands": (y-fractions, ascending)}}`` for every group of two or more return
    edges (back-edge / cross-region, target centre left of the source) sharing
    a source; rank 0 is the outermost run. ``bands`` are the group's right-face
    exit fractions from ``exits`` (centre when absent), spread to quarters when
    two would merge and no other edge leaves that face. Ties keep declared order;
    edges absent from the result keep the routing-order allocation."""
    order_index = {e.id: i for i, e in enumerate(spec.edges)}
    groups: dict[str, list[EdgeSpec]] = {}
    for edge in spec.edges:
        src, tgt = placed.get(edge.source), placed.get(edge.target)
        if src is None or tgt is None or not (tgt.x + tgt.w / 2.0 < src.x):
            continue
        if classify_edge(edge, placed) not in ("back-edge", "cross-region"):
            continue
        groups.setdefault(edge.source, []).append(edge)
    out: dict[str, dict[str, tuple]] = {}
    for source, members in groups.items():
        if len(members) < 2:
            continue
        n = len(members)

        def _key(e: EdgeSpec, upper: bool) -> tuple[float, float, int]:
            t = placed[e.target]
            return (t.x, -t.y if upper else t.y, order_index[e.id])

        above = {e.id: r for r, e in enumerate(sorted(members, key=lambda e: _key(e, True)))}
        below = {e.id: r for r, e in enumerate(sorted(members, key=lambda e: _key(e, False)))}

        def _band(e: EdgeSpec) -> float:
            pt = (exits or {}).get(e.id)
            if pt is None or pt[0] is None or pt[0] < 1.0 or pt[1] is None:
                return 0.5
            return float(pt[1])

        bands = sorted(_band(e) for e in members)
        merged = any(b - a < _BUS_EXIT_MERGE for a, b in zip(bands, bands[1:], strict=False))
        ids = {e.id for e in members}
        face_busy = any(
            e.source == source
            and e.id not in ids
            and (exits or {}).get(e.id, (None, None))[0] is not None
            and (exits or {})[e.id][0] >= 1.0
            for e in spec.edges
        )
        if merged and not face_busy and n <= 3:
            bands = (
                [0.5]
                if n == 1
                else (
                    [_UPPER_QUARTER, _LOWER_QUARTER]
                    if n == 2
                    else [_UPPER_QUARTER, 0.5, _LOWER_QUARTER]
                )
            )
        for e in members:
            out[e.id] = {
                "above": (above[e.id], n),
                "below": (below[e.id], n),
                "bands": tuple(bands),
            }
    return out


def _allocate_nested(
    allocator: CorridorAllocator,
    gap_id: str,
    low: float,
    high: float,
    depth: int,
    count: int,
    from_high: bool,
    inclusive: bool = False,
) -> float:
    """Claim the ``depth``-th corridor line of a gap counted from one side.

    The return-bus nesting (:func:`decide_return_bus_nesting`) needs the lane
    fixed by rank, not by routing order: depth 0 is the line nearest the
    content (``from_high`` counts from ``high``), the next one outward, and so
    on. Strided lines when the gap holds ``count`` of them, else grid-dense
    lines (still distinct). ``inclusive`` admits the content-side bound itself
    as a dense line when it lies on the grid (a bus band whose bound is already
    one grid step off the icons), so a band one caption strip tall still holds
    two nested runs. A taken line steps outward; an exhausted gap falls back to
    :func:`_allocate_or_first`."""
    allocator.register_gap(gap_id, low, high)
    taken = allocator._taken.setdefault(gap_id, set())
    lines = allocator._grid_lines(low, high)
    if len(lines) < count:
        edge_lo = inclusive and not from_high and abs(low / GRID - round(low / GRID)) < 1e-9
        edge_hi = inclusive and from_high and abs(high / GRID - round(high / GRID)) < 1e-9
        k = int(round(low / GRID)) if edge_lo else int(math.floor(low / GRID)) + 1
        lines = []
        while k * GRID < high or (edge_hi and abs(k * GRID - high) < 1e-9):
            lines.append(int(k * GRID))
            k += 1
    if from_high:
        lines = lines[::-1]
    for line in lines[min(depth, max(len(lines) - 1, 0)) :]:
        if line not in taken:
            taken.add(line)
            if gap_id in allocator._free:
                allocator._free[gap_id] = [ln for ln in allocator._free[gap_id] if ln != line]
            return float(line)
    return _allocate_or_first(allocator, gap_id, low, high)


def _assign_exit_bands(ranked: list[tuple[str, int]]) -> dict[str, float]:
    """Hand out distinct bands on ONE exit face, top to bottom, honouring ranks.

    ``ranked`` is ``(edge_id, rank)`` already sorted by ``(rank, marker)``. A
    level branch (rank 0) keeps the face **centre** (Req 5.1); the others take the
    band on the side their own route leaves toward, so every stub diverges from
    the glyph instead of crossing a sibling to reach its lane. Bands come from the
    same three-step ladder as before (0.25 / 0.5 / 0.75), each ≥
    :data:`MERGE_THRESHOLD` apart, so ``check_exit_thirds`` stays clean.
    """
    if len(ranked) == 1:
        return {ranked[0][0]: 0.5}
    if len(ranked) == 2:
        (a_id, a_rank), (b_id, _b_rank) = ranked
        if a_rank < 0:
            return {a_id: _UPPER_QUARTER, b_id: 0.5}
        return {a_id: 0.5, b_id: _LOWER_QUARTER}
    bands = (_UPPER_QUARTER, 0.5, _LOWER_QUARTER)
    return {eid: band for (eid, _r), band in zip(ranked, bands, strict=False)}


def _has_free_left_approach(tgt: Box, obstacles: list[Box]) -> bool:
    """True when the target's LEFT face has a clear horizontal approach.

    A cross-region run can enter the target's LEFT face (instead of dropping into
    its TOP over the AZ caption) when no other node sits immediately to the
    target's left on its row — i.e. the target is the leftmost-reachable in its
    row from the left, with >= one grid step of clear approach. Used to decide
    whether a cross-region hop routes below-row + left-entry (the reviewer's l11
    route) rather than over-row + top-entry."""
    for b in obstacles:
        if b.id == tgt.id:
            continue
        same_row = abs(b.y - tgt.y) < tgt.h
        to_left = b.right <= tgt.x and (tgt.x - b.right) < 2 * GRID
        if same_row and to_left:
            return False
    return True


def _target_container_top(
    edge: EdgeSpec, containers: dict[str, Box] | None, tgt: Box
) -> float | None:
    """Return the top y of the SMALLEST container enclosing the target box.

    Superseded for corridor sizing by :func:`_caption_free_band` (v1.6.0), which
    considers **every** container in the band rather than only the target's
    innermost one; kept because the adaptive-entry decisions still ask "where does
    the target's own container start?".

    A long-haul corridor that drops into a target inside a VPC must not run
    along that VPC's top caption band. This returns the enclosing container's
    top edge so the router can keep its horizontal corridor ABOVE it (a
    ``below``-side corridor caps its ``row_high`` at this y). ``None`` when there
    are no containers (synthetic specs) or the target sits in none."""
    if not containers:
        return None
    best: Box | None = None
    for c in containers.values():
        if c.x <= tgt.x and c.y <= tgt.y and tgt.right <= c.right and tgt.bottom <= c.bottom:
            if best is None or (c.right - c.x) < (best.right - best.x):
                best = c
    return best.y if best is not None else None


def _box_contains(outer: Box, inner: Box) -> bool:
    """True when ``inner`` sits wholly within ``outer``."""
    return (
        outer.x <= inner.x
        and outer.y <= inner.y
        and inner.right <= outer.right
        and inner.bottom <= outer.bottom
    )


def _caption_free_band(
    row_low: float,
    row_high: float,
    containers: dict[str, Box] | None,
    src: Box,
) -> tuple[float, float]:
    """Narrow a horizontal corridor band so it excludes every container caption.

    A draw.io group draws its caption *inside* its own top edge, so the strip
    ``[c.y, c.y + CONTAINER_LABEL_BAND)`` of every container is occupied by text.
    A corridor lane allocated in that strip runs along the caption — the
    ``edge-crosses-container-label`` finding.

    Before v1.6.0 only ``_target_container_top`` guarded this, and only in two
    routers, and only against the target's **innermost** enclosing container. That
    left three real gaps, all of which the re-connected landscape hit:

    * a run whose target is in an **AZ** was capped against the AZ's top and still
      crossed the enclosing **VPC**'s caption (the worker→API-tier hop);
    * a run between two nodes that are **both outside** the container it passes had
      no cap at all (the account-row WAF→CDN hop dipping into the VPC caption);
    * a run **inside** a container cannot be fixed by capping above that
      container's top — that would push the lane outside the box it belongs to.
      It has to sit **below** the caption instead.

    So each intersecting caption band narrows the corridor to one of two
    sub-bands — **above** the container top, or **below** its caption — and the
    preferred side is the one that keeps the run on the correct side of that
    container: a source *inside* the container prefers below (stay in the box,
    under the text), a source outside prefers above (stay out of the box). When
    the preferred sub-band collapses (the caption straddles the corridor's own
    lower edge, which is what the account-row fan-out hit), the other side is
    taken instead; when both collapse the original band stands, so the WARNING
    still surfaces rather than the router emitting a degenerate lane. Containers
    are visited top-down, so the result is deterministic.
    """
    if not containers:
        return row_low, row_high
    for c in sorted(containers.values(), key=lambda b: (b.y, b.id)):
        cap_lo, cap_hi = c.y, c.y + CONTAINER_LABEL_BAND
        if cap_hi <= row_low or cap_lo >= row_high:
            continue  # this caption band is outside the corridor band
        above = (row_low, min(row_high, cap_lo))
        below = (max(row_low, cap_hi), row_high)
        options = (below, above) if _box_contains(c, src) else (above, below)
        for lo, hi in options:
            if hi - lo >= GRID:
                row_low, row_high = lo, hi
                break
    return row_low, row_high


def _column_is_clear(
    x: float, y_lo: float, y_hi: float, obstacles: list[Box], skip: tuple[str, ...]
) -> bool:
    """True when no node box other than ``skip`` sits on the vertical line ``x``
    between ``y_lo`` and ``y_hi``."""
    lo, hi = sorted((y_lo, y_hi))
    for b in obstacles:
        if b.id in skip:
            continue
        if b.x <= x <= b.right and not (b.bottom <= lo or b.y >= hi):
            return False
    return True


def _icon_clearance(
    x: float, y_lo: float, y_hi: float, obstacles: list[Box], skip: tuple[str, ...]
) -> float:
    """Nearest side-border clearance of the vertical line ``x`` over ``[y_lo,y_hi]``.

    The same measure :func:`rule_engine.geometry.route_cost` uses to detect a
    *rail* — ``min(|x - box.x|, |x - box.right|)`` over every non-``skip`` node
    whose own vertical extent overlaps the run — but evaluated at ROUTING time so
    the chooser can avoid landing a corridor flush against a glyph, rather than
    the linter flagging it afterwards. Returns ``+inf`` when no node overlaps the
    span (nothing to clear)."""
    lo, hi = sorted((y_lo, y_hi))
    best = float("inf")
    for b in obstacles:
        if b.id in skip or b.bottom < lo or b.y > hi:
            continue
        c = min(abs(x - b.x), abs(x - b.right))
        if c < best:
            best = c
    return best


def _nudge_clear_of_icons(
    x: float,
    y_lo: float,
    y_hi: float,
    obstacles: list[Box],
    skip: tuple[str, ...],
    lo_bound: float,
    hi_bound: float,
) -> float:
    """Theme 38a — push a vertical corridor off a neighbouring icon's footprint.

    A chooser (:func:`_gap_column_x`, :func:`_free_drop_column`) picks a corridor
    ``x`` by lane allocation / column clearance, but neither keeps a MINIMUM
    distance from an *unrelated* icon it merely runs beside: a spine dropped in
    the gap column next to a stacked icon can land ~2px off its border (03-e2 by
    SSM+KMS), the rail defect ``route_cost`` measures with
    :data:`RAIL_CLEARANCE`. This is the proactive companion — the same metric,
    applied when the line is chosen.

    When ``x`` already clears every non-``skip`` icon by :data:`RAIL_CLEARANCE`,
    it is returned unchanged (so a clean route is byte-inert). Otherwise step to
    the nearest ``GRID`` line within ``[lo_bound, hi_bound]`` whose clearance is
    strictly larger AND at least :data:`RAIL_CLEARANCE`, preferring the smallest
    move so the lane stays where it was meant to be. If no grid line in the band
    does better, ``x`` is returned unchanged — the honest failure (a route 2px
    from a glyph is never silently moved onto a worse one), never a regression.

    Only a run at least :data:`RAIL_MIN_SPAN` long is considered: that is exactly
    the length ``route_cost`` requires before a vertical reads as a *rail beside a
    column* rather than a short step between adjacent rows. Gating on it keeps a
    short tier-step (the HA-summary 80px legs) untouched — those are not rails and
    moving them regressed the shipped corpus — while still catching a long spine
    dropped flush against a glyph (03-e2, span 540)."""
    if abs(y_hi - y_lo) < RAIL_MIN_SPAN:
        return x
    base = _icon_clearance(x, y_lo, y_hi, obstacles, skip)
    if base >= RAIL_CLEARANCE:
        return x
    lo_i, hi_i = (
        int(math.ceil(min(lo_bound, hi_bound) / GRID)) * GRID,
        int(math.floor(max(lo_bound, hi_bound) / GRID)) * GRID,
    )
    if hi_i < lo_i:
        return x
    best_x, best_c = x, base
    for cand in range(lo_i, hi_i + 1, GRID):
        c = _icon_clearance(float(cand), y_lo, y_hi, obstacles, skip)
        if c >= RAIL_CLEARANCE and (
            c > best_c or (c == best_c and abs(cand - x) < abs(best_x - x))
        ):
            best_x, best_c = float(cand), c
    return _snap(best_x) if best_x != x else x


def _free_drop_column(
    tgt: Box,
    across: float,
    from_y: float,
    obstacles: list[Box],
    containers: dict[str, Box] | None,
) -> float:
    """Return a free column to descend in before entering ``tgt``'s TOP face.

    The natural drop column for a top entry is the target's own centre
    (``across``), and when that column is clear between the corridor and the
    target it is also the best one — one turn, no detour. But when the target sits
    at the bottom of a **stacked column** (load balancer over app tier over API
    tier, all at one x), that column is full: the drop cuts through every icon
    above the target, and the clockwise detour then pushes it a couple of pixels
    off their right border, where a long vertical reads as a second rail beside the
    services.

    So: prefer ``across``; else the midway line in the gap to the target's **left**
    (kept ≥ one grid step inside the enclosing container and the target column);
    else the midway line in the gap to its **right**. The first candidate whose
    column is clear wins. When none is, fall back to ``across`` and let the detour
    handle it — the honest failure, not a silently wrong route.
    """
    if _column_is_clear(across, from_y, tgt.y, obstacles, (tgt.id,)):
        return across
    container = _enclosing_container(tgt, containers)
    left_edge = container.x if container is not None else 0.0
    right_edge = container.right if container is not None else tgt.right + col_step()
    candidates = []
    if tgt.x - left_edge >= 2 * GRID:
        centre = (left_edge + tgt.x) / 2.0
        candidates.append(_snap(min(max(centre, left_edge + GRID), tgt.x - GRID)))
    if right_edge - tgt.right >= 2 * GRID:
        centre = (tgt.right + right_edge) / 2.0
        candidates.append(_snap(max(min(centre, right_edge - GRID), tgt.right + GRID)))
    for x in candidates:
        if _column_is_clear(x, from_y, tgt.y, obstacles, (tgt.id,)):
            return x
    return across


def _hcorridor_band(
    edge: EdgeSpec,
    src: Box,
    tgt: Box,
    below: bool,
    containers: dict[str, Box] | None,
) -> tuple[float, float]:
    """Return the ``(low, high)`` band a long horizontal run may use on one side.

    One definition for all three long-haul routers (cross-region, back-edge,
    fan-out), because it *is* one physical band:

    * **below** — the gap under the source row, starting past the source's own
      LABEL BAND (Rule F) so the run does not cross the captions of the row it
      leaves;
    * **above** — the gap over the source row, starting past the LABEL BAND of the
      row above, for the same reason.

    Then two clamps, both about container captions: cap the band at the target
    container's top edge when that edge falls inside it, and remove every
    container caption strip the band still overlaps
    (:func:`_caption_free_band`). Callers allocate their lane from the returned
    band, sharing one ``hcorr-<side>:<row>`` namespace so any two runs in the same
    physical band get DISTINCT grid lines.
    """
    if below:
        row_low = src.y + ICON_SIZE + LABEL_BAND + GRID
        row_high = src.y + row_step()
    else:
        row_low = (src.y - row_step()) + ICON_SIZE + LABEL_BAND + GRID
        row_high = src.y
    ceil = _target_container_top(edge, containers, tgt)
    if ceil is not None and row_low < ceil < row_high:
        row_high = _snap(ceil)
    return _caption_free_band(row_low, row_high, containers, src)


def route_cross_region(
    edge: EdgeSpec,
    exit_pt: Contact,
    entry_pt: Contact,
    allocator: CorridorAllocator,
    obstacles: list[Box],
    containers: dict[str, Box] | None = None,
    lane_above: bool | None = None,
    corridor_y: float | None = None,
    turn_near_target: bool = False,
) -> list[Point]:
    """Route a ``cross-region`` A→B hop through its own over-row corridor (Req 7.5).

    Shape: step out of the source's right into the gap (the stair moves both
    axes), rise into an over-row corridor allocated for this edge (one lane
    each), run across to above the target, then drop into the target's top
    face.

    ``corridor_y`` (optional) pins the horizontal-corridor line explicitly — set
    by the converging-edges coordinator so several hops meeting on one target's
    top face are ordered *smallest drop-x highest* (diagram-standards →
    *Converging edges*). ``None`` keeps the normal per-edge allocation."""
    src = obstacle_box(edge.source, obstacles)
    tgt = obstacle_box(edge.target, obstacles)
    others = _relevant_obstacles(edge, obstacles)

    entry = _contact_point(tgt, entry_pt)

    # Theme 46: STRAIGHT vertical cross-region drop. When the source exit column
    # and the target entry column coincide EXACTLY (the target sits directly
    # below — above the source) and the straight segment between the two contacts
    # crosses no unrelated obstacle, the edge is a clean vertical and needs NO
    # corridor. The default cross-region shape (step out to a gap column, run the
    # over/below-row lane, run back across to the target column, drop) would
    # otherwise emit a spurious out-and-back jog whenever ``rise_x`` differs from
    # the shared exit/entry column (SEP 08 e9 rds->cmtr-cmtm and e11
    # nat->eks-shared: a 4-turn appendix stepping out ~70px and back to the same
    # x). Routing the straight drop collapses that to a single unbroken vertical
    # leg (no interior waypoint — draw.io draws exit->entry straight). Scoped
    # hard: fires ONLY when the two contacts are EXACTLY x-aligned (a pure
    # vertical, never a slant) AND the straight run is obstacle-free, so any edge
    # that needs a corridor to clear content falls through unchanged below.
    exit_abs0 = _contact_point(src, exit_pt)
    if abs(exit_abs0[0] - entry[0]) < 1.0 and not _obstacles_between(exit_abs0, entry, others):
        return []

    # Theme 46 (horizontal companion): STRAIGHT same-row cross-region hop. When
    # the source and target sit on the SAME row — the target directly to the
    # right, entering its LEFT face — and the straight run between the two
    # contacts is obstacle-free, the hop is a near-horizontal leg that needs no
    # over-row corridor. The default left-entry branch escapes a region-rightmost
    # source into the inter-region gap and rises into an over/below-row lane,
    # which for two ADJACENT top-band externals (SEP 09 e19 cmtr->eks-dev, both
    # at y=120..198) emits a 4-turn staircase climbing above the row and back —
    # "two turns where one does". This routes the run as one horizontal leg at
    # the exit level, then (when the two faces differ in y by a sub-stair) a
    # single short vertical stub into the entry — at most ONE turn. Scoped hard:
    # fires ONLY when exit and entry are y-aligned within one STAIR_STEP (a true
    # same-row pair, never a diagonal) AND both legs are obstacle-free; anything
    # that needs the corridor falls through to the normal path unchanged.
    if (
        entry_pt[0] is not None
        and entry_pt[0] <= 0.0  # target entered on its LEFT face
        and entry[0] > exit_abs0[0]  # target is to the RIGHT
        and abs(exit_abs0[1] - entry[1]) <= STAIR_STEP  # same row (within a stair)
    ):
        corner = (_snap(entry[0]), _snap(exit_abs0[1]))  # run across at exit level
        if not _obstacles_between(exit_abs0, corner, others) and not _obstacles_between(
            corner, entry, others
        ):
            if abs(corner[1] - entry[1]) < 1.0:
                return []  # exactly level → one straight leg
            return [corner]  # one short vertical stub into entry

    # Adaptive INTER-ROW corridor + LEFT entry (v1.5.1, edge-11 generalisation).
    # A same-tier cross-region hop whose target has a clear LEFT approach
    # (:func:`_has_free_left_approach`) routes in the inter-row gap BELOW the
    # source row and enters the target's LEFT face — the reviewer's l11 route.
    # This keeps the long run in the empty band between two rows rather than on
    # an AZ/VPC top caption (the caption-slice + top-entry pierce the over-row
    # route caused), and a left entry into a row-rightmost target is clean. Taken
    # only when the caller pinned a LEFT entry AND the approach is free; else the
    # default over/below-row + top-entry route stands.
    below = _hcorridor_below(src, tgt) if lane_above is None else not lane_above
    left_entry = entry_pt[0] is not None and entry_pt[0] <= 0.0
    if left_entry and _has_free_left_approach(tgt, others):
        # Inter-row corridor on the side the pipeline chose (v1.6.0): the gap under
        # the source row by default, or the one above it when a same-row sibling
        # already took the lane below (``decide_lane_sides`` alternates them, which
        # is what stops the two replication hops crossing each other).
        row_low, row_high = _hcorridor_band(edge, src, tgt, below, containers)
        side = "below" if below else "above"
        _gap = f"hcorr-{side}:{int(src.y)}"
        if corridor_y is not None:
            lane_y = _snap(_pin_corridor(allocator, _gap, row_low, row_high, corridor_y))
        else:
            lane_y = _snap(_allocate_or_first(allocator, _gap, row_low, row_high))
        rise_x = _gap_column_x(allocator, src, edge.id)
        # Turn down OUTSIDE the boxes (marker 11 — the user's route). When the
        # source is its region's RIGHTMOST node (obj_a1, flush against the AZ/VPC
        # right borders), the sliver right of its glyph puts the rise leg on that
        # border, tracing the box edge. A cross-region hop should instead run its
        # exit stub RIGHT — through the empty space past the region-rightmost node,
        # clear of the VPC border — and only then turn toward its lane, so the
        # vertical stands in the inter-region gap outside every box. Because the
        # source is rightmost, that stub crosses no A-region node and, crucially,
        # starts to the RIGHT of a sibling replication hop's turn column (marker
        # 10 turns near db_a1), so their centre-row stubs never share an x-range —
        # this is what keeps ``check_corridor_sharing`` clean where a rise nearer
        # the source did not (obj_a1 and db_a1 both exit on the row centre line).
        outer = _outermost_container(src, containers, exclude=tgt)
        tgt_vpc = _outermost_container(tgt, containers, exclude=src)
        # Escape ONLY a REGION-RIGHTMOST source (obj_a1): a source with another
        # node to its right (db_a1) has a real gap to turn down in and must turn
        # there — pushing it out to the region gap too would merge it with the
        # rightmost hop. "Rightmost" = no node lies between the source's right
        # edge and its container's right border.
        src_is_rightmost = outer is not None and not any(
            o.y == src.y and o.x > src.x and o.right <= outer.right for o in obstacles
        )
        if outer is not None and src_is_rightmost and rise_x <= outer.right + GRID:
            # Turn down in the MIDDLE of the inter-region gap: clear of both VPC
            # borders and well right of any sibling hop that turned early, so the
            # centre-row exit stubs never share an x-range.
            if tgt_vpc is not None:
                rise_x = _snap((outer.right + tgt_vpc.x) / 2.0)
            else:
                rise_x = _snap(outer.right + CONTAINER_PAD)
        exit_abs = _contact_point(src, exit_pt)
        entry_left = _contact_point(tgt, entry_pt)
        left_of_tgt = _snap(tgt.x - STAIR_STEP)  # standardized approach: step in one stair (30px)
        if turn_near_target:
            # Theme 38b: run the horizontal leg FIRST, at the source's own exit
            # level, straight to the target's approach column, then ONE long
            # vertical into the target. The long climb now stands at the target
            # column (reads as the target's arrival), with no near-source rise
            # that would otherwise trace a backward "appendix" off the source
            # (03-e7 ECR→CICD: the step-out-then-back-left jog is gone). The
            # across level is the exit row rather than the inter-row lane, so the
            # vertical is a single unbroken leg to the entry.
            across_y = _snap(exit_abs[1])
            waypoints: list[Point] = [
                (left_of_tgt, across_y),  # run across at the source level
                (left_of_tgt, _snap(entry_left[1])),  # single long vertical into target
            ]
            waypoints = _dedupe_axis_collapse(waypoints, exit_abs)
            route = [exit_abs] + waypoints + [entry_left]
            route = _detour_clockwise_if_blocked(route, others)
            return _interior_waypoints(route)
        waypoints = [
            (rise_x, _snap(exit_abs[1])),  # step out into the gap right of src
            (rise_x, lane_y),  # drop into the below-row lane
            (left_of_tgt, lane_y),  # run across in the inter-row gap
            (left_of_tgt, _snap(entry_left[1])),  # rise/settle to the entry row
        ]
        waypoints = _dedupe_axis_collapse(waypoints, waypoints[0])
        route = [exit_abs] + waypoints + [entry_left]
        route = _detour_clockwise_if_blocked(route, others)
        return _interior_waypoints(route)

    # The horizontal corridor side (``below``) was chosen above: the pipeline's
    # ``decide_lane_sides`` value when it supplied one, else the local default
    # (:func:`_hcorridor_below` — above the source unless it is in the top band or
    # the target sits clearly lower).
    first = _stair_first_waypoint(src, exit_pt, toward_down=below)
    # Vertical leg in the gap right of the source, distinct per gap.
    rise_x = _gap_column_x(allocator, src, edge.id)
    first = (rise_x, first[1])

    # Cross-region corridor: an allocated grid line in the row gap above (default)
    # or below (top-band / downward hop) the source. Keyed by the physical row
    # band + side, so two cross-region runs leaving the same source row (e.g.
    # db_a1->db_b1 and obj_a1->obj_b1) get DISTINCT lanes from the shared
    # allocator instead of merging (the corridor-sharing regression this fixes).
    row_low, row_high = _hcorridor_band(edge, src, tgt, below, containers)
    side = "below" if below else "above"
    # Shared horizontal-corridor namespace (``hcorr``) keyed by the physical band
    # + side, so ANY long horizontal run in this band (cross-region OR back-edge)
    # gets a DISTINCT lane from the shared allocator — two edges in different
    # per-class namespaces used to both grab the first line and merge (e.g. edge
    # 1 back-edge and edge 2 cross-region both leaving dns).
    _gap = f"hcorr-{side}:{int(src.y)}"
    if corridor_y is not None:
        over_y = _snap(_pin_corridor(allocator, _gap, row_low, row_high, corridor_y))
    else:
        over_y = _snap(_allocate_or_first(allocator, _gap, row_low, row_high))

    across_x = _snap(entry[0])
    waypoints = [
        first,
        (first[0], over_y),
        (across_x, over_y),
        (across_x, _snap(entry[1])),
    ]
    waypoints = _dedupe_axis_collapse(waypoints, first)
    route = [_contact_point(src, exit_pt)] + waypoints + [entry]
    route = _detour_clockwise_if_blocked(route, others)
    return _interior_waypoints(route)


def route_back_edge(
    edge: EdgeSpec,
    exit_pt: Contact,
    entry_pt: Contact,
    allocator: CorridorAllocator,
    obstacles: list[Box],
    containers: dict[str, Box] | None = None,
    lane_above: bool | None = None,
    corridor_y: float | None = None,
    turn_near_target: bool = False,
    bus: str | None = None,
) -> list[Point]:
    """Route a ``back-edge`` (target left of source) out the right and back (Req 7.6).

    ``bus`` (1.10.12 WS5, ``"above"`` / ``"below"``) lays the run on the
    **return bus** instead (:func:`_route_return_bus`): a lane outside every
    content row the run spans, so a leftward / response edge does not rake
    through the rows of the forward flow it returns across.

    Shape: exit the source's **right** (never the side it enters), step into the
    gap (the stair moves both axes), rise into a dedicated loop corridor above
    the rows, run left past the target's column, then drop into the target's
    **left** face. Exiting right and entering left is the whole point of a
    back-edge (diagram-standards → directional back-edge).

    ``corridor_y`` (optional) pins the loop-corridor line explicitly instead of
    allocating the next free one — set by the converging-edges coordinator so a
    group of edges meeting on one target's top face is ordered *smallest drop-x
    highest* (diagram-standards → *Converging edges*). ``None`` keeps the normal
    per-edge allocation."""
    src = obstacle_box(edge.source, obstacles)
    tgt = obstacle_box(edge.target, obstacles)
    others = _relevant_obstacles(edge, obstacles)

    entry = _contact_point(tgt, entry_pt)
    if bus is not None:
        return _route_return_bus(
            edge,
            src,
            tgt,
            exit_pt,
            entry_pt,
            allocator,
            obstacles,
            others,
            containers,
            bus == "above",
        )
    if exit_pt[1] is not None and exit_pt[1] >= 1.0:
        return _route_back_edge_down(
            edge, src, tgt, exit_pt, entry_pt, allocator, others, containers
        )
    # Loop corridor above the source by default, but BELOW when the source is in
    # the top band (no room above → the loop would rise above the account box) OR
    # when the target sits a full row or more below — the same rule
    # ``route_cross_region`` uses (:func:`_hcorridor_below`). Deciding this on
    # canvas room alone sent a downward back-edge (the worker → API-tier hop, whose
    # target is two rows below) UP into the edge tier's gap and then back down the
    # length of the diagram, when the clean lane was the inter-row gap right below
    # the source.
    below = _hcorridor_below(src, tgt) if lane_above is None else not lane_above
    first = _stair_first_waypoint(src, exit_pt, toward_down=below)
    # Vertical leg in the gap right of the source, distinct per gap.
    rise_x = _gap_column_x(allocator, src, edge.id)
    first = (rise_x, first[1])

    # Dedicated loop corridor in the row gap on the chosen side, keyed by the
    # physical row band + side so parallel back-edges from the same row get
    # distinct loop lanes rather than merging on one. The band and its two caption
    # clamps are the shared definition (:func:`_hcorridor_band`).
    row_low, row_high = _hcorridor_band(edge, src, tgt, below, containers)
    side = "below" if below else "above"
    # Shared horizontal-corridor namespace (see route_cross_region): a back-edge
    # and a cross-region run in the same band+side get distinct lanes. When the
    # converging coordinator pinned a line for this edge, reserve THAT line
    # (still marking it taken) so the group's drops are ordered correctly.
    _gap = f"hcorr-{side}:{int(src.y)}"
    if corridor_y is not None:
        loop_y = _snap(_pin_corridor(allocator, _gap, row_low, row_high, corridor_y))
    else:
        loop_y = _snap(_allocate_or_first(allocator, _gap, row_low, row_high))

    if entry_pt[1] <= 0.0:
        # TOP entry (Rule G: the target has no left gap — set by the pipeline):
        # run the loop corridor across, drop toward the target, and enter its top.
        across = _snap(entry[0])
        # v1.6.0: the DROP COLUMN must be free. ``across`` is the target's own
        # centre x, which is the right answer only when nothing else stands in that
        # column. On a stacked column — a load balancer over an app tier over the
        # API tier, all at one x — the drop ran straight through every icon above
        # the target, and ``_detour_clockwise_if_blocked`` then shoved it a few
        # pixels off their right border: a 370px vertical running two pixels from
        # two service glyphs, which reads as a second rail beside the column and is
        # exactly what diagram-standards forbids. Drop in a free gap column beside
        # the target instead and step across in the lane just above it.
        drop_x = _free_drop_column(tgt, across, loop_y, others, containers)
        if drop_x == across:
            waypoints = [
                first,
                (first[0], loop_y),
                (across, loop_y),
                (across, _snap(entry[1])),
            ]
        else:
            # Approach lane above the target's row, from the shared namespace (see
            # route_spine) so it cannot land on another run's corridor.
            band_lo, band_hi = _hcorridor_band(edge, tgt, tgt, False, containers)
            approach_y = _snap(
                _allocate_or_first(allocator, f"hcorr-above:{int(tgt.y)}", band_lo, band_hi)
            )
            waypoints = [
                first,
                (first[0], loop_y),
                (drop_x, loop_y),  # run across to the free column
                (drop_x, approach_y),  # drop beside the column
                (across, approach_y),  # step in above the target
                (across, _snap(entry[1])),  # descend into the top face
            ]
    else:
        # LEFT entry: run left in the loop corridor to the gap just left of the
        # target, then drop into its left face. Clamp so the turn stays on-canvas.
        left_x = _snap(max(tgt.x - (col_step() - ICON_SIZE) // 2, CONTAINER_PAD))
        waypoints = [
            first,
            (first[0], loop_y),
            (left_x, loop_y),
            (left_x, _snap(entry[1])),
        ]
    waypoints = _dedupe_axis_collapse(waypoints, first)
    route = [_contact_point(src, exit_pt)] + waypoints + [entry]
    route = _detour_clockwise_if_blocked(route, others)
    return _interior_waypoints(route)


def _shared_container(src: Box, tgt: Box, containers: dict[str, Box] | None) -> Box | None:
    """The innermost container holding BOTH ``src`` and ``tgt`` (or None)."""
    best: Box | None = None
    for c in (containers or {}).values():
        if _box_contains(c, src) and _box_contains(c, tgt):
            if best is None or (c.w * c.h) < (best.w * best.h):
                best = c
    return best


def _route_return_bus(
    edge: EdgeSpec,
    src: Box,
    tgt: Box,
    exit_pt: Contact,
    entry_pt: Contact,
    allocator: CorridorAllocator,
    obstacles: list[Box],
    others: list[Box],
    containers: dict[str, Box] | None,
    above: bool,
) -> list[Point]:
    """1.10.12 WS5 (C2): lay a leftward / response edge on the RETURN BUS.

    The ordinary back-edge loops in the row gap next to its SOURCE, so a reply
    leaving a lower row (or one whose span holds a taller column) runs its long
    horizontal between content rows and cuts every forward edge that crosses
    that gap (SEP 05 ``e7``: four crossings). The return bus is a dedicated lane
    OUTSIDE every content row the run spans: the band above the topmost node in
    the run's x-span (``above``) or below the bottommost footprint (``below``).
    It stays inside the innermost container that holds both endpoints (below
    its caption strip, above its bottom border), so the run never escapes it.

    Shape: exit right (stair step), rise / drop in the gap right of the source
    to the bus lane, run left along it, then

    * ``above`` + top entry — drop into the target's top (a free drop column
      when the target's own column is stacked);
    * left entry — descend / rise in a free lane in the gap left of the target
      column (off every container border) and step right into its left face.

    The bus lanes share the ``hcorr-<side>:<row>`` namespace of that band, so a
    bus run and an ordinary loop there get distinct lines. Contract-legal by
    construction (right exit, left/top entry)."""
    ex = _contact_point(src, exit_pt)
    entry = _contact_point(tgt, entry_pt)
    gap_w = col_step() - ICON_SIZE
    x_lo = min(src.x, tgt.x) - GRID
    x_hi = max(src.right, tgt.right) + gap_w
    span = [b for b in obstacles if not (b.right < x_lo or b.x > x_hi)] or [src, tgt]
    shared = _shared_container(src, tgt, containers)
    if shared is not None:
        span = [b for b in span if _box_contains(shared, b)] or [src, tgt]
    if above:
        edge_box = min(span, key=lambda b: (b.y, b.x))
        low = (edge_box.y - row_step()) + ICON_SIZE + LABEL_BAND + GRID
        high = edge_box.y - GRID
        low, high = _caption_free_band(low, high, containers, src)
        gap = f"hcorr-above:{int(edge_box.y)}"
    else:
        edge_box = max(span, key=lambda b: (b.bottom, -b.x))
        low = edge_box.y + ICON_SIZE + LABEL_BAND + GRID
        high = edge_box.y + row_step()
        if shared is not None:
            high = min(high, shared.bottom - GRID)
        gap = f"hcorr-below:{int(edge_box.y)}"
    if high - low < GRID:
        high = low + GRID
    # Replies leaving one source nest by rank (:func:`decide_return_bus_nesting`):
    # the inner run takes the lane nearest the content and the rise column
    # nearest the source, the outer run the next ones out, whatever the routing
    # order. An unranked run keeps the routing-order allocation.
    nest = getattr(allocator, "bus_rank", {}).get(edge.id)
    side_rank = nest["above" if above else "below"] if nest else None
    rise_x: float
    if side_rank is not None:
        depth = side_rank[1] - 1 - side_rank[0]
        bus_y = _snap(
            _allocate_nested(
                allocator, gap, low, high, depth, side_rank[1], from_high=above, inclusive=True
            )
        )
        gap_lo, gap_hi = allocator.column_gap(src.x, src.x + col_step())
        rise_x = _snap(
            _allocate_nested(
                allocator,
                f"vcol:{int(src.right)}",
                gap_lo,
                gap_hi,
                depth,
                side_rank[1],
                from_high=False,
            )
        )
    else:
        bus_y = _snap(_allocate_or_first(allocator, gap, low, high))
        rise_x = _gap_column_x(allocator, src, edge.id)

    first = _stair_first_waypoint(src, exit_pt, toward_down=not above)
    first = (rise_x, first[1])
    waypoints: list[Point] = [first, (rise_x, bus_y)]
    if above and entry_pt[1] is not None and entry_pt[1] <= 0.0:
        across = _snap(entry[0])
        drop_x = _free_drop_column(tgt, across, bus_y, others, containers)
        if drop_x == across:
            waypoints += [(across, bus_y), (across, _snap(entry[1]))]
        else:
            band_lo, band_hi = _hcorridor_band(edge, tgt, tgt, False, containers)
            approach_y = _snap(
                _allocate_or_first(allocator, f"hcorr-above:{int(tgt.y)}", band_lo, band_hi)
            )
            waypoints += [
                (drop_x, bus_y),
                (drop_x, approach_y),
                (across, approach_y),
                (across, _snap(entry[1])),
            ]
    else:
        host = _enclosing_container(tgt, containers)
        left_bound = tgt.x - gap_w
        if host is not None:
            left_bound = max(left_bound, host.x + GRID)
        lo_y, hi_y = sorted((bus_y, entry[1]))
        borders = [
            bx
            for c in (containers or {}).values()
            if not (c.bottom < lo_y or c.y > hi_y)
            for bx in (c.x, c.right)
        ]
        cands = [
            x
            for x in range(int(_snap(left_bound)), int(tgt.x - GRID) + 1, GRID)
            if x >= left_bound
            and all(abs(x - b) >= GRID for b in borders)
            and not any(b.x <= x <= b.right and not (b.bottom < lo_y or b.y > hi_y) for b in others)
        ]
        centre = (left_bound + tgt.x) / 2.0
        left_x = (
            min(cands, key=lambda x: (abs(x - centre), x))
            if cands
            else _snap(max(tgt.x - gap_w // 2, CONTAINER_PAD))
        )
        waypoints += [(left_x, bus_y), (left_x, _snap(entry[1]))]
    waypoints = _dedupe_axis_collapse(waypoints, first)
    route = [ex] + waypoints + [entry]
    route = _detour_clockwise_if_blocked(route, others)
    return _interior_waypoints(route)


def _route_back_edge_down(
    edge: EdgeSpec,
    src: Box,
    tgt: Box,
    exit_pt: Contact,
    entry_pt: Contact,
    allocator: CorridorAllocator,
    others: list[Box],
    containers: dict[str, Box] | None,
) -> list[Point]:
    """Rule K (1.10.3): a back-edge to a target BELOW-LEFT, from the BOTTOM face.

    Drop from the bottom exit into the row gap below the source, run left, then:

    * **top entry** — drop straight into the target's top-centre;
    * **left entry** (something stands in the target's column above it) — run
      further left to a free lane in the gap beside the target's column, clear of
      every container border, descend to the target's centre row and step right
      into its left face.

    Siblings from one source share the gap, so the lane is chosen by shape, not
    by arrival order: a left-entry branch (it turns farthest out, from the
    bottom-left band) takes the UPPER lane and a top-entry branch the lower one.
    Their stubs then diverge from the face and no drop cuts a sibling's run."""
    ex = _contact_point(src, exit_pt)
    entry = _contact_point(tgt, entry_pt)
    row_low, row_high = _hcorridor_band(edge, src, tgt, True, containers)
    # Never a lane ON a container border (a run along a box edge reads as part
    # of the edge): drop grid lines within one step of any top/bottom border the
    # run's x-span crosses.
    x_lo, x_hi = min(src.x, tgt.x), max(src.right, tgt.right)
    hborders = [
        by
        for c in (containers or {}).values()
        if not (c.right < x_lo or c.x > x_hi)
        for by in (c.y, c.bottom)
    ]
    lanes = [
        y
        for y in range(int(_snap(row_low)), int(row_high) + 1, GRID)
        if row_low <= y <= row_high and all(abs(y - b) >= GRID for b in hborders)
    ]
    left_entry = entry_pt[0] is not None and entry_pt[0] <= 0.0
    if not lanes:
        lane_y = _snap((row_low + row_high) / 2.0)
    elif left_entry:
        lane_y = lanes[0]
    else:
        lane_y = lanes[-1]
    _pin_corridor(allocator, f"hcorr-below:{int(src.y)}", row_low, row_high, lane_y)
    if not left_entry:
        waypoints = [(ex[0], lane_y), (_snap(entry[0]), lane_y)]
    else:
        # A free lane left of the target's column: inside the outermost box that
        # holds both ends, never on a container border (diagram-standards → a
        # long vertical never coincides with a container border).
        outer = _enclosing_container(src, containers)
        left_edge = outer.x if outer is not None else 0.0
        lo_y, hi_y = lane_y, entry[1]
        borders = [
            bx
            for c in (containers or {}).values()
            if not (c.bottom < lo_y or c.y > hi_y)
            for bx in (c.x, c.right)
        ]
        cands = [
            x
            for x in range(int(_snap(left_edge + GRID)), int(tgt.x - GRID) + 1, GRID)
            if all(abs(x - b) >= GRID for b in borders)
            and not any(b.x <= x <= b.right and not (b.bottom < lo_y or b.y > hi_y) for b in others)
        ]
        centre = (left_edge + tgt.x) / 2.0
        left_x = min(cands, key=lambda x: (abs(x - centre), x)) if cands else _snap(tgt.x - GRID)
        waypoints = [(ex[0], lane_y), (left_x, lane_y), (left_x, _snap(entry[1]))]
    return _interior_waypoints([ex] + waypoints + [entry])


ROUTERS: dict[str, Callable[..., list[Point]]] = {
    "straight": route_straight,
    "spine": route_spine,
    "fan-out-row": route_fan_out_row,
    "cross-region": route_cross_region,
    "back-edge": route_back_edge,
}


def route_edge(
    edge: EdgeSpec,
    exit_pt: Contact,
    entry_pt: Contact,
    allocator: CorridorAllocator,
    obstacles: list[Box],
    containers: dict[str, Box] | None = None,
    lane_above: bool | None = None,
    corridor_y: float | None = None,
    turn_near_target: bool = False,
    bus: str | None = None,
    lift_over: bool = False,
) -> list[Point]:
    """Classify ``edge`` and dispatch to the matching ``route_<kind>`` router.

    ``bus`` (1.10.12 WS5) routes a leftward / response edge on the return bus
    (:func:`_route_return_bus`) whatever its class: the variant generator only
    offers it for an edge whose target sits left of its source.


    A thin convenience over :func:`classify_edge` + :data:`ROUTERS`. Raises
    :class:`UnclassifiableEdgeError` (via :func:`classify_edge`) for an edge that
    matches no class — the engine never guesses a route (Req 7.1).

    ``containers`` (optional) lets the corridor routers keep their horizontal lane
    clear of a container's top caption band (v1.5.1; generalised to every
    container in the band by :func:`_caption_free_band` in v1.6.0, which also
    brought ``fan-out-row`` into the set — an account-row fan-out reaching past a
    region VPC otherwise dipped into its caption). Routers that allocate no
    horizontal corridor ignore it, so synthetic specs that pass no containers are
    byte-unchanged.

    ``corridor_y`` (optional) pins the horizontal loop-corridor line for a
    converging cross-region / back-edge hop (:func:`decide_converging_corridors`
    in the pipeline). Forwarded only to those two routers; the others ignore it,
    so a router called directly is unchanged."""
    if bus is not None:
        return route_back_edge(edge, exit_pt, entry_pt, allocator, obstacles, containers, bus=bus)
    placed = {b.id: b for b in obstacles}
    kind = classify_edge(edge, placed)
    if kind in ("cross-region", "back-edge"):
        return ROUTERS[kind](
            edge,
            exit_pt,
            entry_pt,
            allocator,
            obstacles,
            containers,
            lane_above,
            corridor_y,
            turn_near_target,
        )
    if kind == "fan-out-row":
        return ROUTERS[kind](
            edge,
            exit_pt,
            entry_pt,
            allocator,
            obstacles,
            containers,
            lane_above,
            lift_over,
        )
    if kind == "spine":
        return ROUTERS[kind](edge, exit_pt, entry_pt, allocator, obstacles, containers)
    return ROUTERS[kind](edge, exit_pt, entry_pt, allocator, obstacles)


# -- boundary-to-boundary edges (1.10.12 WS10, C15) -------------------------


def container_edge_contacts(src: Box, tgt: Box) -> tuple[Contact, Contact]:
    """Return ``(exit, entry)`` faces for an edge anchored on container boxes.

    A boundary-to-boundary relationship (VPC/VCN peering, a transit-gateway
    attachment) is drawn between two container FACES, under the SAME directional
    contract every node edge obeys (diagram-standards → *The directional
    contract*): the edge **exits** the source container on its **right or
    bottom** face and **enters** the target container on its **left or top**
    face. The face is chosen from the relative placement of the two boxes, so a
    peer to the right is reached right→left and a peer below is reached
    bottom→top — never a left exit or a right entry.

    An endpoint may also be a NODE box (a node ↔ container peering); the same
    rule applies, since the contract is a property of the two boxes, not of what
    they represent."""
    # The two boxes are either side-by-side (columns disjoint), stacked (rows
    # disjoint, columns overlap), or diagonally offset. The dominant axis picks
    # the face pair; the contract then fixes which face.
    cols_disjoint = tgt.x >= src.right or src.x >= tgt.right
    rows_disjoint = tgt.y >= src.bottom or src.y >= tgt.bottom
    below = tgt.y >= src.bottom  # target clearly below the source
    right = tgt.x >= src.x  # target not to the left of the source
    if rows_disjoint and not cols_disjoint and below:
        # Stacked with overlapping columns → a clean vertical: bottom → top.
        return (0.5, 1.0), (0.5, 0.0)
    # Otherwise prefer the horizontal pair (right → left), which is the default
    # contract exit; fall back to a bottom exit only when the target is below
    # AND to the left (no contract-legal right route without a long loop).
    if right or not below:
        return (1.0, 0.5), (0.0, 0.5)
    return (0.5, 1.0), (0.0, 0.5)  # below-left: bottom exit, left entry


def route_container_edge(src: Box, tgt: Box, exit_pt: Contact, entry_pt: Contact) -> list[Point]:
    """Route a boundary-to-boundary edge as one orthogonal L between two faces.

    Deterministic and contract-legal: the exit contact leaves the source face
    along its outward normal (right → horizontal first, bottom → vertical first)
    and the entry contact meets the target face head-on (left → horizontal last,
    top → vertical last). The single corner between the two legs is emitted
    explicitly so draw.io never inserts one of its own
    (diagram-standards → *Every leg is explicitly axis-aligned*); when the two
    contacts already share a row or column no corner is needed. The waypoints
    are the interior corner(s); :func:`orthogonalise_route` in the pipeline then
    reconciles them with the grid-snapped contact points, exactly as for a node
    edge."""
    ex, ey = _contact_point(src, exit_pt)
    nx, ny = _contact_point(tgt, entry_pt)
    if abs(ex - nx) < 1e-9 or abs(ey - ny) < 1e-9:
        return []  # already aligned on one axis → one straight segment
    exit_horizontal = exit_pt[0] in (0.0, 1.0)  # right/left face → leave H
    entry_horizontal = entry_pt[0] in (0.0, 1.0)  # left/right face → arrive H
    if exit_horizontal and entry_horizontal:
        # right → left: H out, drop/rise in a mid corridor, H into the target.
        midx = _snap((ex + nx) / 2.0)
        return [(midx, ey), (midx, ny)]
    if (not exit_horizontal) and (not entry_horizontal):
        # bottom → top: V out, across in a mid corridor, V into the target.
        midy = _snap((ey + ny) / 2.0)
        return [(ex, midy), (nx, midy)]
    if exit_horizontal and not entry_horizontal:
        # right → top: H out to the target's column, then V down into its top.
        return [(nx, ey)]
    # bottom → left: V out to the target's row, then H into its left face.
    return [(ex, ny)]


def container_edge_crosses_node(pts: list[Point], obstacles: list[Box]) -> bool:
    """True when the polyline ``pts`` passes through any box in ``obstacles``."""
    return any(
        segment_crosses_box(p, q, b) for p, q in zip(pts, pts[1:], strict=False) for b in obstacles
    )


def detour_container_edge(
    src: Box,
    tgt: Box,
    src_parent: Box | None,
    tgt_parent: Box | None,
    obstacles: list[Box],
) -> tuple[Contact, Contact, list[Point]] | None:
    """A contract-legal route for a container edge that avoids ``obstacles`` (1.22.0).

    The default face-to-face route (:func:`container_edge_contacts`) runs a
    straight or one-corner line between the two boxes, which cuts straight
    through any node drawn between them (a regional service next to the source
    VPC) and so reads as starting at the enclosing region's face. This detour
    leaves the source on its **bottom** face, runs along the lane in the margin
    between the source and its enclosing container, then enters the target's
    **left** face from the lane in the margin left of the target. Both lanes sit
    inside the enclosing containers' own padding, so no node is touched.

    Returns ``(exit, entry, interior waypoints)``, or ``None`` when the target
    is not to the right of the source, the margins are too thin for a lane, or
    the detour crosses an obstacle itself (the caller keeps the default)."""
    if tgt.x <= src.right:
        return None
    lane_y = (
        _snap((src.bottom + src_parent.bottom) / 2.0)
        if src_parent is not None and src_parent.bottom - src.bottom >= 2 * GRID
        else None
    )
    # The entry lane sits two grid steps left of the target face: one step clear of
    # the enclosing container's border, with a two-step arrow approach.
    lane_x = (
        tgt.x - 2 * GRID if tgt_parent is not None and tgt.x - tgt_parent.x >= 3 * GRID else None
    )
    if lane_y is None or lane_x is None or not src.bottom < lane_y:
        return None
    exit_pt, entry_pt = (0.5, 1.0), (0.0, 0.5)
    ex, _ = _contact_point(src, exit_pt)
    _, ny = _contact_point(tgt, entry_pt)
    pts = [(ex, lane_y), (lane_x, lane_y), (lane_x, ny)]
    if lane_x <= ex or container_edge_crosses_node(
        [_contact_point(src, exit_pt), *pts, _contact_point(tgt, entry_pt)], obstacles
    ):
        return None
    return exit_pt, entry_pt, pts


# -- small shared router utilities ------------------------------------------


def obstacle_box(node_id: str, obstacles: list[Box]) -> Box:
    """Return the placed box for ``node_id`` from the obstacle list."""
    for b in obstacles:
        if b.id == node_id:
            return b
    raise SpecError(f"router given no placed box for node {node_id!r}")


def _pin_corridor(
    allocator: CorridorAllocator, gap_id: str, low: float, high: float, y: float
) -> float:
    """Reserve an EXPLICIT corridor line ``y`` in a gap, marking it taken.

    The converging-edges coordinator (:func:`decide_converging_corridors` in the
    pipeline) decides the loop-corridor y for a whole group of edges that meet on
    one target's top face *together* — a per-run allocation cannot, because the
    run that must sit HIGHER (the edge whose vertical drop is leftmost) is not
    always the one routed first. So the pipeline hands each such edge its y and
    the router pins it here instead of calling :func:`_allocate_or_first`.

    Pinning still goes through the allocator's occupancy so the reserved line is
    marked **taken**: any other long-haul run sharing this ``hcorr`` gap then
    allocates a DIFFERENT line, exactly as if the line had been handed out
    normally (``check_corridor_sharing`` stays clean by construction). ``y`` is
    snapped to the grid; the gap is registered so its span is known."""
    allocator.register_gap(gap_id, low, high)
    line = int(_snap(y))
    taken = allocator._taken.setdefault(gap_id, set())
    taken.add(line)
    if gap_id in allocator._free:
        allocator._free[gap_id] = [ln for ln in allocator._free[gap_id] if ln != line]
    return float(line)


def _allocate_or_first(allocator: CorridorAllocator, gap_id: str, low: float, high: float) -> float:
    """Allocate a corridor line, tolerating a degenerate (empty) gap.

    A router occasionally faces a gap too narrow to hold a stride-spaced line
    (adjacent boxes, or a row gap trimmed to 30px by a container caption strip).
    Rather than fail, step down through progressively tighter options:

    1. the normal **strided** allocation (``2·GRID`` apart — visibly separate);
    2. a **dense** allocation at ``GRID`` spacing
       (:meth:`CorridorAllocator.allocate_dense`) — tighter but still distinct;
    3. only then the gap **midpoint**, which may coincide with another run.

    Step 2 exists because step 3 silently merges corridors: three runs asking for
    the one strided line above the app row all fell back to the same midpoint, so
    two of them shared a lane and the repair loop could not separate them (they
    were not *allocated* anywhere, so bumping one moved it onto the other). The
    repair loop still widens genuinely exhausted gaps; here the router just needs a
    deterministic corridor coordinate, and preferring a free line over a colliding
    one is strictly better."""
    try:
        return allocator.allocate(gap_id, low, high)
    except CorridorExhaustedError:
        pass
    try:
        return allocator.allocate_dense(gap_id, low, high)
    except CorridorExhaustedError:
        return _snap((low + high) / 2.0)


def _dedupe_axis_collapse(waypoints: list[Point], first: Point) -> list[Point]:
    """Drop consecutive duplicate waypoints while preserving the first stair step.

    The first waypoint (``first``) always changes both axes off the exit (the
    no-collapse rule); this only removes *later* points that coincide with their
    predecessor, keeping the emitted polyline minimal and orthogonal."""
    out: list[Point] = []
    for pt in waypoints:
        if not out or out[-1] != pt:
            out.append(pt)
    return out


#: Tolerance + minimum-run length for the border-clearance nudge. Kept in step
#: with ``geometry._BORDER_RIDE_TOL`` / ``_BORDER_RIDE_MIN_LEN`` (the lint gate
#: this pass keeps clean): a corridor landing strictly closer than one grid step
#: to a border (1.13.0; 4px before) is nudged, but only when the leg is a long
#: run (>= one STAIR_STEP), not a short entry/exit stub crossing the border.
_BORDER_CLEAR_TOL = GRID - 0.5
_BORDER_CLEAR_MIN_LEN = STAIR_STEP


def nudge_off_container_borders(
    exit_pt: Point,
    points: list[Point],
    entry_pt: Point,
    src: Box,
    tgt: Box,
    containers: dict[str, Box] | None,
) -> list[Point]:
    """Step any long axis-aligned leg that RIDES a container border one grid line
    deeper into the gap, away from the box. Returns the rewritten **interior**
    waypoints (the contacts are passed in for context but never moved).

    A vertical corridor is a whole-``GRID`` multiple; a Boundary container's
    right/bottom edge is **not** grid-aligned (it wraps a 78px icon plus padding,
    ending at e.g. 728). So a corridor allocated at ``source_right + GRID`` can
    land ~2px past that border and read as riding it — the
    ``edge-on-container-border`` defect. The ``CorridorAllocator`` avoids other
    edges, not borders, so this post-pass applies the diagram-standards rule
    *"step to the nearest grid line in the gap that clears every border it would
    otherwise ride"* to the finished polyline, moving **both** waypoints of the
    offending leg together so the route stays orthogonal.

    The two pinned contacts (``exit_pt`` / ``entry_pt``) are never moved, so the
    edge stays attached to both faces; only interior waypoints shift. A leg
    parallel to and coincident with a border is nudged to the first grid line ≥
    ``GRID`` clear of that border on the side away from the box interior.
    Deterministic and scoped: a route with no border-riding leg is unchanged, so
    the diagram is byte-identical unless it has this precise defect."""
    if not containers or len(points) < 2:
        return points
    boxes = list(containers.values())
    n = len(points)
    # Full polyline with contacts pinned at the ends; interior indices 1..n.
    poly = [list(exit_pt)] + [list(p) for p in points] + [list(entry_pt)]

    def _movable(idx: int) -> bool:
        return 1 <= idx <= n  # interior points only (0 and n+1 are contacts)

    for i in range(1, n + 1):
        # Consider the two legs incident to interior point i.
        for j in (i - 1, i + 1):
            x0, y0 = poly[i]
            xj, yj = poly[j]
            vertical = abs(xj - x0) < 1 and abs(yj - y0) >= _BORDER_CLEAR_MIN_LEN
            horizontal = abs(yj - y0) < 1 and abs(xj - x0) >= _BORDER_CLEAR_MIN_LEN
            if not (vertical or horizontal):
                continue
            lo, hi = sorted((y0, yj)) if vertical else sorted((x0, xj))
            for c in boxes:
                if vertical:
                    if hi < c.y or lo > c.bottom:
                        continue
                    for edge_x, inward in ((c.x, +1), (c.right, -1)):
                        if abs(x0 - edge_x) <= _BORDER_CLEAR_TOL:
                            # 1.13.0: a leg already on the INSIDE of the
                            # border steps further inside, so a route between
                            # two members never leaves its box; one on or
                            # outside the border steps out into the gap.
                            way = inward if (x0 - edge_x) * inward > 0 else -inward
                            new_x = _snap(edge_x + way * GRID)
                            if abs(new_x - edge_x) < GRID:
                                new_x = _snap(edge_x + way * 2 * GRID)
                            # Move both ends of THIS vertical leg (i and its
                            # axis-sharing neighbour j) that are interior.
                            for k in (i, j):
                                if _movable(k) and abs(poly[k][0] - x0) < 1:
                                    poly[k][0] = new_x
                else:
                    if hi < c.x or lo > c.right:
                        continue
                    for edge_y, inward in ((c.y, +1), (c.bottom, -1)):
                        if abs(y0 - edge_y) <= _BORDER_CLEAR_TOL:
                            way = inward if (y0 - edge_y) * inward > 0 else -inward
                            new_y = _snap(edge_y + way * GRID)
                            if abs(new_y - edge_y) < GRID:
                                new_y = _snap(edge_y + way * 2 * GRID)
                            for k in (i, j):
                                if _movable(k) and abs(poly[k][1] - y0) < 1:
                                    poly[k][1] = new_y
    return [(p[0], p[1]) for p in poly[1 : n + 1]]


def _corner_detour(p: Point, q: Point, obstacles: list[Box]) -> list[Point]:
    """Return the detour waypoint(s) that route a blocked ``p``→``q`` run around.

    A straight segment with no interior vertex is bent into an orthogonal detour
    that steps **off the blocked line** clockwise (up for a horizontal run, right
    for a vertical run), just past the blocking obstacles' band, then back to the
    far endpoint. Returns:

    * a single **L-corner** (share p.x/q.y or q.x/p.y) when one clears both legs
      — the ordinary case where the endpoints are not collinear;
    * a **two-waypoint** staple (off-line, across, back) when the run is
      axis-collinear with its endpoints (both on the blocked line), since a
      single corner would stay on that line.

    Endpoints are never returned, so the edge stays pinned to both node faces."""
    blockers = _obstacles_between(p, q, obstacles)
    for corner in ((_snap(p[0]), _snap(q[1])), (_snap(q[0]), _snap(p[1]))):
        if (
            corner not in (p, q)
            and not _obstacles_between(p, corner, obstacles)
            and not _obstacles_between(corner, q, obstacles)
        ):
            return [corner]
    # Collinear run: a two-waypoint staple past the blockers' band, clockwise.
    if abs(p[1] - q[1]) <= 1 and blockers:  # horizontal → lift up
        off = _snap(min(b.y for b in blockers) - GRID)
        return [(_snap(p[0]), off), (_snap(q[0]), off)]
    if abs(p[0] - q[0]) <= 1 and blockers:  # vertical → shift right
        off = _snap(max(b.x + b.w for b in blockers) + GRID)
        return [(off, _snap(p[1])), (off, _snap(q[1]))]
    return [(_snap(p[0]), _snap(q[1]))]


def _detour_clockwise_if_blocked(route: list[Point], obstacles: list[Box]) -> list[Point]:
    """Nudge any blocked straight segment clockwise by one corridor, in place.

    Walks the emitted polyline; where a segment would cut an unrelated obstacle
    (tested with the *same* :func:`geometry.segment_crosses_box` predicate the
    validator uses), it shifts the segment's free axis by one ``GRID`` step
    clockwise (obstacle kept on the edge's left) and retries, up to a small
    bound. Deterministic: a fixed turn direction means two agents routing the
    same edge produce the same detour (Req 7.7).

    Mutates ``route`` in place AND returns it, so a caller can capture the
    detoured polyline. The pinned endpoints (``route[0]`` exit contact,
    ``route[-1]`` entry contact) are never moved — only the interior corridor
    waypoints shift — so the edge stays attached to both nodes; the caller reads
    the detoured interior back with :func:`_interior_waypoints`.

    A **two-point** route (``[exit, entry]``, no interior) whose single straight
    segment is blocked has no interior vertex to shift, so an L-shaped corner
    waypoint is inserted (clockwise) once — turning the blocked straight run into
    a two-leg detour around the obstacle without moving either pinned end."""
    if len(route) == 2 and _obstacles_between(route[0], route[1], obstacles):
        route[1:1] = _corner_detour(route[0], route[1], obstacles)
    for i in range(len(route) - 1):
        for _ in range(4):  # bounded clockwise nudges
            blocked = _obstacles_between(route[i], route[i + 1], obstacles)
            if not blocked:
                break
            x0, y0 = route[i]
            x1, y1 = route[i + 1]
            # Never move the pinned endpoints (exit/entry contact points); only
            # an interior vertex of a blocked segment may shift onto the next
            # corridor lane, so the edge remains connected to both node faces.
            if abs(x1 - x0) <= 1:  # vertical segment → shift x clockwise (right)
                if i > 0:
                    route[i] = (_snap(x0 + GRID), y0)
                if i + 1 < len(route) - 1:
                    route[i + 1] = (_snap(x1 + GRID), y1)
            else:  # horizontal segment → shift y clockwise (up)
                if i > 0:
                    route[i] = (x0, _snap(y0 - GRID))
                if i + 1 < len(route) - 1:
                    route[i + 1] = (x1, _snap(y1 - GRID))
    return route


def _interior_waypoints(route: list[Point]) -> list[Point]:
    """Return a route's interior corridor waypoints (drop the pinned endpoints).

    A router emits ``[exit_contact] + waypoints + [entry_contact]`` and stores
    only the interior ``waypoints`` on the edge (draw.io re-derives the two
    contact points from ``exitX/entryX``). After :func:`_detour_clockwise_if_blocked`
    shifts a blocked interior vertex, this reads the corrected interior back so
    the detour actually reaches the emitted geometry."""
    return list(route[1:-1])
