"""Trunk (bus) edges: one shared segment from a hub, then orthogonal branches (1.23.0).

``EdgeSpec.trunk`` names a group. The edges of a group share one endpoint, the
hub (one source: fan-out, one target: fan-in), and are drawn as a comb: every
edge uses the hub's face-centre contact, the shared straight trunk runs to a bus
one stair step away, and each branch turns along the bus to its own row. The
geometry is :func:`rule_engine.diagram_layout.comb_routes`, the same function the
hand-pinned :func:`~rule_engine.diagram_layout.comb_edges` helper uses.

It runs once on the finished layout (:func:`apply_trunks`), only when a spec
declares a trunk, so a spec without one is byte-identical. A group that cannot
be drawn (no room beside the hub, or a leg would cross another node) keeps its
normally routed edges and adds ``trunk-skipped:<group>:<reason>`` to
``layout_warnings``.

Limits of this first version: one trunk per hub face and direction, a straight
trunk, orthogonal branches, hub-side contact at the face centre, no
container-endpoint edges, no separate marker per tree (every branch keeps its
own marker).
"""

from __future__ import annotations

import re
from dataclasses import replace

try:
    from ..diagram_layout import comb_routes
    from .base import SpecError
    from .model import DiagramSpec, EdgeSpec, PlacedDiagram, PlacedEdge
except ImportError:  # pragma: no cover - flat-module fallback
    from diagram_layout import comb_routes  # type: ignore[no-redef]
    from layout.base import SpecError  # type: ignore[no-redef]
    from layout.model import (  # type: ignore[no-redef]
        DiagramSpec,
        EdgeSpec,
        PlacedDiagram,
        PlacedEdge,
    )


def _groups(edges) -> dict[str, list[EdgeSpec]]:
    out: dict[str, list[EdgeSpec]] = {}
    for e in edges:
        if getattr(e, "trunk", ""):
            out.setdefault(e.trunk, []).append(e)
    return out


def _hub_of(group: list[EdgeSpec]) -> tuple[str, bool] | None:
    """``(hub id, fan_in)`` when the group shares exactly one endpoint, else ``None``."""
    sources = {e.source for e in group}
    targets = {e.target for e in group}
    if len(sources) == 1 and len(targets) == len(group):
        return next(iter(sources)), False
    if len(targets) == 1 and len(sources) == len(group):
        return next(iter(targets)), True
    return None


def validate_trunks(spec: DiagramSpec) -> None:
    """Raise :class:`SpecError` for a trunk group that cannot be one bus."""
    node_ids = {n.id for n in spec.nodes}
    seen: dict[tuple[str, bool], str] = {}
    for gid, group in sorted(_groups(spec.edges).items()):
        if len(group) < 2:
            raise SpecError(f"trunk {gid!r} has one edge; a trunk needs at least two branches")
        for e in group:
            if e.peering:
                raise SpecError(f"trunk {gid!r}: edge {e.id!r} is a peering edge")
            if e.source not in node_ids or e.target not in node_ids:
                raise SpecError(f"trunk {gid!r}: edge {e.id!r} must join two nodes")
        hub = _hub_of(group)
        if hub is None:
            raise SpecError(
                f"trunk {gid!r}: its edges must share one source (fan-out) or one target "
                "(fan-in), each with a different other endpoint"
            )
        if hub in seen:
            raise SpecError(
                f"trunks {seen[hub]!r} and {gid!r} share the hub {hub[0]!r} on one face; "
                "a face carries one trunk"
            )
        seen[hub] = gid


def apply_trunks(placed: PlacedDiagram) -> PlacedDiagram:
    """``placed`` with every drawable trunk group routed as a comb."""
    groups = _groups(e.spec for e in placed.edges)
    if not groups:
        return placed
    by_id = {pe.spec.id: i for i, pe in enumerate(placed.edges)}
    edges = list(placed.edges)
    warnings: list[str] = []
    drawn: set[str] = set()
    for gid in sorted(groups):
        group = groups[gid]
        hub = _hub_of(group)
        if hub is None:  # pragma: no cover - validate_trunks rejects it first
            continue
        hub_id, fan_in = hub
        others = [e.source if fan_in else e.target for e in group]
        members = {hub_id, *others}

        def rect(nid: str) -> tuple[float, float, float, float]:
            b = placed.nodes[nid]
            return (b.x, b.y, b.w, b.h)

        # A north-south diagram draws the comb top to bottom; if that has no
        # room the other orientation is tried (and the reverse for left-right).
        first = placed.spec.axis == "north-south"
        for vertical in (first, not first):
            result = comb_routes(
                rect(hub_id),
                [rect(o) for o in others],
                fan_in=fan_in,
                vertical=vertical,
                obstacles=[rect(n) for n in sorted(placed.nodes) if n not in members],
            )
            if not isinstance(result, str):
                break
        if isinstance(result, str):
            warnings.append(f"trunk-skipped:{gid}:{result}") if (
                f"trunk-skipped:{gid}:{result}" not in placed.layout_warnings
            ) else None
            continue
        drawn.update(e.id for e in group)
        for e, (start, end, pts) in zip(group, result, strict=True):
            sb, tb = placed.nodes[e.source], placed.nodes[e.target]
            edges[by_id[e.id]] = PlacedEdge(
                spec=e,
                exit=((start[0] - sb.x) / sb.w, (start[1] - sb.y) / sb.h),
                entry=((end[0] - tb.x) / tb.w, (end[1] - tb.y) / tb.h),
                points=list(pts),
            )
    if not warnings and not drawn:
        return placed
    # A finding the first routing reported only between edges of a drawn comb
    # (``corridor-sharing: ('e3', 'e4')``) is gone with that routing.
    kept = tuple(
        w
        for w in placed.layout_warnings
        if not (ids := re.findall(r"'([^']+)'", w)) or any(i not in drawn for i in ids)
    )
    return replace(placed, edges=edges, layout_warnings=kept + tuple(warnings))
