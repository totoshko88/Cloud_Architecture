"""Geometry: edges (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rule_engine import text_metrics as _tm
from rule_engine.geometry.captions import (
    caption_band,
    caption_box,
    caption_lines,
    node_caption_box,
)
from rule_engine.geometry.markers import DETOUR_HOOK_COEFF, PARALLEL_TRUNK_OFFSET, _edge_contacts
from rule_engine.geometry.model import (
    GRID,
    LABEL_BAND,
    Box,
    DiagramGeometry,
    EdgeGeom,
    _box_inside,
    _style_token,
)
from rule_engine.geometry.orthogonal import (
    _LEGAL_ENTRY_FACES,
    _LEGAL_EXIT_FACES,
    AXIS_EPS,
    Point,
    _approach_pierces_target,
    _departure_pierces_source,
    _orthogonal_knee,
    contact_faces,
    grid_resolve_contact,
    leg_axis,
    required_leg_axis,
    segment_crosses_box,
    segment_rides_box_border,
    snap,
)
from rule_engine.geometry.routes import edge_polyline


def check_edge_direction(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, reason)`` for edges that break the directional contract.

    The contract (diagram-standards Edge Routing → "The directional contract"):
    an edge **exits** its source on the **right or bottom** and **enters** its
    target on the **left or top**.

    **Face classification (v1.6.0).** The check reads which *face* of the unit
    square each contact point lies on (:func:`contact_faces`) rather than which
    half-plane it leans into. The pre-1.6.0 logic tested ``exitX >= 0.5`` in
    order to admit the right edge **and** the top-right / bottom-right corners —
    but ``exitX >= 0.5`` is also true of ``(0.5, 0)``, the **top-centre** point,
    so a pinned top exit was "rescued" by its own x and an edge leaving straight
    out of the top of its glyph linted clean. That is exactly what a clean-room
    install produced: an ``EC2 → S3`` edge pinned ``exit=(0.5, 0)``, visibly
    rising out of the top of the EC2 icon, with no finding. The entry side had
    the mirror hole: a bottom-centre arrival ``(0.5, 1)`` was rescued by
    ``entryX <= 0.5``.

    So a contact point that lies on a face is judged by that face:

    * a valid **exit** lies on the **right** (``exitX >= 1``) or **bottom**
      (``exitY >= 1``) face; the top-right ``(1, 0)`` and bottom-right ``(1, 1)``
      corners stay legal because they lie on the right face too, while the
      top-centre ``(0.5, 0)`` and left-centre ``(0, 0.5)`` points are defects;
    * a valid **entry** lies on the **left** (``entryX <= 0``) or **top**
      (``entryY <= 0``) face; the bottom-left ``(0, 1)`` corner stays legal,
      while the bottom-centre ``(0.5, 1)`` and right-centre ``(1, 0.5)`` points
      are defects.

    A *band* pin that names no face (e.g. ``exitX=0.75`` with no ``exitY``) keeps
    the pre-1.6.0 lean test, so every prior judgement on a single-axis pin is
    preserved.

    This is enforced only for edges that declare explicit contact points; an edge
    that floats its connection is left to draw.io's perimeter router and not
    judged here (``edge-float`` owns that). The reason names the offending face,
    e.g. ``exit-top-not-right-or-bottom``.

    **External-fan exit exception (1.13.0, L2).** A node at a container's edge
    may carry an explicit exit-face hint (``NodeSpec.exit_face``) so its edges to
    an **external** sibling band/node exit toward those bands (``up`` / ``left``)
    instead of the contract-default right/bottom — the long-haul exception the
    standard already names for a back-edge to an external actor on the left.
    Here a top/left exit is EXEMPT only when the edge's target carries the
    ``external=1`` style token; a top/left exit to an in-cloud target is still a
    defect. Byte-identical to pre-1.13.0 for every edge whose target is not
    external.
    """
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        if e.mode:
            # 1.22.0: an opt-in edge mode (pull / return / loop) is exempt for
            # THAT edge only; an unmarked edge is judged as before.
            continue
        ex, ey = e.exit
        nx, ny = e.entry
        # 1.13.0 (L2): a node at a container's edge may be given an explicit
        # external-fan exit-face hint (NodeSpec.exit_face) so its edges to an
        # EXTERNAL sibling band/node exit toward those bands (up / left) instead
        # of the contract-default right/bottom, which would rake the fan back
        # across the account. That forced exit is contract-LEGAL precisely
        # because the target is external: the long-haul exception the standard
        # already names for a back-edge to an external actor on the left. We
        # recognise it here from the target's ``external=1`` style token, so a
        # top/left exit is exempt ONLY when the target is external; a top/left
        # exit to an IN-CLOUD target is still a defect.
        target_is_external = _style_token(geo.node_styles.get(e.target, ""), "external") == "1"
        # An edge is judged only if it pins at least one contact axis; a fully
        # floating edge is left to the perimeter router.
        if ex is not None or ey is not None:
            faces = contact_faces(ex, ey)
            if faces:
                if not (faces & _LEGAL_EXIT_FACES) and not target_is_external:
                    offending = "-".join(sorted(faces))
                    out.append((e.id, f"exit-{offending}-not-right-or-bottom"))
                    continue
            elif ex is not None and ex < 0.5 and not target_is_external:
                # Band pin on no face: keep the pre-1.6.0 lean test.
                out.append((e.id, "exit-not-right-or-bottom"))
                continue
        if nx is not None or ny is not None:
            faces = contact_faces(nx, ny)
            if faces:
                if not (faces & _LEGAL_ENTRY_FACES):
                    offending = "-".join(sorted(faces))
                    out.append((e.id, f"enter-{offending}-not-left-or-top"))
            elif nx is not None and nx > 0.5:
                out.append((e.id, "enter-not-left-or-top"))
    return out


def check_exit_thirds(geo: DiagramGeometry, min_sep: float = 0.2) -> list[tuple[str, str]]:
    """Return ``(node_id, reason)`` for a node's over-crowded same-side fan-out
    (diagram-standards → Label-safe exits / *Distinct same-side exits*).

    Two soft, unambiguous conditions — deliberately **not** the rigid
    ``0.25/0.5/0.75`` grid, because the exit-priority ladder puts a
    straight-line edge (a target directly opposite) on the **centre** while the
    other edges spread around it, which is more readable than forcing thirds:

    1. **At most three exits per side.** A fourth means the node is
       over-connected — split or re-lane the diagram (``over-connected``).
    2. **Distinct exits (no two merge).** Any two exits on one side sit at least
       ``min_sep`` of the face apart (default 0.2 ≈ 16px on a 78px side), so they
       do not read as one doubled line at the glyph (``exits-merge``).

    Sides are keyed off the *exit* point only (source-side fan-out). An exit on
    the right face groups by its ``exitY`` band; an exit on the top/bottom face
    groups by its ``exitX`` band. A left-side exit is not judged here — it
    already violates the directional contract, which ``check_edge_direction``
    owns. Edges that float their exit (no explicit point) are ignored."""
    # Group each declared exit by (source, side); record the band coordinate.
    sides: dict[tuple[str, str], list[float]] = {}
    raw: dict[tuple[str, str], list[tuple[float | None, float | None]]] = {}
    trunks_seen: set[tuple[str, str, str]] = set()
    for e in geo.edges:
        ex, ey = e.exit
        if ex is None and ey is None:
            continue
        # Classify the exit face, then the coordinate that varies along it.
        if ey is not None and ey >= 1.0:  # bottom face
            side, coord = "bottom", (ex if ex is not None else 0.5)
        elif ey is not None and ey <= 0.0:  # top face
            side, coord = "top", (ex if ex is not None else 0.5)
        elif ex is not None and ex >= 0.5:  # right face (incl. >1 stubs)
            side, coord = "right", (ey if ey is not None else 0.5)
        else:
            # A left-side exit already violates the directional contract
            # (check_edge_direction owns that); the fan-out rule only judges the
            # sanctioned right/bottom/top faces, so it is not re-flagged here.
            continue
        if e.trunk:
            # 1.23.0: the edges of one trunk group share this contact on purpose;
            # the group counts once per (node, side).
            if (e.source, side, e.trunk) in trunks_seen:
                continue
            trunks_seen.add((e.source, side, e.trunk))
        sides.setdefault((e.source, side), []).append(coord)
        raw.setdefault((e.source, side), []).append(
            (round(ex, 3) if ex is not None else None, round(ey, 3) if ey is not None else None)
        )

    out: list[tuple[str, str]] = []
    identical: list[tuple[str, str]] = []
    for (node, side), coords in sorted(sides.items()):
        if len(coords) <= 1:
            continue  # a single exit is always fine wherever it sits
        pts = raw[(node, side)]
        dup = sorted({p for p in pts if pts.count(p) > 1}, key=repr)
        if dup:
            # 1.13.0: two exits pinned to the SAME contact point always render
            # as one doubled line (an ERROR, reported first).
            txt = ",".join(f"({p[0]},{p[1]})" for p in dup)
            identical.append((node, f"{side}-exits-identical({txt})"))
            if len(coords) > 3:
                out.append((node, f"{side}-over-connected-{len(coords)}-exits"))
            continue
        if len(coords) > 3:
            out.append((node, f"{side}-over-connected-{len(coords)}-exits"))
            continue
        got = sorted(round(c, 3) for c in coords)
        if any(b - a < min_sep for a, b in zip(got, got[1:], strict=False)):
            pts_s = ",".join(f"{g:.2f}" for g in got)
            out.append((node, f"{side}-exits-merge(<{min_sep}: {pts_s})"))
    return identical + out


def check_entry_thirds(geo: DiagramGeometry, min_sep: float = 0.2) -> list[tuple[str, str]]:
    """Return ``(node_id, reason)`` for a TARGET's over-crowded same-face arrivals.

    The entry-side mirror of :func:`check_exit_thirds` (v1.5.1). ``check_exit_thirds``
    only inspects *source* fan-out, so two edges arriving on the SAME target face
    at the SAME point were invisible to it — the exact defect in the buggy AWS
    example, where two ``EC2 → RDS`` edges both entered RDS at ``entryX=0,
    entryY=0.5`` and merged into one doubled line at the glyph.

    Two soft conditions, matching the exit rule:

    1. **At most three entries per face.** A fourth means the node is
       over-connected — split or re-lane (``over-connected``).
    2. **Distinct entries (no two merge).** Any two arrivals on one face sit at
       least ``min_sep`` of the face apart (default 0.2), so they do not stack on
       one contact point (``entries-merge``).

    An entry face is keyed off the *entry* point: a left entry (``entryX <= 0.5``)
    groups by its ``entryY`` band; a top entry (``entryY <= 0``) by its ``entryX``
    band. A right-edge entry (``entryX > 0.5``) already violates the directional
    contract, which :func:`check_edge_direction` owns, so it is not judged here.
    Edges that float their entry (no explicit point) are ignored."""
    faces: dict[tuple[str, str], list[float]] = {}
    raw: dict[tuple[str, str], list[tuple[float | None, float | None]]] = {}
    trunks_seen: set[tuple[str, str, str]] = set()
    for e in geo.edges:
        nx, ny = e.entry
        if nx is None and ny is None:
            continue
        if ny is not None and ny <= 0.0:  # top face
            face, coord = "top", (nx if nx is not None else 0.5)
        elif nx is not None and nx <= 0.5:  # left face (incl. <0 stubs)
            face, coord = "left", (ny if ny is not None else 0.5)
        else:
            # A right-edge entry already breaks the directional contract
            # (check_edge_direction owns that); the arrival-crowding rule only
            # judges the sanctioned left/top faces.
            continue
        if e.trunk:
            if (e.target, face, e.trunk) in trunks_seen:
                continue
            trunks_seen.add((e.target, face, e.trunk))
        faces.setdefault((e.target, face), []).append(coord)
        raw.setdefault((e.target, face), []).append(
            (round(nx, 3) if nx is not None else None, round(ny, 3) if ny is not None else None)
        )

    out: list[tuple[str, str]] = []
    identical: list[tuple[str, str]] = []
    for (node, face), coords in sorted(faces.items()):
        if len(coords) <= 1:
            continue
        pts = raw[(node, face)]
        dup = sorted({p for p in pts if pts.count(p) > 1}, key=repr)
        if dup:
            txt = ",".join(f"({p[0]},{p[1]})" for p in dup)
            identical.append((node, f"{face}-entries-identical({txt})"))
            if len(coords) > 3:
                out.append((node, f"{face}-over-connected-{len(coords)}-entries"))
            continue
        if len(coords) > 3:
            out.append((node, f"{face}-over-connected-{len(coords)}-entries"))
            continue
        got = sorted(round(c, 3) for c in coords)
        if any(b - a < min_sep for a, b in zip(got, got[1:], strict=False)):
            pts_s = ",".join(f"{g:.2f}" for g in got)
            out.append((node, f"{face}-entries-merge(<{min_sep}: {pts_s})"))
    return identical + out


def _leg_hits_box(p: tuple[float, float], q: tuple[float, float], b: Box) -> bool:
    """A leg cuts ``b`` (inset-2 crossing) or rides one of its borders (WS7)."""
    return segment_crosses_box(p, q, b) or segment_rides_box_border(p, q, b)


def check_edge_routing(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, reason)`` for edges that break routing rules.

    Conservative to avoid false positives on validly routed diagrams:

    * a non-orthogonal edge is always flagged (``not-orthogonal``);
    * a **waypoint-free** edge whose straight run between its real contact
      points passes through an unrelated node is flagged
      (``straight-through-<node>``);
    * a **waypointed** edge whose real *orthogonal* path (the axis-aligned knees
      draw.io actually draws, not the raw diagonals between points) runs through
      an unrelated node is flagged (``knee-through-<node>``, v1.5.4).

    **1.10.12 WS7 — border rides.** A leg that lies ALONG an unrelated icon's
    border (:data:`BORDER_RIDE_INSIDE` / :data:`BORDER_RIDE_OUTSIDE`,
    overlapping it by ≥ one grid step)
    is drawn over the glyph's edge, but the 2px inset of
    :func:`segment_crosses_box` hid it (SEP 06 v3 ``e8`` on S3's top border).
    Both the straight and the knee checks now also apply
    :func:`segment_rides_box_border`, under the same ``*-through-*`` reasons.

    **v1.5.4 — the orthogonal-knee gap.** Before this release a waypointed edge
    was trusted entirely on the crossing criterion, because sampling the raw
    diagonal between two points false-flagged a validly routed edge (draw.io
    routes orthogonally around nodes — the GCP/OCI golden ``e5`` case). But
    trusting the *diagonal* also missed the opposite defect: a waypointed edge
    whose real drawn path is an L-shaped knee whose horizontal (or vertical) leg
    slices an unrelated icon. The devoxx ``e8`` edge (EC2→S3, exit on the right
    face at y≈216, first waypoint up-and-right) leaves horizontally at y≈216 and
    runs straight through the RDS icon before turning up — a crossing the diagonal
    sample stepped cleanly over. The fix samples the **knee path** draw.io draws:
    each leg between consecutive polyline points is expanded to its horizontal-
    first axis-aligned segments (``_orthogonal_knee``), matching what an
    orthogonal edge renders (verified against the exported golden PNGs — ``e5``
    routes horizontal-to-waypoint-x then vertical, clear of ``vertex-ai``; ``e8``
    routes horizontal-at-exit-y, into ``rds``). All twelve golden examples stay
    clean under the knee model; only a genuine icon crossing trips it.
    """
    out: list[tuple[str, str]] = []
    nodes = geo.nodes
    for e in geo.edges:
        if not e.orthogonal:
            out.append((e.id, "not-orthogonal"))
            continue
        if e.source not in nodes or e.target not in nodes:
            continue
        s, t = nodes[e.source], nodes[e.target]
        ex = e.exit[0] if e.exit[0] is not None else 1.0
        ey = e.exit[1] if e.exit[1] is not None else 0.5
        nx = e.entry[0] if e.entry[0] is not None else 0.0
        ny = e.entry[1] if e.entry[1] is not None else 0.5
        p = (s.x + ex * s.w, s.y + ey * s.h)
        q = (t.x + nx * t.w, t.y + ny * t.h)
        # (1) Self-piercing approach (v1.5.1). The last segment before the entry
        #     must reach the pinned entry contact FROM THE CORRECT SIDE, so it
        #     touches the target's perimeter, not its interior. A TOP entry
        #     (entryY == 0) must be approached from ABOVE (the segment's other end
        #     has y < entry_y); a LEFT entry (entryX == 0) from the LEFT
        #     (x < entry_x). The buggy ALB→S3 edge pinned a TOP entry but ran its
        #     final leg UP from a corridor BELOW the icon, so the leg pierced the
        #     target's own glyph to reach the top contact (the "enters through the
        #     icon instead of from the top" defect). This is target-specific, so
        #     it is checked here rather than in the unrelated-node loop below.
        approach = e.points[-1] if e.points else p
        pierce = _approach_pierces_target(approach, q, e.entry, t)
        if pierce:
            out.append((e.id, f"pierces-target-{e.target}"))
            continue
        # (1b) Own-source self-pierce (1.13.0 phase 3, 08 IGW->EKS): the first
        #      leg must LEAVE the exit face outward. A right exit whose first
        #      waypoint lies to the left runs back through the source glyph.
        if e.points and _departure_pierces_source(p, e.points[0], e.exit, s):
            out.append((e.id, f"pierces-source-{e.source}"))
            continue
        # (2) A run that cuts an UNRELATED node icon.
        #
        #   * **waypoint-free** edge — sample its straight source→target run
        #     (``straight-through-<node>``). Reason unchanged.
        #   * **waypointed** edge (v1.5.4) — sample the *orthogonal knee* path
        #     draw.io actually draws, not the raw diagonals between the points.
        #     A waypointed edge used to be trusted entirely here (draw.io routes
        #     orthogonally around nodes, so sampling the raw diagonal
        #     false-flagged the validly routed golden ``e5``). But the drawn path
        #     is L-shaped knees, and a knee's leg can slice an icon the diagonal
        #     skips over — the devoxx ``e8`` horizontal stub cutting ``rds``. We
        #     expand each leg to its horizontal-first axis-aligned segments
        #     (``_orthogonal_knee``) and sample those (``knee-through-<node>``).
        if not e.points:
            for other, b in nodes.items():
                if other in (e.source, e.target):
                    continue
                # Sample the straight segment; a 2px inset means a mere graze of
                # a border does not count as a crossing, but a run lying ALONG a
                # border does (1.10.12 WS7, ``segment_rides_box_border``).
                if _leg_hits_box(p, q, b):
                    out.append((e.id, f"straight-through-{other}"))
                    break
            continue

        # Waypointed: build the full polyline (real contacts + waypoints) and
        # expand every diagonal leg into the horizontal-first knee draw.io draws.
        polyline = [p] + list(e.points) + [q]
        knee_pts: list[tuple[float, float]] = [polyline[0]]
        for knee_a, knee_b in zip(polyline, polyline[1:], strict=False):
            knee_pts.extend(_orthogonal_knee(knee_a, knee_b)[1:])
        for other, box in nodes.items():
            if other in (e.source, e.target):
                continue
            if any(
                _leg_hits_box(seg_a, seg_b, box)
                for seg_a, seg_b in zip(knee_pts, knee_pts[1:], strict=False)
            ):
                out.append((e.id, f"knee-through-{other}"))
                break
    return out


def check_edge_crosses_label(
    geo: DiagramGeometry,
    label_band: float = LABEL_BAND,
    caption_width: bool = False,
) -> list[tuple[str, str]]:
    """Return ``(edge_id, node_id)`` for edges whose routed polyline crosses an
    unrelated node's **label band** — the caption strip drawn beneath the icon
    (``verticalLabelPosition=bottom``), from the icon bottom down by
    ``label_band``.

    A run that clears every icon can still cut straight through a service caption
    a row below it (the "line crosses the service names" defect). This samples
    each edge's full polyline (its real contact points plus every ``<mxPoint>``
    waypoint) against each non-endpoint node's label-band rectangle, using the
    same :func:`segment_crosses_box` predicate the routers and ``check_edge_routing``
    use, so router and validator agree. Advisory (WARNING): it flags a crossing
    the geometry rules alone (which measure icon boxes) would miss.

    ``caption_width=True`` (the linter, 1.10.7) measures each UNRELATED node's
    caption at its real text width (:func:`node_caption_box`) when its label is
    known, so a run through the overhang of a wide caption is caught. The
    edge's own source/target stay exempt. The default ``False`` is the icon-width
    band the layout engine's scored objective (:func:`rule_violations`) uses —
    kept unchanged so engine output does not move."""
    out: list[tuple[str, str]] = []
    nodes = geo.nodes
    labels = geo.node_labels if caption_width else {}
    for e in geo.edges:
        if e.source not in nodes or e.target not in nodes:
            continue
        s, t = nodes[e.source], nodes[e.target]
        ex = e.exit[0] if e.exit[0] is not None else 1.0
        ey = e.exit[1] if e.exit[1] is not None else 0.5
        nx = e.entry[0] if e.entry[0] is not None else 0.0
        ny = e.entry[1] if e.entry[1] is not None else 0.5
        polyline = [(s.x + ex * s.w, s.y + ey * s.h)]
        polyline += list(e.points)
        polyline += [(t.x + nx * t.w, t.y + ny * t.h)]
        for other, b in nodes.items():
            if other in (e.source, e.target):
                continue
            # The label band is the strip BELOW the icon (icon bottom .. +band).
            if labels.get(other):
                band = caption_box(geo, other, label_band) or node_caption_box(
                    b, labels[other], label_band
                )
            else:
                # Icon-wide, but as tall as the real (possibly wrapped) caption.
                band = Box(
                    other,
                    b.x,
                    b.bottom,
                    b.w,
                    caption_band(geo.node_labels.get(other, ""), label_band, b.font_px),
                )
            crossed = any(
                segment_crosses_box(p, q, band)
                for p, q in zip(polyline, polyline[1:], strict=False)
            )
            if crossed:
                out.append((e.id, other))
    return sorted(set(out))


def caption_text_box(box: Box, label: str, label_band: float = LABEL_BAND) -> Box:
    """The rectangle the caption TEXT itself occupies (1.10.12 WS2).

    Same estimator as :func:`node_caption_box` (7.0px/char, centred under the
    icon, :func:`caption_band` tall) but WITHOUT the icon-width
    floor: a short name ("app-az1") is narrower than its 78px icon, leaving a
    corner band either side of the text that a bottom exit can use without
    touching the letters. :func:`node_caption_box` stays the lint measure."""
    lines = caption_lines(label)
    longest = max((len(ln) for ln in lines), default=0)
    w = longest * _tm.char_w(box.font_px)
    h = caption_band(label, label_band, box.font_px)
    return Box(box.id, box.x + box.w / 2.0 - w / 2.0, box.bottom, w, h)


def check_edge_strikes_own_text(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, node_id)`` for edges whose polyline crosses the real
    text extent of their own source/target caption (:func:`caption_text_box`):
    the VISIBLE strikes. A subset of :func:`check_edge_crosses_own_label`, which
    also counts a line through the empty corner of a caption band."""
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) < 2:
            continue
        for nid in dict.fromkeys((e.source, e.target)):
            label = geo.node_labels.get(nid, "")
            if nid not in geo.nodes or not caption_lines(label):
                continue
            txt = caption_box(geo, nid, text_only=True) or caption_text_box(geo.nodes[nid], label)
            if any(
                segment_crosses_box(p, q, txt, inset=0.0)
                for p, q in zip(poly, poly[1:], strict=False)
            ):
                out.append((e.id, nid))
    return sorted(set(out))


def check_edge_approach(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, reason)`` for routes whose legs are not axis-aligned.

    Three conditions, all of them about the source **fully determining** the drawn
    path rather than leaving it to draw.io:

    * ``diagonal-leg`` — two consecutive points are not axis-aligned. An
      ``orthogonalEdgeStyle`` edge never draws a diagonal: draw.io inserts its own
      corner and **picks the direction**, so an unaligned pair is a corner the
      author did not specify. That is how an edge ends up grazing a glyph or
      sliding along a container border even though every waypoint looked
      deliberate — and it is invisible to every other check, which reads the
      points as given.
    * ``exit-leg-<axis>`` — the leg leaving the source does not meet the exit face
      head-on (a right/left face is met horizontally, a top/bottom face
      vertically).
    * ``entry-leg-<axis>`` — the same for the leg arriving at the target. The
      canonical defect is a horizontal leg running **along** a node's top border
      into a top-centre entry, so the arrowhead slides across the glyph's edge
      instead of dropping into it.

    A corner contact lies on two faces and accepts either axis, so it is not
    constrained. An edge with no waypoints is a single straight run and is skipped,
    as is an edge that floats a contact (``edge-float`` owns that).
    """
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        src, tgt = geo.nodes.get(e.source), geo.nodes.get(e.target)
        if src is None or tgt is None or not e.points:
            continue
        exit_pt, entry_pt = e.exit_point(src), e.entry_point(tgt)
        if exit_pt is None or entry_pt is None:
            continue
        poly = [exit_pt] + [(x, y) for x, y in e.points] + [entry_pt]
        legs = [leg_axis(a, b) for a, b in zip(poly, poly[1:], strict=False)]
        if "D" in legs:
            out.append((e.id, "diagonal-leg"))
        want_exit = required_leg_axis(contact_faces(*e.exit))
        if want_exit and legs[0] not in (want_exit, "0"):
            out.append((e.id, f"exit-leg-{legs[0]}-want-{want_exit}"))
        want_entry = required_leg_axis(contact_faces(*e.entry))
        if want_entry and legs[-1] not in (want_entry, "0"):
            out.append((e.id, f"entry-leg-{legs[-1]}-want-{want_entry}"))
    return out


def check_edge_crosses_container(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, container_id)`` for edges whose route passes THROUGH a
    Boundary container that neither endpoint belongs to.

    An edge between two nodes that are both OUTSIDE a container (or one just
    outside it) must route AROUND that container, not straight through its
    interior. The canonical defect: a fan-out from a VPC-scoped node to a
    regional node outside the VPC (GCP ``train → hub``) dipped into the VPC's
    below-row band and ran across the VPC interior, slicing the box and its
    inner nodes' captions. ``edge-crosses-container-label`` only guards the top
    caption strip; this guards the whole interior.

    An edge is exempt for a container it legitimately enters or leaves — i.e.
    one whose ``source`` or ``target`` node sits inside that container's box.
    Every OTHER container the polyline's interior segments cut is a finding.
    Advisory (WARNING)."""
    out: list[tuple[str, str]] = []
    nodes = geo.nodes

    def _inside(box: Box, c: Box) -> bool:
        return (
            c.x <= box.x and box.x + box.w <= c.right and c.y <= box.y and box.y + box.h <= c.bottom
        )

    for e in geo.edges:
        if e.source not in nodes or e.target not in nodes:
            continue
        s, t = nodes[e.source], nodes[e.target]
        exit_pt, entry_pt = e.exit_point(s), e.entry_point(t)
        if exit_pt is None or entry_pt is None:
            continue
        poly = [exit_pt] + [(x, y) for x, y in e.points] + [entry_pt]
        for cid, c in geo.containers.items():
            # Skip a container either endpoint belongs to (a legitimate crossing
            # of its border to enter/leave), or a nested parent of such a box.
            if _inside(s, c) or _inside(t, c):
                continue
            # Also skip a container that CONTAINS another container holding an
            # endpoint (an edge leaving an AZ legitimately crosses its VPC).
            if any(
                cid != oid
                and (_inside(s, o) or _inside(t, o))
                and c.x <= o.x
                and o.right <= c.right
                and c.y <= o.y
                and o.bottom <= c.bottom
                for oid, o in geo.containers.items()
            ):
                continue
            if any(
                segment_crosses_box(p, q, c, inset=GRID)
                for p, q in zip(poly, poly[1:], strict=False)
            ):
                out.append((e.id, cid))
    return sorted(set(out))


#: The headings that mark a text cell as the diagram's Flow/Legend furniture.
#: Matched on the box's FIRST rendered line, which diagram-standards already
#: pins exactly ("Has a value whose first line is exactly ``Flow``").
LEGEND_HEADINGS = frozenset({"flow", "legend"})


def check_legend_placement(geo: DiagramGeometry, grid: int = GRID) -> list[tuple[str, str]]:
    """Return ``(cell_id, reason)`` for Flow/Legend boxes outside the right margin.

    diagram-standards (*Reserve the right margin for Flow/Legend, clear of the
    cloud*) puts the ``Flow`` and ``Legend`` blocks in the **right margin**, their
    left edge at least one grid step **past the outermost container's right
    edge** — never overlapping the account/VPC boxes and never parked in the left
    margin under the actor column.

    Nothing enforced this before v1.6.0, and it showed: a clean-room install drew
    an otherwise-clean AWS diagram with both blocks stacked in the **left** margin
    below the external user, while every shipped golden (built through
    ``diagram_layout.build_diagram``) puts them on the right. The rule is the
    difference between a convention the builder happens to follow and one an agent
    hand-authoring a diagram must follow too.

    Three conditions are reported:

    * ``left-of-diagram-body`` — the box's left edge is not at least one grid step
      past the outermost container's right edge.
    * ``overlaps-<container-id>`` — the box's rectangle intersects a boundary
      container, i.e. the furniture is drawn on top of the cloud.
    * ``overlaps-node-<node-id>`` (1.10.7) — the box's rectangle intersects a
      node's icon or its caption rectangle (:func:`node_caption_box`, sized from
      the label text), i.e. the furniture hides a node. The quick summary drew
      its Flow box over an external consumer placed right of the account; the
      two container conditions could not see it, ``node-overlap`` skips text
      cells and ``edge-crosses-legend`` fires only when an edge runs through the
      box. The linter reports this reason as an ERROR on both classes.

    The two container conditions are skipped for a diagram with no boundary
    containers (a bare flow sketch has no body to reserve a margin against); the
    node condition is checked regardless.

    **Below-body mode (1.10.12 WS6).** A wide-and-short diagram may put the two
    boxes in one block BELOW the body, LEFT-ALIGNED with it, instead of in the
    right margin (``diagram_layout.theme43_legend_placement``, ``row-below``). A
    box whose top sits at least one grid step below every container and every
    node footprint (icon + caption), AND whose left edge is at or past the
    body's left edge (so it is genuinely under the body, not parked in the left
    margin below it), is in that mode and is not judged against the right
    margin; it still may not cover a node.
    """
    if not geo.text_boxes:
        return []
    outer_right = max(c.right for c in geo.containers.values()) if geo.containers else None
    bottoms = [c.bottom for c in geo.containers.values()]
    lefts = [c.x for c in geo.containers.values()]
    rights = [c.right for c in geo.containers.values()]
    for nid, icon in geo.nodes.items():
        bottoms.append(node_caption_box(icon, geo.node_labels.get(nid, "")).bottom)
        lefts.append(icon.x)
        rights.append(icon.right)
    body_bottom = max(bottoms, default=None)
    body_left = min(lefts, default=None)
    body_right = max(rights, default=None)
    out: list[tuple[str, str]] = []
    for cid, box in sorted(geo.text_boxes.items()):
        heading = geo.text_headings.get(cid, "").strip().lower()
        if heading not in LEGEND_HEADINGS:
            continue
        # Below-body (Mode B): the box sits below the whole body AND its left
        # edge falls within the body's horizontal span — genuinely under the
        # body, not parked in the left margin or flush against the right edge.
        below_body = (
            body_bottom is not None
            and box.y >= body_bottom + grid
            and body_left is not None
            and body_right is not None
            and body_left - grid <= box.x < body_right
        )
        if outer_right is not None and not below_body:
            if box.x < outer_right + grid:
                out.append((cid, "left-of-diagram-body"))
            for kid, container in sorted(geo.containers.items()):
                if (
                    box.x < container.right
                    and container.x < box.right
                    and box.y < container.bottom
                    and container.y < box.bottom
                ):
                    out.append((cid, f"overlaps-{kid}"))
        for nid in sorted(geo.nodes):
            icon = geo.nodes[nid]
            caption = node_caption_box(icon, geo.node_labels.get(nid, ""))
            if any(
                box.x < r.right and r.x < box.right and box.y < r.bottom and r.y < box.bottom
                for r in (icon, caption)
            ):
                out.append((cid, f"overlaps-node-{nid}"))
    return out


def check_edge_float(geo: DiagramGeometry) -> list[str]:
    """Return ids of edges that declare no explicit exit/entry contact point.

    On a dense (landscape) diagram every edge must fix its contact points
    (``exitX/exitY`` + ``entryX/entryY``) so the directional contract is checkable
    and the perimeter router cannot drift a side. A ``floated`` edge — one that
    sets neither an exit nor an entry point — is a landscape defect."""
    out: list[str] = []
    for e in geo.edges:
        has_exit = e.exit[0] is not None or e.exit[1] is not None
        has_entry = e.entry[0] is not None or e.entry[1] is not None
        if not (has_exit and has_entry):
            out.append(e.id)
    return sorted(out)


def _corridor_segments_of(
    geo: DiagramGeometry, e: EdgeGeom, grid: int
) -> list[tuple[str, float, float, float]]:
    """Return ('h'|'v', line, lo, hi) long straight segments from an edge's waypoints."""
    pts: list[tuple[float, float]] = list(e.points)
    # Prepend/append real contact points when the node boxes are known.
    if e.source in geo.nodes and e.exit[0] is not None and e.exit[1] is not None:
        s = geo.nodes[e.source]
        pts = [(s.x + e.exit[0] * s.w, s.y + e.exit[1] * s.h)] + pts
    if e.target in geo.nodes and e.entry[0] is not None and e.entry[1] is not None:
        t = geo.nodes[e.target]
        pts = pts + [(t.x + e.entry[0] * t.w, t.y + e.entry[1] * t.h)]
    segs: list[tuple[str, float, float, float]] = []
    for (x0, y0), (x1, y1) in zip(pts, pts[1:], strict=False):
        if abs(y1 - y0) <= 1 and abs(x1 - x0) > 2 * grid:  # horizontal long run
            segs.append(("h", round(y0), min(x0, x1), max(x0, x1)))
        elif abs(x1 - x0) <= 1 and abs(y1 - y0) > 2 * grid:  # vertical long run
            segs.append(("v", round(x0), min(y0, y1), max(y0, y1)))
    return segs


def _segments_merge(
    edge_segs: dict[str, list[tuple[str, float, float, float]]],
    a: str,
    b: str,
    shares_endpoint: bool,
    trunk_lines: set[Any],
    chain_node: str | None,
    chain_lines: set[Any],
    _trunk_span: Callable[[str, str, str, float], tuple[float, float]],
    _chain_span: Callable[[str, str, str, str, float], tuple[float, float]],
) -> bool:
    """Whether edges ``a`` and ``b`` run merged on a shared corridor segment."""
    shared = False
    for oa, la, loa, hia in edge_segs[a]:
        for ob, lb, lob, hib in edge_segs[b]:
            if oa != ob or la != lb:
                continue
            # Overlap length on the shared corridor line. A non-positive
            # overlap means the segments only touch at an endpoint (the
            # sanctioned stub-then-branch), so it is not a merged run.
            overlap = min(hia, hib) - max(loa, lob)
            if overlap <= 0:
                continue
            # A shared-endpoint pair is exempt ONLY on the trunk line
            # (the stub incident to the common node), and ONLY over the
            # sub-interval the stub actually spans from the contact. Two
            # edges leaving one node on the same corridor line but running
            # in OPPOSITE directions (GCP ``hub→sql`` left vs ``hub→obj``
            # right, both on y=690) overlap PAST the shared stub — that is
            # a merge, not a trunk. Subtract the trunk span from the
            # overlap and flag whatever is left.
            if shares_endpoint and (oa, la) in trunk_lines:
                lo_ov, hi_ov = max(loa, lob), min(hia, hib)
                t_lo, t_hi = _trunk_span(a, b, oa, la)
                # Overlap entirely within the shared stub → sanctioned.
                if t_lo <= lo_ov and hi_ov <= t_hi:
                    continue
            if chain_node is not None and (oa, la) in chain_lines:
                c_lo, c_hi = _chain_span(a, b, chain_node, oa, la)
                lo_ov, hi_ov = max(loa, lob), min(hia, hib)
                if c_lo <= lo_ov and hi_ov <= c_hi:
                    continue
            shared = True
            break
        if shared:
            break
    return shared


def check_corridor_sharing(geo: DiagramGeometry, grid: int = GRID) -> list[tuple[str, str]]:
    """Return id pairs of edges that share a straight horizontal/vertical corridor.

    Two *long* edges must not run in the same corridor: parallel runs are offset
    by >= one grid step (diagram-standards Edge Routing). This flags a pair whose
    dominant straight segment lies on the **same grid line** (same y for a
    horizontal run, or same x for a vertical run) and whose extents overlap — the
    "two lines merge into one" defect.

    Conservative: only segments spanning more than one column/row step are
    considered "long"; short adjacent stubs are ignored. Each edge's segments are
    taken from its explicit waypoints (real routing); an edge with < 2 points
    (a straight source→target line) contributes its endpoints when both contact
    points are known via the connected node boxes."""

    edge_segs = {e.id: _corridor_segments_of(geo, e, grid) for e in geo.edges}
    src_of = {e.id: e.source for e in geo.edges}
    tgt_of = {e.id: e.target for e in geo.edges}

    def _shared_stub_lines(e_id: str, other_id: str) -> set:
        """Return the corridor lines (``(orient, line)``) of the segment(s) of
        edge ``e_id`` that are INCIDENT to the node it shares with ``other_id``.

        Two edges that share a source (or a target) legitimately run together in
        the one *stub* touching that common node before branching apart
        (diagram-standards "shared trunk, opposite branches"). That stub is the
        segment whose endpoint is the shared node's contact point, so overlap on
        it is the sanctioned trunk, not a merge. Overlap on any OTHER segment is a
        genuine merged run and is flagged. When the edges share neither endpoint
        there is no trunk and this returns the empty set."""
        e = _edge_by_id[e_id]
        shared_pt = None
        if (
            src_of[e_id] == src_of[other_id]
            and e.source in geo.nodes
            and e.exit[0] is not None
            and e.exit[1] is not None
        ):
            s = geo.nodes[e.source]
            shared_pt = (s.x + e.exit[0] * s.w, s.y + e.exit[1] * s.h)
        elif (
            tgt_of[e_id] == tgt_of[other_id]
            and e.target in geo.nodes
            and e.entry[0] is not None
            and e.entry[1] is not None
        ):
            t = geo.nodes[e.target]
            shared_pt = (t.x + e.entry[0] * t.w, t.y + e.entry[1] * t.h)
        if shared_pt is None:
            return set()
        px, py = shared_pt
        lines = set()
        for orient, line, lo, hi in edge_segs[e_id]:
            # The stub segment is the one whose extent reaches the shared contact
            # (on its own axis) at the corridor line the contact sits on.
            if (
                orient == "h"
                and abs(round(py) - line) <= 1
                and lo - 1 <= px <= hi + 1
                or orient == "v"
                and abs(round(px) - line) <= 1
                and lo - 1 <= py <= hi + 1
            ):
                lines.add((orient, line))
        return lines

    _edge_by_id = {e.id: e for e in geo.edges}

    def _node_stub_lines(e_id: str, node_id: str) -> set:
        """Corridor lines of ``e_id``'s segment(s) touching its contact on ``node_id``."""
        e = _edge_by_id[e_id]
        pt: tuple[float, float] | None = None
        if e.source == node_id and node_id in geo.nodes:
            pt = e.exit_point(geo.nodes[node_id])
        elif e.target == node_id and node_id in geo.nodes:
            pt = e.entry_point(geo.nodes[node_id])
        if pt is None:
            return set()
        px, py = pt
        lines = set()
        for orient, line, lo, hi in edge_segs[e_id]:
            if (
                orient == "h"
                and abs(round(py) - line) <= 1
                and lo - 1 <= px <= hi + 1
                or orient == "v"
                and abs(round(px) - line) <= 1
                and lo - 1 <= py <= hi + 1
            ):
                lines.add((orient, line))
        return lines

    def _incident_span(e_id: str, node_id: str, orient: str, line: float):
        """Extent (lo, hi) of ``e_id``'s segment on ``(orient, line)`` that is
        incident to its contact on ``node_id`` — the shared-stub sub-interval."""
        e = _edge_by_id[e_id]
        pt: tuple[float, float] | None = None
        if e.source == node_id and node_id in geo.nodes:
            pt = e.exit_point(geo.nodes[node_id])
        elif e.target == node_id and node_id in geo.nodes:
            pt = e.entry_point(geo.nodes[node_id])
        if pt is None:
            return (float("inf"), float("-inf"))
        px, py = pt
        for o, ln, lo, hi in edge_segs[e_id]:
            if o != orient or abs(ln - line) > 1:
                continue
            if o == "h" and abs(round(py) - ln) <= 1 and lo - 1 <= px <= hi + 1:
                return (lo, hi)
            if o == "v" and abs(round(px) - ln) <= 1 and lo - 1 <= py <= hi + 1:
                return (lo, hi)
        return (float("inf"), float("-inf"))

    def _trunk_span(a: str, b: str, orient: str, line: float):
        # The shared stub covers only where BOTH edges' incident segments overlap.
        node = src_of[a] if src_of[a] == src_of[b] else tgt_of[a]
        la_ = _incident_span(a, node, orient, line)
        lb_ = _incident_span(b, node, orient, line)
        return (max(la_[0], lb_[0]), min(la_[1], lb_[1]))

    def _chain_span(a: str, b: str, node: str, orient: str, line: float):
        la_ = _incident_span(a, node, orient, line)
        lb_ = _incident_span(b, node, orient, line)
        return (max(la_[0], lb_[0]), min(la_[1], lb_[1]))

    out: list[tuple[str, str]] = []
    ids = list(edge_segs)
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            # 1.23.0: two branches of one trunk group run the shared bus on purpose.
            if _edge_by_id[a].trunk and _edge_by_id[a].trunk == _edge_by_id[b].trunk:
                continue
            # A CHAIN through one node (the target of one edge is the source of
            # the other, e.g. app→db and db→db') naturally touches that node's
            # opposite faces at its centre row — that shared contact point is the
            # node, not a merged corridor, so a chain pair is always exempt.
            #
            # 1.10.3: exempt only the two stubs INCIDENT to the chain node. The
            # wholesale exemption let a chain pair merge on a lane away from the
            # node (GenAI ``e6`` train→hub and ``e7`` hub→sql sharing y=690) with
            # no finding, so the repair loop never separated them.
            chain_node = (
                tgt_of[a]
                if tgt_of[a] == src_of[b]
                else src_of[a]
                if tgt_of[b] == src_of[a]
                else None
            )
            chain_lines = (
                _node_stub_lines(a, chain_node) | _node_stub_lines(b, chain_node)
                if chain_node is not None
                else set()
            )
            # A shared TRUNK is legitimate (diagram-standards "shared trunk,
            # opposite branches") ONLY as a shared *stub* that then branches
            # apart — "the branches never overlap". So two edges that leave the
            # SAME source (or reach the SAME target) are exempt when their
            # same-corridor segments merely TOUCH (share the stub point) but not
            # when they run merged along a genuine shared length. This closes the
            # blind spot where two same-target descents (dns→lb and cdn→lb both
            # dropping into one top-entry corridor) merged into one line yet were
            # exempted wholesale by a bare source/target-equality test (1.10.1).
            shares_endpoint = src_of[a] == src_of[b] or tgt_of[a] == tgt_of[b]
            # For a shared-endpoint pair, the ONE corridor line of the stub that
            # touches the common node is the sanctioned trunk; overlap there is
            # fine, overlap anywhere else is a merged run. Intersect both edges'
            # trunk lines so only a genuinely shared stub is exempted.
            trunk_lines = (
                _shared_stub_lines(a, b) & _shared_stub_lines(b, a) if shares_endpoint else set()
            )
            shared = _segments_merge(
                edge_segs,
                a,
                b,
                shares_endpoint,
                trunk_lines,
                chain_node,
                chain_lines,
                _trunk_span,
                _chain_span,
            )
            if shared:
                out.append(tuple(sorted((a, b))))  # type: ignore[arg-type]
    return sorted(set(out))


def check_arrow_style(geo: DiagramGeometry, min_stroke: float = 1.0) -> list[tuple[str, str]]:
    """Return ``(edge_id, reason)`` for edges that break the arrow/line style rule.

    AWS diagram conventions prefer **open** arrowheads over heavy filled ones and
    a minimum stroke width of ~1pt. This flags an edge whose ``endArrow`` is a
    filled head (``block``/``classic``/``diamond``/``oval`` with fill on), or
    whose ``strokeWidth`` is below ``min_stroke``. An edge that declares no
    ``endArrow`` inherits the draw.io default (``classic``, filled) and is
    flagged so the style is made explicit. ``strokeWidth`` absent is treated as
    the 1pt default and is not flagged on width alone.
    """
    filled_heads = {"block", "classic", "classicthin", "diamond", "diamondthin", "oval", "box"}
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        ea = (e.end_arrow or "").lower()
        # Open/none heads, or an explicitly unfilled head (endFill=0), are fine.
        if not ea:
            out.append((e.id, "arrowhead-unspecified-defaults-filled"))
        elif ea in filled_heads and e.end_fill != 0:
            out.append((e.id, f"filled-arrowhead-{ea}"))
        if e.stroke_width is not None and e.stroke_width < min_stroke:
            out.append((e.id, f"stroke-width-{e.stroke_width}<{min_stroke}"))
    return out


def check_edge_bidirectional(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, reason)`` for double-headed (bidirectional) edges.

    Provider guidance (AWS ``diagram-as-code``) is to draw a two-way
    relationship as **two single-ended edges**, or annotate one edge with
    request/response — never a single double-headed arrow, which hides an
    ambiguous dependency. An edge is a Bidirectional_Edge when its style sets
    **both** a non-``none`` ``startArrow`` and a non-``none`` ``endArrow``.

    Arrow-token defaults are resolved exactly as draw.io does: an unspecified
    ``startArrow`` is ``none`` (no start head), so the common single-head edge
    (start ``none``, end set or defaulted) is never flagged; an unspecified
    ``endArrow`` inherits the default head. So the rule fires only when the
    author has *explicitly* placed a head on the start too. Advisory
    (``edge-bidirectional``, WARNING, both classes; Requirement 1).
    """
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        # An unspecified startArrow resolves to "none": a single-head edge.
        sa = (e.start_arrow or "none").lower()
        if sa == "none":
            continue
        # startArrow is a real head; the edge is bidirectional unless the end
        # was explicitly turned off (endArrow=none).
        ea = (e.end_arrow or "").lower()
        if ea == "none":
            continue
        out.append((e.id, f"double-head-start-{sa}-end-{ea or 'default'}"))
    return out


def _face_of_contact(frac: tuple[float | None, float | None]) -> str | None:
    """Return the single face a contact sits on (``top``/``bottom``/``left``/``right``)."""
    if None in frac:
        return None
    faces = contact_faces(frac[0], frac[1])
    # A corner lies on two faces; treat it as its horizontal face for ordering.
    for name in ("right", "left", "top", "bottom"):
        if name in faces:
            return name
    return None


def _even_fractions(n: int) -> list[float]:
    """Return ``n`` evenly-spaced interior fractions across a face: ``k/(n+1)``."""
    return [round((k + 1) / (n + 1), 6) for k in range(n)]


def _grid_fractions(box: Box, face: str, fracs: list[float]) -> list[float]:
    """``fracs`` with each along-face position resolved onto the grid (FB-HM-5).

    An even fraction such as ``0.2`` on a 78 px face is ``15.6`` px, off the grid
    every waypoint snaps to, so the first leg of the edge turned diagonal
    (``edge-approach``). Only the along-face coordinate is snapped, by
    :func:`grid_resolve_contact`. When two snapped positions coincide, the
    unsnapped fractions are kept (distinct contacts matter more than the grid)."""
    horizontal = face in ("top", "bottom")
    snapped: list[float] = []
    for nf in fracs:
        frac = (
            (nf, 0.0 if face == "top" else 1.0)
            if horizontal
            else (0.0 if face == "left" else 1.0, nf)
        )
        _pt, (gx, gy) = grid_resolve_contact(box, frac)
        snapped.append(round(gx if horizontal else gy, 6))
    return snapped if len(set(snapped)) == len(snapped) else fracs


def check_port_bunching(geo: DiagramGeometry, min_sep: float = 0.15) -> list[tuple[str, str]]:
    """Return ``(node_id, face)`` where >=2 edges share a face with bunched contacts.

    When ``N >= 2`` edges exit (or enter) one node face and their along-face
    fractions are not evenly distributed — two lie closer than ``min_sep`` of the
    face, i.e. they nearly stack — the face is reported (1.10.5 A2). Deterministic
    node/face order. This is the *detector*; :func:`distribute_ports` computes the
    even fractions the cleanup applies.
    """
    faces = _collect_face_contacts(geo)
    out: list[tuple[str, str]] = []
    for (nid, face), entries in sorted(faces.items()):
        if len(entries) < 2:
            continue
        fracs = sorted(f for _eid, _side, f in entries)
        if any(b - a < min_sep - 1e-9 for a, b in zip(fracs, fracs[1:], strict=False)):
            out.append((nid, face))
    return sorted(set(out))


def _collect_face_contacts(
    geo: DiagramGeometry,
) -> dict[tuple[str, str], list[tuple[str, str, float]]]:
    """Group edge contacts by ``(node_id, face)``.

    Each value is a list of ``(edge_id, side, along_frac)`` where ``side`` is
    ``"exit"`` or ``"entry"`` and ``along_frac`` is the position along the face
    (the x-fraction for a top/bottom face, the y-fraction for left/right).
    """
    faces: dict[tuple[str, str], list[tuple[str, str, float]]] = {}
    for e in geo.edges:
        for nid, frac, side in (
            (e.source, e.exit, "exit"),
            (e.target, e.entry, "entry"),
        ):
            fx, fy = frac
            if nid not in geo.nodes or fx is None or fy is None:
                continue
            face = _face_of_contact(frac)
            if face is None:
                continue
            along = fx if face in ("top", "bottom") else fy
            faces.setdefault((nid, face), []).append((e.id, side, float(along)))
    return faces


def distribute_ports(
    geo: DiagramGeometry, min_sep: float = 0.15
) -> dict[str, dict[str, tuple[float, float]]]:
    """Return ``{edge_id: {side: (new_x, new_y)}}`` distributing bunched face ports.

    For every ``(node, face)`` the port-bunching detector flags, the edges on that
    face are re-fractioned to :func:`_even_fractions` in a **deterministic order
    keyed by the OTHER endpoint id** (then the edge id), so the assignment is
    stable and independent of input order. The face coordinate (0 or 1) is
    preserved; only the along-face fraction moves. ``side`` is ``"exit"`` or
    ``"entry"``. Only edges whose fraction actually changes are returned, so
    re-running on an evenly-distributed diagram yields ``{}`` (idempotent).
    """
    faces = _collect_face_contacts(geo)
    bunched = set(check_port_bunching(geo, min_sep=min_sep))
    by_id = {e.id: e for e in geo.edges}
    out: dict[str, dict[str, tuple[float, float]]] = {}
    for (nid, face), entries in sorted(faces.items()):
        if (nid, face) not in bunched:
            continue

        def _other(entry: tuple[str, str, float]) -> str:
            eid, side, _ = entry
            e = by_id[eid]
            return (e.target if side == "exit" else e.source) or ""

        ordered = sorted(entries, key=lambda en: (_other(en), en[0]))
        new_fracs = _grid_fractions(geo.nodes[nid], face, _even_fractions(len(ordered)))
        for (eid, side, along), nf in zip(ordered, new_fracs, strict=False):
            if abs(nf - along) <= 1e-9:
                continue
            by_id[eid]
            if face == "top":
                new = (nf, 0.0)
            elif face == "bottom":
                new = (nf, 1.0)
            elif face == "left":
                new = (0.0, nf)
            else:  # right
                new = (1.0, nf)
            out.setdefault(eid, {})[side] = (round(new[0], 6), round(new[1], 6))
    return out


def _long_runs(
    e: EdgeGeom, geo: DiagramGeometry, grid: int = GRID
) -> list[tuple[str, float, float, float]]:
    """Return an edge's long axis-aligned runs as ``(orient, line, lo, hi)``.

    ``orient`` is ``"h"`` or ``"v"``; ``line`` is the shared coordinate (y for a
    horizontal run, x for a vertical one); ``lo``/``hi`` bound the run on its own
    axis. A run must span more than ``2*grid`` to count as a trunk. Mirrors the
    long-run extraction ``check_corridor_sharing`` uses.
    """
    contacts = _edge_contacts(geo, e)
    pts: list[Point] = list(e.points)
    if contacts is not None:
        pts = [contacts[0]] + pts + [contacts[1]]
    runs: list[tuple[str, float, float, float]] = []
    for (x0, y0), (x1, y1) in zip(pts, pts[1:], strict=False):
        if abs(y1 - y0) <= AXIS_EPS and abs(x1 - x0) > 2 * grid:
            runs.append(("h", y0, min(x0, x1), max(x0, x1)))
        elif abs(x1 - x0) <= AXIS_EPS and abs(y1 - y0) > 2 * grid:
            runs.append(("v", x0, min(y0, y1), max(y0, y1)))
    return runs


def check_parallel_trunks(geo: DiagramGeometry, grid: int = GRID) -> list[tuple[str, str]]:
    """Return ``(edge_a, edge_b)`` id pairs whose long runs coincide on one line.

    Two edges whose long runs sit on the **same** grid line (same y for a
    horizontal run, same x for a vertical one) with overlapping extent draw as a
    single line (1.10.5 A3). This is the *detector*; :func:`offset_parallel_trunks`
    computes the fixed-step offset the cleanup applies. Deterministic, de-duped.

    Distinct from ``corridor-sharing``: this fires only on an EXACT co-linear
    overlap (the two runs on the identical line, the merged-into-one case the
    offset pass repairs), where ``corridor-sharing`` also flags near-parallel
    runs and carries the shared-trunk/chain exemptions. Kept separate so the A3
    cleanup has a precise, exemption-free target.
    """
    runs = {e.id: _long_runs(e, geo, grid) for e in geo.edges}
    ids = sorted(runs)
    out: list[tuple[str, str]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            found = False
            for oa, la, loa, hia in runs[a]:
                for ob, lb, lob, hib in runs[b]:
                    if oa != ob or abs(la - lb) > AXIS_EPS:
                        continue
                    if min(hia, hib) - max(loa, lob) > grid:
                        found = True
                        break
                if found:
                    break
            if found:
                out.append((a, b))
    return sorted(set(out))


def offset_parallel_trunks(
    geo: DiagramGeometry, grid: int = GRID, offset: int = PARALLEL_TRUNK_OFFSET
) -> dict[str, list[Point]]:
    """Return ``{edge_id: new_points}`` offsetting the higher-id edge of each pair.

    For every co-linear pair :func:`check_parallel_trunks` flags, the
    **higher-id** edge's coincident run is shifted by one ``offset`` grid step off
    the shared line (a horizontal run moves in ``y``, a vertical run in ``x``), so
    the two no longer overprint. The lower-id edge is left in place, making the
    assignment deterministic. Only shifted edges are returned; a diagram with no
    coincident trunks yields ``{}`` (idempotent). The shift is snapped to the
    grid, and applied only to a waypoint that actually lies on the shared line.
    """
    pairs = check_parallel_trunks(geo, grid)
    by_id = {e.id: e for e in geo.edges}
    runs = {e.id: _long_runs(e, geo, grid) for e in geo.edges}
    # Collect, per higher-id edge, the (orient, line) it must move off.
    to_move: dict[str, set] = {}
    for a, b in pairs:
        hi_id = b  # b > a by construction (sorted pair)
        for oa, la, loa, hia in runs[a]:
            for ob, lb, lob, hib in runs[hi_id]:
                if oa == ob and abs(la - lb) <= AXIS_EPS and min(hia, hib) - max(loa, lob) > grid:
                    to_move.setdefault(hi_id, set()).add((ob, round(lb)))
    out: dict[str, list[Point]] = {}
    for eid, lines in to_move.items():
        e = by_id[eid]
        pts = [tuple(p) for p in e.points]
        moved = False
        new_pts: list[Point] = []
        for px, py in pts:
            npx, npy = px, py
            for orient, line in lines:
                if orient == "h" and abs(round(py) - line) <= AXIS_EPS:
                    npy = snap(py + offset, grid)
                    moved = True
                elif orient == "v" and abs(round(px) - line) <= AXIS_EPS:
                    npx = snap(px + offset, grid)
                    moved = True
            new_pts.append((npx, npy))
        if moved:
            out[eid] = new_pts
    return out


def check_detour_hook(
    geo: DiagramGeometry, coeff: float = DETOUR_HOOK_COEFF
) -> list[tuple[str, str]]:
    """Return ``(edge_id, reason)`` for edges routed far longer than they need.

    An edge's routed Manhattan length is compared to the straight Manhattan
    distance between its two contact points. When ``routed > coeff * manhattan``
    (and the manhattan distance is non-trivial) the edge loops out and back — a
    "detour hook" (1.10.5 B3). The reason carries the measured ratio. A
    zero-distance (self-loop-ish) or already-short edge is skipped.
    """
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) < 2:
            continue
        routed = sum(
            abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(poly, poly[1:], strict=False)
        )
        (sx, sy), (tx, ty) = poly[0], poly[-1]
        manhattan = abs(tx - sx) + abs(ty - sy)
        if manhattan <= 2 * geo.grid:
            continue  # contacts nearly co-located; ratio is meaningless
        if routed > coeff * manhattan + AXIS_EPS:
            out.append((e.id, f"detour-ratio-{routed / manhattan:.2f}"))
    return out


#: FB-HM-13: an edge that leaves the bounding box of its two contacts by at least
#: this many grid steps on two or more sides wraps around its endpoints.
ROUTE_WRAP_STEPS = 6


def check_route_wraps(geo: DiagramGeometry, steps: int = ROUTE_WRAP_STEPS) -> list[tuple[str, str]]:
    """Return ``(edge_id, reason)`` for edges whose route wraps its endpoints.

    ``detour-hook`` compares route length with the contact distance, so a loop
    forced by the directional contract between far-apart endpoints (right exit,
    around the source, left entry) passes: it is long because the endpoints are
    far apart. This measures how far the route extends past the bounding box of
    its two contacts instead. Two or more sides at ``steps`` grid steps or more
    is a wrap; reason ``route-wraps-<sides>`` (``left``, ``right``, ``top``,
    ``bottom``). An edge ``check_detour_hook`` already reports is left out.
    Lint-only advisory (FB-HM-13): the engine's passes do not read it."""
    hooked = {eid for eid, _r in check_detour_hook(geo)}
    reach = steps * geo.grid
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) < 2 or e.id in hooked:
            continue
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        (sx, sy), (tx, ty) = poly[0], poly[-1]
        ext = {
            "left": min(sx, tx) - min(xs),
            "right": max(xs) - max(sx, tx),
            "top": min(sy, ty) - min(ys),
            "bottom": max(ys) - max(sy, ty),
        }
        sides = [k for k, v in ext.items() if v >= reach - AXIS_EPS]
        if len(sides) >= 2:
            out.append((e.id, "route-wraps-" + "-".join(sides)))
    return out


def check_structural_integrity(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(offender_id, reason)`` for structural defects in the model.

    Cross-checked against the ``awesome-copilot`` draw.io validator; only the
    checks NOT already enforced elsewhere are implemented here (``edge-endpoint``
    already covers a *missing* source/target reference via the CLI; ``parse-error``
    covers a parent CYCLE). This adds:

    * ``edge-unresolved-source:<id>`` / ``edge-unresolved-target:<id>`` — an edge
      whose ``source``/``target`` id resolves to neither a node nor a container
      box in the built geometry (a reference that survived parsing but points at
      nothing placeable).
    * ``node-no-geometry`` — a node id present in the model with a non-positive
      width or height (``build_geometry`` already drops a width-less node, so
      this fires only when a zero-area box slipped through; kept as the copilot
      validator's "every node has geometry" rule made explicit).

    Two copilot-validator rules are NOT re-checked here, by design:

    * **Duplicate cell ids** — the single ``.drawio`` parser keys cells by id
      into a mapping, so a duplicate id is collapsed before ``build_geometry``
      ever sees it; there is no deterministic post-parse signal of it in
      ``DiagramGeometry``.
    * **Parent-chain integrity** — a parent that does not exist, or a parent
      cycle, is already surfaced by the parser: ``absolute_origin`` raises
      ``DrawioParseError("parent-cycle:<id>")`` (→ ``parse-error``) on a cycle,
      and a node whose parent is neither the root layer nor a boundary container
      is simply not placed, so it cannot reach a routing check.

    Both limitations are recorded in ``diagram-lint.md`` (``structural-integrity``).
    """
    out: list[tuple[str, str]] = []
    placeable = set(geo.nodes) | set(geo.containers) | set(geo.annotations)
    for e in geo.edges:
        if e.source and e.source not in placeable:
            out.append((e.id, f"edge-unresolved-source:{e.source}"))
        if e.target and e.target not in placeable:
            out.append((e.id, f"edge-unresolved-target:{e.target}"))
    for nid, box in sorted(geo.nodes.items()):
        if box.w <= 0 or box.h <= 0:
            out.append((nid, "node-no-geometry"))
    return sorted(set(out))


def check_edge_escapes_container(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, container_id)`` for routes that LEAVE the innermost
    container holding both of their endpoints.

    diagram-standards (*Route around a container, not through it*; *Reserve the
    right margin for Flow/Legend … route edges within the diagram body*): an edge
    between two nodes of one container is drawn inside that container. A run that
    steps out of it — into the strip between a region and its account, or out of
    the account into the right margin where the Flow/Legend furniture lives — reads
    as a relationship with something outside the box, and crosses its border
    twice for nothing. The canonical defects: OCI ``hub → model-storage`` turning
    in the gap OUTSIDE the region it never leaves (a corridor allocated one column
    past a region-rightmost source), and the 1.10.5 ``api → streaming`` override
    running down the right margin along the Flow box.

    The innermost common container is the smallest Boundary box enclosing both
    endpoint boxes; a polyline is convex-hull-bounded by its points, so a route
    stays inside a rectangle exactly when every waypoint does. An edge whose
    endpoints share no container (an external actor, a cross-cloud hop) is not
    judged."""
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        # A boundary-to-boundary edge (container endpoint, WS10) is anchored on
        # a container face by design, so "leaves the common container of its two
        # nodes" does not apply — it has a container AS an endpoint.
        if e.source not in geo.nodes or e.target not in geo.nodes:
            continue
        poly = edge_polyline(geo, e)
        if len(poly) < 3:
            continue
        s, t = geo.nodes[e.source], geo.nodes[e.target]
        common = [
            (cid, c) for cid, c in geo.containers.items() if _box_inside(s, c) and _box_inside(t, c)
        ]
        if not common:
            continue
        cid, c = min(common, key=lambda kv: (kv[1].w * kv[1].h, kv[0]))
        for x, y in poly[1:-1]:
            if (
                x < c.x - AXIS_EPS
                or x > c.right + AXIS_EPS
                or y < c.y - AXIS_EPS
                or y > c.bottom + AXIS_EPS
            ):
                out.append((e.id, cid))
                break
    return sorted(set(out))


def check_edge_crosses_legend(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, text_cell_id)`` for routes that run through, or along
    within one grid step of, a ``Flow`` / ``Legend`` box.

    diagram-standards (*No edge–label / edge–legend crossings*): keep every edge
    clear of the right-side Flow and Legend cells. ``edge-routing`` has always
    described this ("overlaps a label/legend") but never read the text boxes, so a
    run riding the Flow box's left border (the 1.10.5 OCI ``e3`` override at
    ``x=1010``, exactly the box's left edge) linted clean. The box is grown by one
    grid step so a run hugging its border counts, the same halo a container
    border gets."""
    furniture = [
        (cid, b)
        for cid, b in sorted(geo.text_boxes.items())
        if geo.text_headings.get(cid, "").strip().lower() in LEGEND_HEADINGS
        or cid in geo.text_obstacles
    ]
    return _edges_through_boxes(geo, furniture)


def check_edge_crosses_obstacle(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """``(edge_id, callout_id)`` for routes through an opt-in obstacle callout
    (1.23.0, ``kiroObstacle=1``): the obstacle subset of
    :func:`check_edge_crosses_legend`, which the caption planner uses to pick the
    edges it must re-route."""
    return _edges_through_boxes(
        geo,
        [(cid, geo.text_boxes[cid]) for cid in sorted(geo.text_obstacles & set(geo.text_boxes))],
    )


def _edges_through_boxes(
    geo: DiagramGeometry, furniture: list[tuple[str, Box]]
) -> list[tuple[str, str]]:
    if not furniture:
        return []
    out: list[tuple[str, str]] = []
    step = geo.grid or GRID
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) < 2:
            continue
        for cid, b in furniture:
            halo = Box(cid, b.x - step, b.y - step, b.w + 2 * step, b.h + 2 * step)
            if any(
                segment_crosses_box(p, q, halo, inset=0.0)
                for p, q in zip(poly, poly[1:], strict=False)
            ):
                out.append((e.id, cid))
    return sorted(set(out))


def check_edge_crosses_title(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, "title")`` for a route that runs through the title band.

    diagram-standards (Theme 26): the title cell occupies a reserved band at the
    top of the canvas; the router must not cross it. In 09 two edges routed up
    above the top node row — straight through where the title sits — making it
    hard to read. The title cell is the ``text_boxes`` entry whose id is
    ``title`` (the shared builder's ``title_cell``). The box is grown by one grid
    step so a run hugging the title's edge counts too, the same halo the legend
    keep-out uses. Advisory (WARNING)."""
    tbox = geo.text_boxes.get("title")
    if tbox is None:
        return []
    step = geo.grid or GRID
    halo = Box("title", tbox.x - step, tbox.y - step, tbox.w + 2 * step, tbox.h + 2 * step)
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) < 2:
            continue
        if any(
            segment_crosses_box(p, q, halo, inset=0.0) for p, q in zip(poly, poly[1:], strict=False)
        ):
            out.append((e.id, "title"))
    return sorted(set(out))


def check_edge_jog(geo: DiagramGeometry) -> list[tuple[str, str]]:
    """Return ``(edge_id, reason)`` for an edge between two DIRECTLY FACING nodes
    that is not drawn as one straight segment
    (``agent-tool-invoker → agent-bedrock-llm``).

    ``level-jog``: exit on the right face, entry on the left face, the two boxes
    share a horizontal band wider than a grid step with no node between them, yet
    the exit and entry heights differ. ``drop-jog``: the vertical mirror (bottom
    exit, top entry, shared column)."""
    out: list[tuple[str, str]] = []
    for e in geo.edges:
        # A boundary-to-boundary edge (container endpoint, WS10) is not a
        # node-facing jog: the "directly facing nodes" test does not apply.
        if e.source not in geo.nodes or e.target not in geo.nodes:
            continue
        contacts = _edge_contacts(geo, e)
        if contacts is None:
            continue
        (ex, ey), (nx, ny) = contacts
        s, t = geo.nodes[e.source], geo.nodes[e.target]
        ef, nf = contact_faces(*e.exit), contact_faces(*e.entry)
        others = [b for nid, b in geo.nodes.items() if nid not in (e.source, e.target)]
        if "right" in ef and "left" in nf and t.x >= s.right:
            lo, hi = max(s.y, t.y), min(s.bottom, t.bottom)
            if (
                hi - lo > GRID
                and abs(ey - ny) > AXIS_EPS
                and not any(
                    b.x < t.x and b.right > s.right and b.y < hi and b.bottom > lo for b in others
                )
            ):
                out.append((e.id, "level-jog"))
        elif "bottom" in ef and "top" in nf and t.y >= s.bottom:
            lo, hi = max(s.x, t.x), min(s.right, t.right)
            if (
                hi - lo > GRID
                and abs(ex - nx) > AXIS_EPS
                and not any(
                    b.y < t.y and b.bottom > s.bottom and b.x < hi and b.right > lo for b in others
                )
            ):
                out.append((e.id, "drop-jog"))
    return sorted(set(out))
