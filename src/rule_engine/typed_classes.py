"""The ``topology`` and ``comparison`` diagram classes (1.20.0, opt-in).

Course teaching figures of 13-21 nodes have no valid class: ``flow`` caps at 12
nodes (ERROR) and ``landscape`` demands a ``summary_of`` and escalates padding
and direction to ERROR. A companion may therefore declare one of two further
classes. Both read as ``flow`` for every rule except the ones named here, so
padding, direction and routing stay at WARNING and no summary is required.

``topology``
    One connected figure above the flow cap: ``node-count`` is an ERROR above
    ``TOPOLOGY_NODE_CAP`` nodes.

``comparison``
    Two or more side-by-side panels (a before / after, two providers). A panel
    is an outermost Boundary container. ``node-count`` uses the landscape
    thresholds for the whole figure and the ``panel-node-count`` rule holds each
    panel to ``COMPARISON_PANEL_NODE_CAP`` nodes. Panels are separate pictures by
    design, so ``legend-placement`` does not judge the right-margin position of
    the Flow / Legend boxes (only overlaps), and ``graph-islands`` stays inert
    (it is landscape-only).

Neither class requires ``summary_of`` (``summary_required`` is false).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

DIAGRAM_CLASS_TOPOLOGY = "topology"
DIAGRAM_CLASS_COMPARISON = "comparison"

#: Classes added in 1.20.0 that behave as ``flow`` except where this module says so.
TYPED_CLASSES: tuple[str, ...] = (DIAGRAM_CLASS_TOPOLOGY, DIAGRAM_CLASS_COMPARISON)

#: Hard node cap of a ``topology`` figure. Chosen above the 21 nodes of the
#: largest course figure; flow stays at 12.
TOPOLOGY_NODE_CAP = 24

#: Node cap of one ``comparison`` panel (the flow cap, per panel).
COMPARISON_PANEL_NODE_CAP = 12

#: Neither typed class needs a ``summary_of`` cross-link.
SUMMARY_REQUIRED = False


def panel_node_counts(
    nodes: Mapping[str, tuple[float, float, float, float]],
    containers: Mapping[str, tuple[float, float, float, float]],
) -> list[tuple[str, int]]:
    """Return ``[(panel_id, node_count)]`` for every outermost container.

    Boxes are ``(x, y, w, h)``. A panel is a container that no other container
    encloses; a node belongs to the first panel (in id order) whose box holds
    the node's box. Nodes outside every container belong to no panel."""
    items = sorted(containers.items())

    def inside(inner: tuple[float, float, float, float], outer: tuple[float, float, float, float]):
        ix, iy, iw, ih = inner
        ox, oy, ow, oh = outer
        return ox <= ix and oy <= iy and ix + iw <= ox + ow and iy + ih <= oy + oh

    panels = [
        (cid, box)
        for cid, box in items
        if not any(oid != cid and box != obox and inside(box, obox) for oid, obox in items)
    ]
    counts: list[tuple[str, int]] = []
    claimed: list[str] = []
    for cid, box in panels:
        n = 0
        for nid, nbox in sorted(nodes.items()):
            if nid not in claimed and inside(nbox, box):
                claimed.append(nid)
                n += 1
        counts.append((cid, n))
    return counts


def over_cap_panels(counts: Sequence[tuple[str, int]]) -> list[tuple[str, int]]:
    """The panels of ``counts`` that hold more than the panel cap."""
    return [(cid, n) for cid, n in counts if n > COMPARISON_PANEL_NODE_CAP]
