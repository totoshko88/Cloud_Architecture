"""Skirt a foreign container with a long horizontal leg (1.24.0, FB-HM-7; default since 1.25.0).

A cross-region lane is allocated beside the source row. The containers are grown
only after routing, so a lane that was clear when it was allocated can end up
running through a box that holds neither endpoint (``edge-crosses-container``,
for example the replication arrow ``l11`` through the passive VPC of the HA
landscapes). :func:`skirt_foreign_containers` runs on the SETTLED geometry, at
the end of the finishing stage, unless ``DiagramSpec.skirt_foreign`` is set to false.

For each edge it looks at the interior horizontal legs. A leg that crosses the
interior of a container holding neither endpoint is tried at a lane
:data:`SKIRT_MARGIN` above the topmost, and below the lowest, such container.
A trial is kept only when the oracle stays clean and ``route_cost`` strictly
drops. When the leg ends in the last interior waypoint, that final vertical moves
:data:`SKIRT_SIDE_SHIFT` toward the source, so it keeps more than the 40px rail
clearance from the target's column (the ``test_route_quality`` rails ratchet).

shortcut: horizontal interior legs of an edge with 4 or more waypoints only;
spine, straight and two-point edges are not skirted. Upgrade when a shipped
diagram needs it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

try:
    from ..diagram_layout import GRID
    from .model import PlacedDiagram, PlacedEdge, Point
except ImportError:  # pragma: no cover - flat-module fallback
    from diagram_layout import GRID  # type: ignore[no-redef]
    from layout.model import PlacedDiagram, PlacedEdge, Point  # type: ignore[no-redef]

if TYPE_CHECKING:
    try:
        from ..geometry import Box
    except ImportError:  # pragma: no cover
        from geometry import Box  # type: ignore[no-redef]

#: Clearance between the skirt lane and the container it passes, in px.
SKIRT_MARGIN = 3 * GRID
#: How far the final vertical moves toward the source, in px (rails ratchet).
SKIRT_SIDE_SHIFT = 2 * GRID
#: A leg shorter than this is a jog, not a lane.
_MIN_LEG = 4 * GRID


def _inside(inner: Box, outer: Box) -> bool:
    return (
        outer.x <= inner.x
        and inner.right <= outer.right
        and outer.y <= inner.y
        and inner.bottom <= outer.bottom
    )


def foreign_containers(
    src: Box, tgt: Box, containers: dict[str, Box], x_lo: float, x_hi: float, y: float
) -> list[Box]:
    """Containers that hold neither ``src`` nor ``tgt`` and whose interior a
    horizontal leg ``x_lo..x_hi`` at ``y`` crosses. Sorted by id."""
    return [
        c
        for _cid, c in sorted(containers.items())
        if not _inside(src, c)
        and not _inside(tgt, c)
        and c.x < x_hi
        and c.right > x_lo
        and c.y < y < c.bottom
    ]


def skirt_trials(
    points: Sequence[Point], src: Box, tgt: Box, containers: dict[str, Box]
) -> list[list[Point]]:
    """Waypoint lists that move one crossing leg of ``points`` above or below
    the containers it crosses (above first), in leg order. ``[]`` when no
    interior horizontal leg crosses a foreign container. Pure."""
    pts = list(points)
    out: list[list[Point]] = []
    for i in range(1, len(pts) - 2):  # interior legs only
        (x0, y0), (x1, y1) = pts[i], pts[i + 1]
        if y0 != y1 or abs(x1 - x0) < _MIN_LEG:
            continue
        foes = foreign_containers(src, tgt, containers, min(x0, x1), max(x0, x1), y0)
        if not foes:
            continue
        for y_new in (
            min(c.y for c in foes) - SKIRT_MARGIN,
            max(c.bottom for c in foes) + SKIRT_MARGIN,
        ):
            trial = list(pts)
            trial[i], trial[i + 1] = (x0, y_new), (x1, y_new)
            if i + 2 == len(trial) - 1 and trial[i + 2][0] == x1:
                step = SKIRT_SIDE_SHIFT if x1 > x0 else -SKIRT_SIDE_SHIFT
                if abs(x1 - step - x0) > 0 and (x1 - step - x0) * (x1 - x0) > 0:
                    trial[i + 1] = (x1 - step, y_new)
                    trial[i + 2] = (x1 - step, trial[i + 2][1])
            out.append(trial)
    return out


def skirt_foreign_containers(candidate: PlacedDiagram) -> PlacedDiagram:
    """Return ``candidate`` with crossing legs skirted (see the module doc).

    A no-op (the same object) unless ``candidate.spec.skirt_foreign``. Every
    trial is judged on the whole diagram: oracle clean and a strictly lower
    ``route_cost`` tuple, so a skirt that adds a crossing is never kept."""
    if not getattr(candidate.spec, "skirt_foreign", False):
        return candidate
    from .pipeline import _finished_cost, _run_oracle  # local: avoid a load cycle

    cur = candidate
    for idx, pe in enumerate(list(candidate.edges)):
        src, tgt = cur.nodes.get(pe.spec.source), cur.nodes.get(pe.spec.target)
        if src is None or tgt is None or len(pe.points) < 4:
            continue
        base = _finished_cost(cur).as_tuple()
        best: tuple[tuple, PlacedDiagram] | None = None
        for npts in skirt_trials(pe.points, src, tgt, cur.containers):
            edges = list(cur.edges)
            edges[idx] = PlacedEdge(spec=pe.spec, exit=pe.exit, entry=pe.entry, points=npts)
            trial = replace(cur, edges=edges)
            if not _run_oracle(trial).clean:
                continue
            cost = _finished_cost(trial).as_tuple()
            if cost < base and (best is None or cost < best[0]):
                best = (cost, trial)
        if best is not None:
            cur = best[1]
    return cur
