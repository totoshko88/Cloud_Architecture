"""Coordinate-free callouts (1.21.0, consolidated item 9, FB-FDE-12).

``DiagramSpec.callouts`` is a tuple of :class:`~rule_engine.layout.model.CalloutSpec`
``(id, text, anchor, side)``: an explanatory note that names the node or
container it explains and carries no coordinate. This module places the notes
and hands them to ``build_diagram(callouts=...)``.

**Placement (the S variant).** Notes sit in a dedicated column in the right
margin, one pad right of everything the diagram draws (every container, node
icon and node caption). Each note's top is the top of its anchor, pushed down
only as far as needed to clear the note above it. The column lies outside every
container and node footprint, so no route has a reason to enter it, and
:func:`~rule_engine.layout.repair.legend_clear_right` clears it, so the
``Flow`` / ``Legend`` blocks start right of the notes. The boxes are NOT
obstacles inside the routing solver: reserving a slot beside an anchor in the
node grid would resize containers (a 200 px note does not fit the 142 px gap
between two columns) and move routed geometry, which is the M design this
release does not take.

**``side="below"`` (1.23.0).** The note sits centred under its anchor, one grid
step below a container's bottom or below a node's caption band, pushed down only
as far as needed to clear an earlier ``below`` note it would overlap. It lies
inside the diagram body, so it can be in an edge's way: set
``CalloutSpec.obstacle=True`` (``placed_callouts`` copies it to
:attr:`~rule_engine.diagram_layout.Callout.obstacle`) and the finishing passes
keep every route off it. Placement does not move nodes or resize containers: a
note that would land on a node is the author's to relocate.

A spec with no callouts is untouched (``()`` default, byte-identical).
"""

from __future__ import annotations

import dataclasses
import math

from ..diagram_layout import CALLOUT_LEGEND_LINE
from ..geometry import Box
from ..text_metrics import FURNITURE_CHAR_W
from .model import DiagramSpec, PlacedDiagram

#: Width of a placed note, the :class:`~rule_engine.diagram_layout.Callout` default.
CALLOUT_W = 200
_GRID = 10
_PAD = 30
_LEAD = 16
_INNER = 20
_CAPTION_BAND = 30
CALLOUT_SIDES = ("right", "below")


def _height(text: str, w: int = CALLOUT_W) -> int:
    per_line = max(1, int((w - _INNER) / FURNITURE_CHAR_W))
    lines = sum(max(1, math.ceil(len(ln) / per_line)) for ln in text.split("\n"))
    return int(math.ceil((lines * _LEAD + _INNER) / _GRID) * _GRID)


def validate_callouts(spec: DiagramSpec, anchors: set[str]) -> list[str]:
    """One message per fault in ``spec.callouts`` (empty when valid)."""
    out: list[str] = []
    seen: set[str] = set()
    for c in spec.callouts:
        if c.id in seen:
            out.append(f"duplicate callout id {c.id!r}")
        seen.add(c.id)
        if c.id in anchors:
            out.append(f"callout id {c.id!r} collides with a node or container id")
        if c.anchor not in anchors:
            out.append(f"callout {c.id!r} anchors to unknown node or container {c.anchor!r}")
        if c.side not in CALLOUT_SIDES:
            out.append(f"callout {c.id!r} has side {c.side!r}; use 'right' or 'below'")
    return out


def callout_boxes(
    spec: DiagramSpec,
    nodes: dict[str, Box],
    containers: dict[str, Box],
    right: float | None = None,
) -> dict[str, Box]:
    """Absolute boxes of ``spec.callouts``, in declaration-independent order
    (anchor top, then id). ``right`` is the x the column must clear; by default
    :func:`~rule_engine.layout.repair.legend_clear_right` without the notes."""
    if not spec.callouts:
        return {}
    anchors: dict[str, Box] = {**containers, **nodes}
    if right is None:
        from .repair import legend_clear_right

        right = legend_clear_right(dataclasses.replace(spec, callouts=()), nodes, containers)
    x = int(math.ceil((right + _PAD) / _GRID) * _GRID)
    todo = sorted(
        (c for c in spec.callouts if c.anchor in anchors and c.side != "below"),
        key=lambda c: (anchors[c.anchor].y, c.id),
    )
    out: dict[str, Box] = {}
    bottom = -1e9
    below = sorted(
        (c for c in spec.callouts if c.anchor in anchors and c.side == "below"),
        key=lambda c: (anchors[c.anchor].bottom, anchors[c.anchor].x, c.id),
    )
    for c in below:
        a = anchors[c.anchor]
        h = _height(c.text)
        bx = int(round((a.x + a.w / 2 - CALLOUT_W / 2) / _GRID) * _GRID)
        by = a.bottom + (_CAPTION_BAND if c.anchor in nodes else 0) + _GRID
        by = int(math.ceil(by / _GRID) * _GRID)
        for prev in list(out.values()):  # stack under an earlier note it overlaps
            if bx < prev.right and prev.x < bx + CALLOUT_W and by < prev.bottom and prev.y < by + h:
                by = int(math.ceil((prev.bottom + _GRID) / _GRID) * _GRID)
        out[c.id] = Box(c.id, bx, by, CALLOUT_W, h)
    for c in todo:
        h = _height(c.text)
        y = int(max(anchors[c.anchor].y, bottom + _GRID))
        y = int(math.ceil(y / _GRID) * _GRID)
        out[c.id] = Box(c.id, x, y, CALLOUT_W, h)
        bottom = y + h
    return out


def placed_callouts(placed: PlacedDiagram) -> list:
    """The :class:`~rule_engine.diagram_layout.Callout` cells for a placed
    diagram, ready for ``build_diagram(callouts=...)``. Empty when the spec
    declares none."""
    from ..diagram_layout import Callout

    boxes = callout_boxes(placed.spec, placed.nodes, placed.containers)
    texts = {c.id: c.text for c in placed.spec.callouts}
    obstacle = {c.id: c.obstacle for c in placed.spec.callouts}
    anchor = {c.id: c.anchor for c in placed.spec.callouts}
    return [
        Callout(
            id=i,
            text=texts[i],
            x=int(b.x),
            y=int(b.y),
            w=int(b.w),
            h=int(b.h),
            obstacle=obstacle[i],
            anchor=anchor[i],
        )
        for i, b in boxes.items()
    ]


__all__ = ["CALLOUT_LEGEND_LINE", "callout_boxes", "placed_callouts", "validate_callouts"]
