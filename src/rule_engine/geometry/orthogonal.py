"""Geometry: orthogonal (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

import math
from collections.abc import Sequence

from rule_engine.diagram_layout import STAIR_STEP
from rule_engine.geometry.model import GRID, Box

# Tolerance for reading a draw.io unit-square fraction as lying *on* a face. The
# shared builder deliberately starts a stub a hair beyond the perimeter
# (``exitX=1.0256`` with ``exitPerimeter=0``) so the arrow does not bite into the
# glyph, so the right/bottom faces are matched with ">= 1.0", not "== 1.0".
_FACE_EPS = 1e-9


#: The faces an edge may legally leave its source from (right or bottom).
_LEGAL_EXIT_FACES = frozenset({"right", "bottom"})


#: The faces an edge may legally arrive at its target on (left or top).
_LEGAL_ENTRY_FACES = frozenset({"left", "top"})


def contact_faces(x: float | None, y: float | None) -> frozenset[str]:
    """Return the unit-square faces a contact point lies on.

    A draw.io contact point is a fraction of the node box: ``x`` grows right,
    ``y`` grows downward. A coordinate at an extreme puts the point **on** that
    face, so ``(1, 0.5)`` is the right face, ``(0.5, 0)`` the top face, and a
    corner such as ``(1, 0)`` lies on **two** faces (right *and* top).

    A coordinate strictly between the extremes is a *band* position that names no
    face — ``(0.5, None)`` pins only how far right along an unspecified side the
    stub sits — so the returned set is empty and the caller falls back to judging
    the lean.
    """
    faces: set[str] = set()
    if x is not None:
        if x >= 1.0 - _FACE_EPS:
            faces.add("right")
        elif x <= _FACE_EPS:
            faces.add("left")
    if y is not None:
        if y >= 1.0 - _FACE_EPS:
            faces.add("bottom")
        elif y <= _FACE_EPS:
            faces.add("top")
    return frozenset(faces)


#: The step, in model units, between successive samples along a segment. Chosen
#: well below the smallest obstacle dimension the engine draws (a 78×78 icon,
#: and a ~30px label band) so no obstacle can slip entirely between two samples
#: on a long run. A fixed sample *count* (the old 61) under-sampled a wide
#: landscape run — its spacing exceeded a 78px icon, so a thin obstacle sitting
#: between two samples was missed (a false-negative crossing). Sampling by a
#: fixed *step* instead keeps the density constant regardless of run length.
_SEGMENT_SAMPLE_STEP = 8.0


def segment_crosses_box(
    p: tuple[float, float], q: tuple[float, float], b: Box, inset: float = 2.0
) -> bool:
    """Return True when the straight segment ``p``→``q`` passes through box ``b``.

    This is the **single** segment-sampling obstacle predicate: the straight run
    is sampled at a fixed spatial *step* (:data:`_SEGMENT_SAMPLE_STEP` model
    units, ≪ a 78px icon) rather than a fixed number of points, so the sample
    density stays constant on both a short stub and a multi-thousand-pixel
    landscape run — a thin obstacle can never fall entirely between two samples.
    A sample counts as a crossing only when it lands strictly inside ``b``
    shrunk by ``inset`` on every side, so a mere graze of a border is not a
    crossing. :func:`check_edge_routing` uses it to decide whether a
    waypoint-free edge cuts an unrelated node, and the layout engine's routers
    reuse the *same* predicate as their obstacle test so the router and the
    validator agree by construction (design.md → Routing)."""
    dx = q[0] - p[0]
    dy = q[1] - p[1]
    lo_x, hi_x = b.x + inset, b.right - inset
    lo_y, hi_y = b.y + inset, b.bottom - inset
    if lo_x > hi_x or lo_y > hi_y:
        return False  # the inset swallows the box: nothing inside
    # 1.10.6: answer the SAME question the fixed-step sampling asks, but in O(1).
    # Quick reject on bounding boxes first (the overwhelmingly common case: the
    # segment is nowhere near the box), then compute the parameter interval
    # [t0, t1] over which the segment lies inside the inset box and test only the
    # few sample indices bordering it with the original inequality. Any sample
    # farther than one step from the interval is outside by a full step, so the
    # verdict is byte-identical to sampling every ``i / steps`` — and the
    # geometry rules become cheap enough to score inside the layout solver.
    if (
        max(p[0], q[0]) < lo_x
        or min(p[0], q[0]) > hi_x
        or max(p[1], q[1]) < lo_y
        or min(p[1], q[1]) > hi_y
    ):
        return False
    length = (dx * dx + dy * dy) ** 0.5
    # At least 61 samples (the historical floor for short runs), and more for a
    # long run so spacing never exceeds _SEGMENT_SAMPLE_STEP.
    steps = max(60, int(length / _SEGMENT_SAMPLE_STEP))
    t0, t1 = 0.0, 1.0
    for d, start, lo, hi in ((dx, p[0], lo_x, hi_x), (dy, p[1], lo_y, hi_y)):
        if d == 0:
            if not (lo <= start <= hi):
                return False
            continue
        a, c = (lo - start) / d, (hi - start) / d
        if a > c:
            a, c = c, a
        t0, t1 = max(t0, a), min(t1, c)
    n0, n1 = t0 * steps, t1 * steps
    if n1 - n0 > 3:
        return True  # a sample sits a full step inside
    first = max(0, int(math.floor(n0)) - 1)
    last = min(steps, int(math.ceil(n1)) + 1)
    for i in range(first, last + 1):
        t = i / steps
        px = p[0] + dx * t
        py = p[1] + dy * t
        if lo_x <= px <= hi_x and lo_y <= py <= hi_y:
            return True
    return False


#: Border-ride band (1.10.12 WS7). INSIDE the box a leg up to this far from the
#: border is a ride: it is the band ``segment_crosses_box``'s default 2px inset
#: deliberately ignores, so the two tests together leave no blind strip.
BORDER_RIDE_INSIDE = 2.0


#: OUTSIDE the box a leg up to this far from the border is a ride: half the
#: 1.5pt edge stroke (0.75) rounded up, i.e. the drawn line still overlaps the
#: glyph's edge pixels. A leg one or more full pixels clear of the icon is a
#: near-miss, not a crossing (the k8s landscape ``e8`` runs 2px off ``cm``).
BORDER_RIDE_OUTSIDE = 1.0


def segment_rides_box_border(
    p: tuple[float, float],
    q: tuple[float, float],
    b: Box,
    inside: float = BORDER_RIDE_INSIDE,
    outside: float = BORDER_RIDE_OUTSIDE,
    min_overlap: float = float(GRID),
) -> bool:
    """Return True when the axis-aligned leg ``p``→``q`` is drawn ON a border of ``b``.

    :func:`segment_crosses_box` shrinks the box by a 2px inset so a graze is not
    a crossing — which also makes it blind to a leg lying exactly on an icon's
    border. The SEP 06 v3 ``e8`` run (``y = 360`` from ``x = 580`` to ``1390``)
    rides S3's top edge (``y = 360``, ``x 1130..1208``) for the icon's full
    width: on the canvas the line is drawn over the glyph's edge and through
    both S3 entry contacts, yet no rule fired (C12).

    A horizontal leg whose ``y`` lies on the box top or bottom — at most
    ``inside`` into the box or ``outside`` beyond it — or a vertical leg whose
    ``x`` lies likewise on its left or right, and that overlaps the box's extent
    along the leg by at least ``min_overlap`` (one grid step, so touching a
    corner is not a ride), is reported. Diagonal legs are never a ride."""
    (px, py), (qx, qy) = p, q
    if abs(py - qy) <= AXIS_EPS:
        near, far, lo, hi = b.y, b.bottom, b.x, b.right
        coord, a0, a1 = py, min(px, qx), max(px, qx)
    elif abs(px - qx) <= AXIS_EPS:
        near, far, lo, hi = b.x, b.right, b.y, b.bottom
        coord, a0, a1 = px, min(py, qy), max(py, qy)
    else:
        return False
    on_near = near - outside <= coord <= near + inside
    on_far = far - inside <= coord <= far + outside
    if not (on_near or on_far):
        return False
    return min(a1, hi) - max(a0, lo) >= min_overlap


def _orthogonal_knee(a: tuple[float, float], b: tuple[float, float]) -> list[tuple[float, float]]:
    """Return the axis-aligned vertices draw.io draws for the leg ``a``→``b``.

    An ``orthogonalEdgeStyle`` edge never draws a diagonal: a leg between two
    points that differ on both axes renders as an L — **horizontal first**, then
    vertical. That horizontal-first choice is what the exported golden PNGs show
    (``e5`` runs horizontal to the waypoint's x then drops vertically, clear of
    ``vertex-ai``; the devoxx ``e8`` runs horizontal at the exit's y, into
    ``rds``), so modelling the knee as H-first reproduces the real render and
    keeps all twelve goldens clean while catching the ``e8`` crossing. A leg that
    is already axis-aligned (shares an x or a y within 1px) is returned as-is."""
    (x0, y0), (x1, y1) = a, b
    if abs(x1 - x0) < 1 or abs(y1 - y0) < 1:
        return [a, b]
    return [a, (x1, y0), b]


def _departure_pierces_source(
    exit_pt: tuple[float, float],
    first: tuple[float, float],
    exit_frac: tuple[float | None, float | None],
    source: Box,
) -> bool:
    """Return True when the first leg leaves ``exit_pt`` INTO the source glyph.

    Mirror of :func:`_approach_pierces_target` for the exit end: a right exit
    must head right (``first_x >= exit_x``), a left exit left, a bottom exit
    down, a top exit up. Only a clearly inward first leg (beyond a 2px
    tolerance) is a pierce. A corner contact lies on two faces and is not
    judged (only a contact strictly inside a face's span is)."""
    fx, fy = exit_frac
    ax, ay = first
    ex, ey = exit_pt
    tol = 2.0
    if fy is not None and 0.0 < fy < 1.0 and fx is not None:
        if fx >= 1.0 and ax < ex - tol:
            return True
        if fx <= 0.0 and ax > ex + tol:
            return True
    if fx is not None and 0.0 < fx < 1.0 and fy is not None:
        if fy >= 1.0 and ay < ey - tol:
            return True
        if fy <= 0.0 and ay > ey + tol:
            return True
    return False


def _approach_pierces_target(
    approach: tuple[float, float],
    entry_pt: tuple[float, float],
    entry_frac: tuple[float | None, float | None],
    target: Box,
) -> bool:
    """Return True when the final leg reaches ``entry_pt`` from the wrong side.

    ``approach`` is the last polyline vertex before the entry contact
    ``entry_pt`` (in absolute coords); ``entry_frac`` is the pinned
    ``(entryX, entryY)`` fraction; ``target`` is the target box. A pinned entry
    contact sits on one face of the target; the leg arriving at it must come from
    OUTSIDE that face, or it crosses the icon body to reach the contact:

    * a TOP entry (``entryY == 0``) must be approached from ABOVE
      (``approach_y < entry_y``);
    * a BOTTOM entry (``entryY == 1``) from BELOW (``approach_y > entry_y``);
    * a LEFT entry (``entryX == 0``) from the LEFT (``approach_x < entry_x``);
    * a RIGHT entry (``entryX == 1``) from the RIGHT (``approach_x > entry_x``).

    Only a clearly wrong-side approach (beyond a small tolerance, and while the
    approach is within the icon's cross-extent so it truly overlaps the glyph) is
    a pierce, so an orthogonal leg that meets the face squarely is never flagged.
    """
    fx, fy = entry_frac
    ax, ay = approach
    ex, ey = entry_pt
    tol = 2.0
    # TOP / BOTTOM faces: the approach x must be within the icon's x-extent for
    # the vertical leg to actually run through the glyph.
    if fy is not None and fy <= 0.0:  # top face → must come from above
        if target.x + tol < ax < target.right - tol and ay > ey + tol:
            return True
    if fy is not None and fy >= 1.0:  # bottom face → must come from below
        if target.x + tol < ax < target.right - tol and ay < ey - tol:
            return True
    # LEFT / RIGHT faces: the approach y must be within the icon's y-extent.
    if fx is not None and fx <= 0.0:  # left face → must come from the left
        if target.y + tol < ay < target.bottom - tol and ax > ex + tol:
            return True
    if fx is not None and fx >= 1.0:  # right face → must come from the right
        if target.y + tol < ay < target.bottom - tol and ax < ex - tol:
            return True
    return False


# --------------------------------------------------------------------------- #
# Route orthogonalisation (v1.6.0)
#
# An ``orthogonalEdgeStyle`` edge never draws a diagonal. When two consecutive
# points of a route are not axis-aligned, draw.io inserts its own corner and
# **chooses which way it turns** — so a diagonal pair in the source is not a
# diagonal on screen, it is a corner the author did not specify. That is how an
# edge ends up grazing a glyph or sliding along a container border even though
# every waypoint looked deliberate.
#
# Measured across the shipped corpus before v1.6.0, 30 routed edges had such an
# unaligned leg at one or both ends: each router computed its corridor correctly
# but emitted the waypoint adjacent to a contact from the *corridor's* coordinates
# rather than the *contact's*. These helpers rewrite a finished polyline so every
# leg is explicitly H or V and both contact legs meet their face head-on, which
# moves the corner decision into the source where the geometry checks can see it.
#
# They live here, in pure geometry, because both artifact paths need them: the
# lane-grid layout engine (which routes) and the shared diagram builder (which
# renders hand-authored waypoint literals).
# --------------------------------------------------------------------------- #

Point = tuple[float, float]


#: Tolerance for calling a leg axis-aligned. Contacts are grid-resolved, so a real
#: misalignment is >= one grid step; anything under half a pixel is float noise.
AXIS_EPS = 0.5


#: Outward normal of each contact face as a ``(dx, dy)`` sign pair. The approach
#: lane for a face sits one grid step along this normal — you meet a **top** entry
#: from above, a **left** entry from the left — so the side is a property of the
#: face, never of where the route happens to arrive from.
_FACE_NORMAL = {
    "top": (0, -1),
    "bottom": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}


def snap(value: float, grid: int = GRID) -> int:
    """Round ``value`` to the nearest whole ``grid`` multiple."""
    return int(round(value / grid) * grid)


def leg_axis(p: Point, q: Point) -> str:
    """Classify a leg: ``"H"``, ``"V"``, ``"0"`` (degenerate) or ``"D"`` (diagonal)."""
    dx, dy = abs(q[0] - p[0]), abs(q[1] - p[1])
    if dx < AXIS_EPS and dy < AXIS_EPS:
        return "0"
    if dy < AXIS_EPS:
        return "H"
    if dx < AXIS_EPS:
        return "V"
    return "D"


def required_leg_axis(faces: frozenset[str]) -> str | None:
    """Return the leg axis that meets a contact face head-on.

    A right/left face is met by a **horizontal** leg, a top/bottom face by a
    **vertical** one. A corner lies on two faces and accepts either, so it returns
    ``None`` — no constraint.
    """
    horizontal = bool(faces & {"left", "right"})
    vertical = bool(faces & {"top", "bottom"})
    if horizontal and not vertical:
        return "H"
    if vertical and not horizontal:
        return "V"
    return None


def _face_normal(faces: frozenset[str], want: str) -> tuple[int, int]:
    """Return the outward normal of the face that ``want`` must be met through."""
    for name in ("top", "bottom") if want == "V" else ("left", "right"):
        if name in faces:
            return _FACE_NORMAL[name]
    return (0, -1) if want == "V" else (-1, 0)


def collapse_collinear(pts: Sequence[Point]) -> list[Point]:
    """Drop midpoints that share an axis with both neighbours.

    Three consecutive points on one x (or one y) describe a single straight run, so
    the middle one is redundant. This also removes a **backtrack** — a point that
    overshoots and returns along the same axis — which is what turns a router's
    ``(1290, 270) → (1290, 410) → (1290, 380)`` overshoot into the one clean run
    ``(1290, 270) → (1290, 380)``. A route that doubles back onto an earlier point
    collapses to that point (``[(0,0),(0,1),(0,0)]`` gives ``[(0,0)]``), so the
    result is a fixed point of this function.
    """
    out: list[Point] = []
    for p in pts:
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            same_x = abs(a[0] - b[0]) < AXIS_EPS and abs(b[0] - p[0]) < AXIS_EPS
            same_y = abs(a[1] - b[1]) < AXIS_EPS and abs(b[1] - p[1]) < AXIS_EPS
            if same_x or same_y:
                out[-1] = p
                # A reversal that lands back on ``a`` leaves a zero-length leg;
                # drop it now, or a second call would remove it (not idempotent).
                if leg_axis(a, p) == "0":
                    out.pop()
                continue
        if out and leg_axis(out[-1], p) == "0":
            continue  # duplicate point
        out.append(p)
    return out


def insert_orthogonal_corners(pts: Sequence[Point], first_axis: str | None) -> list[Point]:
    """Insert a corner wherever two consecutive points are diagonal.

    The corner continues along the **current** axis and then turns, so the route
    reads as a stair rather than a kink: after a horizontal run the corner is
    ``(q.x, p.y)``; after a vertical run, ``(p.x, q.y)``. ``first_axis`` seeds the
    current axis from the exit face, so the first leg leaves perpendicular to the
    face it exits.
    """
    pts = list(pts)
    if len(pts) < 2:
        return pts
    out: list[Point] = [pts[0]]
    axis = first_axis or leg_axis(pts[0], pts[1])
    if axis not in ("H", "V"):
        axis = "H"
    for q in pts[1:]:
        p = out[-1]
        kind = leg_axis(p, q)
        if kind == "0":
            continue
        if kind == "D":
            out.append((q[0], p[1]) if axis == "H" else (p[0], q[1]))
            out.append(q)
            axis = "V" if axis == "H" else "H"
            continue
        out.append(q)
        axis = kind
    return out


def force_contact_axis(
    pts: Sequence[Point],
    want: str | None,
    *,
    at_end: bool,
    faces: frozenset[str] = frozenset(),
    grid: int = GRID,
) -> list[Point]:
    """Make the leg touching a contact perpendicular to its face.

    When that leg runs *along* the face instead of into it, the arrow slides across
    the glyph's border to reach its contact point rather than meeting it head-on —
    the canonical defect being a horizontal leg running along a node's **top**
    border into a top-centre entry. The fix inserts an approach lane one grid step
    outside the face and turns there, so the final leg drops (or steps) straight
    into the contact.
    """
    out = list(pts)
    if want is None or len(out) < 2:
        return out
    contact = out[-1] if at_end else out[0]
    neighbour = out[-2] if at_end else out[1]
    if leg_axis(neighbour, contact) == want:
        return out
    nx, ny = _face_normal(faces, want)
    lane: Point
    pulled: Point
    if want == "V":
        lane_y = snap(contact[1] + ny * grid, grid)
        lane, pulled = (contact[0], lane_y), (neighbour[0], lane_y)
    else:
        lane_x = snap(contact[0] + nx * grid, grid)
        lane, pulled = (lane_x, contact[1]), (lane_x, neighbour[1])
    if at_end:
        out[-2] = pulled
        out.insert(-1, lane)
    else:
        out[1] = pulled
        out.insert(1, lane)
    return out


def stretch_contact_approach(
    pts: Sequence[Point],
    want: str | None,
    *,
    at_end: bool,
    faces: frozenset[str] = frozenset(),
    step: int = STAIR_STEP,
    grid: int = GRID,
) -> list[Point]:
    """Ensure the head-on leg touching a contact is at least ``step`` long.

    ``force_contact_axis`` guarantees the final/first leg is perpendicular to the
    face; this guarantees it is a proper **stair** and not a stub. A perpendicular
    approach shorter than ``STAIR_STEP`` reads as the arrow starting inside the
    glyph (a 10px drop into ``obj``/``ingest`` on the GenAI pipeline). It moves the
    turn point (the neighbour of the contact) out along the leg's own axis so the
    contact leg spans ``step``, then relies on the surrounding
    ``insert_orthogonal_corners`` / ``collapse_collinear`` passes to re-align the
    leg feeding that turn. A leg already ``>= step`` (or one that is not
    perpendicular — ``force_contact_axis`` owns that) is left unchanged, so a
    correct route comes back untouched.
    """
    out = list(pts)
    if want is None or len(out) < 2:
        return out
    ci = len(out) - 1 if at_end else 0
    ni = len(out) - 2 if at_end else 1
    contact, neighbour = out[ci], out[ni]
    if leg_axis(neighbour, contact) != want:
        return out  # not head-on; force_contact_axis handles that first
    # The turn is only free to move when the leg feeding it is perpendicular (a
    # real corner). Moving it would otherwise slide a straight run sideways and
    # change the whole path shape — the byte-stable synthetic routes and any
    # node-free contact. So require a further point and a perpendicular feeder.
    fi = ni - 1 if at_end else ni + 1
    if not 0 <= fi < len(out):
        return out
    feeder = out[fi]
    perp = "H" if want == "V" else "V"
    if leg_axis(feeder, neighbour) != perp:
        return out
    nx, ny = _face_normal(faces, want)
    moved: Point
    if want == "V":
        if abs(neighbour[1] - contact[1]) >= step:
            return out
        moved = (neighbour[0], snap(contact[1] + ny * step, grid))
        # Only stretch when the feeder leg (the perpendicular run into the turn)
        # is itself at least one stair long, so moving the turn cannot create a
        # sub-stair zig-zag near the contact (the e9 kink: a 10px feeder that the
        # stretch then split into two 10px legs). A turn fed by a short leg is
        # left where it is — the approach is short but clean.
        if abs(snap(feeder[0], grid) - snap(neighbour[0], grid)) < step:
            return out
        out[ni] = moved
    else:
        if abs(neighbour[0] - contact[0]) >= step:
            return out
        moved = (snap(contact[0] + nx * step, grid), neighbour[1])
        if abs(snap(feeder[1], grid) - snap(neighbour[1], grid)) < step:
            return out
        out[ni] = moved
    return out


def grid_resolve_contact(
    box: Box, frac: tuple[float, float], grid: int = GRID
) -> tuple[Point, tuple[float, float]]:
    """Return ``(absolute point, adjusted fraction)`` with the contact on the grid.

    A hand-written fraction such as ``0.25`` on a 78px icon resolves to
    ``y0 + 19.5`` — half a pixel off the grid every waypoint snaps to. Aligning a
    snapped waypoint to that contact would leave a permanent kink, which is the
    skew that makes an arrowhead look bent.

    Only the **along-face** coordinate is snapped, never the face coordinate. For a
    left/right face the leg meeting it is horizontal, so only its ``y`` has to sit
    on the grid; for a top/bottom face, only its ``x``. Snapping the face
    coordinate as well would pull the contact *inside* the glyph whenever the icon
    is not grid-commensurate — a 64px icon at ``x=540`` has its right edge at 604,
    and rounding that to 600 moves the contact off its own face, silently breaking
    the directional contract. A *band* pin that lies on no face has no face
    coordinate to protect, so both axes are snapped.
    """
    fx, fy = frac
    ax, ay = box.x + fx * box.w, box.y + fy * box.h
    faces = contact_faces(fx, fy)
    if faces & {"left", "right"}:
        ay = snap(ay, grid)
    elif faces & {"top", "bottom"}:
        ax = snap(ax, grid)
    else:
        ax, ay = snap(ax, grid), snap(ay, grid)
    nfx = (ax - box.x) / box.w if box.w else fx
    nfy = (ay - box.y) / box.h if box.h else fy
    return (ax, ay), (nfx, nfy)


def orthogonalise_route(
    exit_abs: Point,
    points: Sequence[Point],
    entry_abs: Point,
    exit_faces: frozenset[str],
    entry_faces: frozenset[str],
    grid: int = GRID,
    stretch: bool = True,
    step: int = STAIR_STEP,
) -> list[Point]:
    """Return ``points`` rewritten so every leg of the route is axis-aligned.

    ``stretch=False`` (1.13.0 phase 3, a legal hand pin) skips
    :func:`stretch_contact_approach`, so a deliberate approach lane shorter
    than :data:`STAIR_STEP` is kept; sub-pixel misalignment is still fixed.
    ``step`` (1.20.0) is the minimum contact approach, :data:`STAIR_STEP` by
    default.

    Three passes: insert the corners the source left implicit
    (:func:`insert_orthogonal_corners`), collapse redundant midpoints and
    backtracks (:func:`collapse_collinear`), then force both contact legs
    perpendicular to their faces (:func:`force_contact_axis`) — re-running the
    first two so a newly inserted approach lane is itself aligned.

    Returns the **interior** waypoints only (the contacts are stored separately by
    every caller). Pure and deterministic: the same route always yields the same
    rewrite, and a route that is already orthogonal with perpendicular contact legs
    comes back unchanged.
    """
    pts: list[Point] = [
        (exit_abs[0], exit_abs[1]),
        *((p[0], p[1]) for p in points),
        (entry_abs[0], entry_abs[1]),
    ]
    pts = insert_orthogonal_corners(pts, required_leg_axis(exit_faces))
    pts = collapse_collinear(pts)
    pts = force_contact_axis(
        pts, required_leg_axis(entry_faces), at_end=True, faces=entry_faces, grid=grid
    )
    pts = force_contact_axis(
        pts, required_leg_axis(exit_faces), at_end=False, faces=exit_faces, grid=grid
    )
    # Both contact legs now meet their face head-on; grow either that is a stub
    # shorter than one stair, so the arrow steps cleanly into the glyph instead
    # of starting inside it. Re-run the corner/collapse passes so the leg feeding
    # the moved turn stays aligned.
    if stretch:
        pts = stretch_contact_approach(
            pts,
            required_leg_axis(entry_faces),
            at_end=True,
            faces=entry_faces,
            step=step,
            grid=grid,
        )
        pts = stretch_contact_approach(
            pts, required_leg_axis(exit_faces), at_end=False, faces=exit_faces, step=step, grid=grid
        )
    pts = insert_orthogonal_corners(pts, required_leg_axis(exit_faces))
    pts = collapse_collinear(pts)
    # Snapping can turn a backtrack into a duplicate or collinear waypoint, so
    # collapse once more after the snap: the rewrite is then a one-pass fixed point.
    snapped = [pts[0]] + [(snap(x, grid), snap(y, grid)) for x, y in pts[1:-1]] + [pts[-1]]
    # A backtrack collapses to a duplicate point that one more sweep removes.
    while len(collapsed := collapse_collinear(snapped)) < len(snapped):
        snapped = collapsed
    return collapsed[1:-1]


def pin_is_legal(
    exit_abs: Point,
    points: Sequence[Point],
    entry_abs: Point,
    exit_frac: tuple[float, float],
    entry_frac: tuple[float, float],
    src: Box,
    tgt: Box,
    tol: float = 1.0,
) -> bool:
    """True when a hand-pinned route needs no rewrite (1.13.0 phase 3).

    The route ``[exit] + points + [entry]`` is legal when every leg is axis-
    aligned (within ``tol`` px), the contact legs meet their faces head-on,
    the exit leaves outward and the entry arrives from outside (no
    ``pierces-source`` / ``pierces-target``), and the directional contract
    holds (exit right/bottom, entry left/top). Such a pin is kept verbatim by
    :func:`rule_engine.diagram_layout.build_diagram` (``respect_pins``), so a
    deliberate approach lane shorter than :data:`STAIR_STEP` is not pushed
    out. An illegal pin still goes through :func:`orthogonalise_route`."""
    if not points:
        return False
    ef, nf = contact_faces(*exit_frac), contact_faces(*entry_frac)
    if not (ef & {"right", "bottom"}) or not (nf & {"left", "top"}):
        return False
    poly: list[Point] = [
        (exit_abs[0], exit_abs[1]),
        *((p[0], p[1]) for p in points),
        (entry_abs[0], entry_abs[1]),
    ]
    axes: list[str] = []
    for (x0, y0), (x1, y1) in zip(poly, poly[1:], strict=False):
        if abs(x1 - x0) <= tol and abs(y1 - y0) <= tol:
            axes.append("")  # zero-length leg
        elif abs(y1 - y0) <= tol:
            axes.append("H")
        elif abs(x1 - x0) <= tol:
            axes.append("V")
        else:
            return False
    want_exit, want_entry = required_leg_axis(ef), required_leg_axis(nf)
    if want_exit and axes[0] != want_exit:
        return False
    if want_entry and axes[-1] != want_entry:
        return False
    if _departure_pierces_source(poly[0], poly[1], exit_frac, src):
        return False
    return not _approach_pierces_target(poly[-2], poly[-1], entry_frac, tgt)
